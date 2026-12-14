//! Trusted-shell route transactions. Network preparation never commits tab state.
use crate::tab_routes::{NativeRoute, RouteChoice};
use std::collections::HashMap;
use std::sync::{Arc, Mutex, OnceLock};
use tauri::{Emitter, Manager, State};

type Attempt = (String, u64, String, u64);
struct Pending {
    token: Arc<()>,
    generation: u64,
    browser_id: i32,
    sender: tokio::sync::oneshot::Sender<Result<(), String>>,
}
static PENDING: OnceLock<Mutex<HashMap<Attempt, Pending>>> = OnceLock::new();
static LAST_SENT: OnceLock<Mutex<HashMap<Attempt, u64>>> = OnceLock::new();
fn last_sent() -> &'static Mutex<HashMap<Attempt, u64>> {
    LAST_SENT.get_or_init(Default::default)
}
fn pending() -> &'static Mutex<HashMap<Attempt, Pending>> {
    PENDING.get_or_init(Default::default)
}
struct WaitGuard {
    key: Attempt,
    token: Arc<()>,
}
impl Drop for WaitGuard {
    fn drop(&mut self) {
        if let Ok(mut map) = pending().lock() {
            if map
                .get(&self.key)
                .is_some_and(|p| Arc::ptr_eq(&p.token, &self.token))
            {
                map.remove(&self.key);
            }
        }
    }
}

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Choices {
    inherit_label: String,
    inherit_is_subscription: bool,
    connections: Vec<Connection>,
}
#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct Connection {
    id: String,
    name: String,
    is_subscription: bool,
}
#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SubscriptionNodeChoice {
    name: String,
    selected: bool,
}

fn percent_decode_label(raw: &str) -> String {
    let bytes = raw.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let (Some(hi), Some(lo)) = ((bytes[i + 1] as char).to_digit(16), (bytes[i + 2] as char).to_digit(16)) {
                out.push(((hi << 4) | lo) as u8);
                i += 3;
                continue;
            }
        }
        out.push(if bytes[i] == b'+' { b' ' } else { bytes[i] });
        i += 1;
    }
    String::from_utf8_lossy(&out).trim().chars().take(48).collect()
}

/// Extracts a clean display name from a node string (JSON Xray config, URI with #fragment, or plain name).
/// Never returns raw JSON (`{...}`), credentials, or subscription URL paths.
fn extract_node_name(raw: &str) -> Option<String> {
    let t = raw.trim();
    if t.is_empty() {
        return None;
    }
    if t.starts_with('{') {
        let Ok(val) = serde_json::from_str::<serde_json::Value>(t) else {
            return None;
        };
        for key in ["remarks", "name"] {
            if let Some(s) = val.get(key).and_then(|v| v.as_str()).map(str::trim).filter(|s| !s.is_empty()) {
                return Some(s.chars().take(48).collect());
            }
        }
        if let Some(outbounds) = val.get("outbounds").and_then(|v| v.as_array()) {
            for ob in outbounds {
                let proto = ob.get("protocol").and_then(|v| v.as_str()).unwrap_or("");
                if matches!(proto, "freedom" | "blackhole" | "dns") {
                    continue;
                }
                if let Some(tag) = ob.get("tag").and_then(|v| v.as_str()).map(str::trim) {
                    if !tag.is_empty() && !matches!(tag.to_ascii_lowercase().as_str(), "proxy" | "direct" | "block" | "out") {
                        return Some(tag.chars().take(48).collect());
                    }
                }
            }
        }
        return None;
    }
    if let Some((_, frag)) = t.split_once('#') {
        let decoded = percent_decode_label(frag);
        if !decoded.is_empty() && !decoded.contains("://") && !decoded.starts_with('{') {
            return Some(decoded);
        }
    }
    if t.contains("://") {
        if let Ok(parsed) = reqwest::Url::parse(t) {
            if let Some(host) = parsed.host_str().filter(|h| !h.is_empty()) {
                let is_proxy_scheme = matches!(
                    parsed.scheme(),
                    "socks" | "socks4" | "socks5" | "socks5h" | "http" | "https"
                );
                let has_sub_path = matches!(parsed.scheme(), "http" | "https") && parsed.path().len() > 1;
                if is_proxy_scheme && !has_sub_path {
                    if let Some(port) = parsed.port() {
                        return Some(format!("{host}:{port}").chars().take(48).collect());
                    }
                }
                return Some(host.chars().take(48).collect());
            }
        }
        return None;
    }
    Some(t.chars().take(48).collect())
}

/// Safe human-readable route label for UI pills and sidebar cards.
/// Never exposes raw JSON configs, credentials, query tokens, or subscription URL paths.
pub(crate) fn super_route_label(
    proxy: &str,
    proxy_uzel: &str,
    vyhody: &[crate::nastrojki::Vyhod],
) -> String {
    let raw = proxy.trim();
    let uzel = proxy_uzel.trim();
    if raw.is_empty() {
        return "Прямое".into();
    }
    let matched = vyhody.iter().find(|c| c.adres.trim() == raw);
    if !uzel.is_empty() {
        if let Some(name) = extract_node_name(uzel) {
            return name;
        }
    }
    if let Some(found) = matched {
        if let Some(name) = extract_node_name(&found.proxy_uzel) {
            return name;
        }
        if !found.nazvanie.trim().is_empty() {
            return found.nazvanie.trim().chars().take(48).collect();
        }
    }
    if let Some(name) = extract_node_name(raw) {
        return name;
    }
    if uzel.starts_with('{') || raw.starts_with('{') {
        return "Xray VPN".into();
    }
    "Прокси".into()
}

#[tauri::command]
pub async fn tab_route_choices(
    window: tauri::WebviewWindow,
    s: State<'_, crate::Sostoyanie>,
    id: String,
) -> Result<Choices, String> {
    if crate::browser_lock::locked_global() {
        return Err("Браузер заблокирован".into());
    }
    crate::okna_app::kanal(&s, window.label(), &id)?;
    let (proxy, proxy_uzel) = s
        .vkladki
        .lock()
        .map_err(|_| "Состояние занято")?
        .get(&id)
        .map(|v| (v.nastrojki.proxy.clone(), v.nastrojki.proxy_uzel.clone()))
        .ok_or("Супер-вкладка закрыта")?;
    // Return names/opaque IDs only, never provider URLs or credentials.
    let settings = tauri::async_runtime::spawn_blocking(crate::nastrojki::zagruzit)
        .await
        .map_err(|_| "Не удалось прочитать подключения")?;
    let mut counts = HashMap::new();
    for c in &settings.vyhody {
        *counts.entry(c.id.as_str()).or_insert(0) += 1;
    }
    let connections = settings
        .vyhody
        .iter()
        .filter(|c| {
            counts.get(c.id.as_str()) == Some(&1)
                && crate::tab_routes::ConnectionId::parse(&c.id).is_ok()
        })
        .map(|c| {
            let trimmed = c.adres.trim();
            Connection {
                id: c.id.clone(),
                name: c.nazvanie.clone(),
                is_subscription: crate::vpn::eto_podpiska(trimmed)
                    && (trimmed.starts_with("http://") || trimmed.starts_with("https://")),
            }
        })
        .collect();
    let inherit_trimmed = proxy.trim();
    let inherit_is_subscription = crate::vpn::eto_podpiska(inherit_trimmed)
        && (inherit_trimmed.starts_with("http://") || inherit_trimmed.starts_with("https://"));
    let inherit_label = super_route_label(&proxy, &proxy_uzel, &settings.vyhody);
    Ok(Choices {
        inherit_label,
        inherit_is_subscription,
        connections,
    })
}

fn resolve_subscription_source(
    s: &crate::Sostoyanie,
    super_id: &str,
    connection_id: &str,
) -> Result<(String, String, String), String> {
    if connection_id == "__inherit__" {
        let (proxy, proxy_uzel) = s
            .vkladki
            .lock()
            .map_err(|_| "Состояние занято")?
            .get(super_id)
            .map(|v| (v.nastrojki.proxy.clone(), v.nastrojki.proxy_uzel.clone()))
            .ok_or("Супер-вкладка закрыта")?;
        let trimmed = proxy.trim();
        if !(crate::vpn::eto_podpiska(trimmed)
            && (trimmed.starts_with("http://") || trimmed.starts_with("https://")))
        {
            return Err("Подключение супер-вкладки не является подпиской".into());
        }
        return Ok(("Подписка".into(), trimmed.to_string(), proxy_uzel));
    }
    let settings = crate::nastrojki::zagruzit();
    let found = settings
        .vyhody
        .iter()
        .find(|v| v.id == connection_id)
        .ok_or("Подключение не найдено")?;
    let trimmed = found.adres.trim();
    if !(crate::vpn::eto_podpiska(trimmed)
        && (trimmed.starts_with("http://") || trimmed.starts_with("https://")))
    {
        return Err("Выбранное подключение не является подпиской".into());
    }
    Ok((
        found.nazvanie.clone(),
        trimmed.to_string(),
        found.proxy_uzel.clone(),
    ))
}

#[tauri::command]
pub async fn tab_route_subscription_nodes(
    window: tauri::WebviewWindow,
    s: State<'_, crate::Sostoyanie>,
    id: String,
    connection_id: String,
) -> Result<Vec<SubscriptionNodeChoice>, String> {
    if crate::browser_lock::locked_global() {
        return Err("Браузер заблокирован".into());
    }
    crate::okna_app::kanal(&s, window.label(), &id)?;
    let (_, url, current_node) = resolve_subscription_source(&s, &id, &connection_id)?;
    let nodes = crate::vpn::skachat_podpisku(&url)
        .await
        .map_err(|_| "Не удалось загрузить список узлов подписки".to_string())?;
    let mut seen = std::collections::HashSet::new();
    Ok(nodes
        .into_iter()
        .filter_map(|u| {
            let name = u.imya.trim().to_string();
            if name.is_empty() || !seen.insert(name.clone()) {
                return None;
            }
            Some(SubscriptionNodeChoice {
                selected: !current_node.trim().is_empty() && u.ssylka == current_node,
                name,
            })
        })
        .collect())
}

#[tauri::command]
pub async fn tab_route_select_subscription_node(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    s: State<'_, crate::Sostoyanie>,
    id: String,
    connection_id: String,
    node_name: String,
) -> Result<String, String> {
    if crate::browser_lock::locked_global() {
        return Err("Браузер заблокирован".into());
    }
    crate::okna_app::kanal(&s, window.label(), &id)?;
    let wanted = node_name.trim();
    if wanted.is_empty() {
        return Err("Выберите узел подписки".into());
    }
    let (base_name, url, _) = resolve_subscription_source(&s, &id, &connection_id)?;
    let nodes = crate::vpn::skachat_podpisku(&url)
        .await
        .map_err(|_| "Не удалось загрузить узлы подписки".to_string())?;
    let chosen = nodes
        .into_iter()
        .find(|u| u.imya.trim() == wanted)
        .ok_or("Выбранный узел исчез из подписки; обновите список")?;
    let mut settings = tauri::async_runtime::spawn_blocking(crate::nastrojki::zagruzit)
        .await
        .map_err(|_| "Не удалось прочитать настройки")?;
    if let Some(existing) = settings
        .vyhody
        .iter()
        .find(|v| v.adres.trim() == url && v.proxy_uzel == chosen.ssylka)
    {
        return Ok(existing.id.clone());
    }
    use sha2::{Digest, Sha256};
    let mut hasher = Sha256::new();
    hasher.update(url.as_bytes());
    hasher.update([0u8]);
    hasher.update(chosen.ssylka.as_bytes());
    let digest = format!("{:x}", hasher.finalize());
    let new_id = format!("subnode-{}", &digest[..16]);
    let label: String = chosen.imya.trim().chars().take(48).collect();
    let display_name = if label.is_empty() {
        format!("{base_name} · узел")
    } else {
        label
    };
    if let Some(existing) = settings.vyhody.iter_mut().find(|v| v.id == new_id) {
        existing.nazvanie = display_name;
        existing.adres = url;
        existing.proxy_uzel = chosen.ssylka;
    } else {
        settings.vyhody.push(crate::nastrojki::Vyhod {
            id: new_id.clone(),
            nazvanie: display_name,
            adres: url,
            proxy_uzel: chosen.ssylka,
        });
    }
    let to_save = settings.clone();
    let saved = tauri::async_runtime::spawn_blocking(move || crate::nastrojki::zapisat(to_save))
        .await
        .map_err(|_| "Не удалось сохранить узел подписки".to_string())??;
    let _ = app.emit("nastrojki-izmenilis", &saved);
    Ok(new_id)
}

pub(crate) fn session_tab(
    s: &crate::Sostoyanie,
    label: &str,
    super_id: &str,
    tab_id: u64,
) -> Result<(u64, crate::sessiya::Obychnaya), String> {
    if label == "main" {
        let map = s.vkladki.lock().map_err(|_| "Состояние занято")?;
        let v = map
            .get(super_id)
            .filter(|v| v.proc.is_some())
            .ok_or("Движок остановлен")?;
        let tab = v
            .obychnye
            .as_ref()
            .and_then(|s| s.vkladki.iter().find(|t| t.id == tab_id))
            .cloned()
            .ok_or("Вкладка закрыта")?;
        return Ok((v.zapusk_id, tab));
    }
    let map = s.okna.0.lock().map_err(|_| "Состояние занято")?;
    let w = map
        .get(label)
        .filter(|w| w.super_id == super_id && !w.closing)
        .ok_or("Окно закрыто или переключено")?;
    let tab = w
        .sessiya
        .as_ref()
        .and_then(|s| s.vkladki.iter().find(|t| t.id == tab_id))
        .cloned()
        .ok_or("Вкладка закрыта")?;
    Ok((w.engine, tab))
}

fn for_window(label: &str, command: crate::sessiya::Komanda) -> crate::sessiya::Komanda {
    if label == "main" {
        command
    } else {
        crate::sessiya::Komanda::OknoKomanda {
            label: label.into(),
            komanda: Box::new(command),
        }
    }
}

#[tauri::command]
pub async fn tab_route_set(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    s: State<'_, crate::Sostoyanie>,
    id: String,
    tab_id: u64,
    route: RouteChoice,
    expected_generation: u64,
) -> Result<(), String> {
    if crate::browser_lock::locked_global() {
        return Err("Браузер заблокирован".into());
    }
    if matches!(route, RouteChoice::Blocked { .. }) {
        return Err("Недопустимый путь".into());
    }
    let label = window.label().to_owned();
    let (engine, tab) = session_tab(&s, &label, &id, tab_id)?;
    if tab.route_pending || tab.route_generation != expected_generation {
        return Err("Путь вкладки уже изменяется. Повторите после завершения.".into());
    }
    if tab.route == route && tab.route_error.is_none() {
        return Ok(());
    }
    let generation = expected_generation
        .checked_add(1)
        .filter(|g| *g < (1_u64 << 53))
        .ok_or("Счётчик изменений исчерпан. Откройте супервкладку заново.")?;
    let key = (id.clone(), engine, label.clone(), tab_id);
    if last_sent()
        .lock()
        .map_err(|_| "Состояние занято")?
        .get(&key)
        .is_some_and(|g| *g > expected_generation)
    {
        return Err("Подтверждение пути ещё обновляется. Повторите действие.".into());
    }
    let token = Arc::new(());
    let (sender, receiver) = tokio::sync::oneshot::channel();
    {
        let mut map = pending().lock().map_err(|_| "Состояние занято")?;
        if map.contains_key(&key) {
            return Err("Путь вкладки уже изменяется".into());
        }
        map.insert(
            key.clone(),
            Pending {
                token: token.clone(),
                generation,
                browser_id: tab.browser_id,
                sender,
            },
        );
    }
    let _wait = WaitGuard {
        key: key.clone(),
        token,
    };
    crate::zapisat_v_zhurnal(format!("route-prepare engine={engine} tab={tab_id} attempt={generation} begin"));
    let descriptor = prepare(&app, &id, engine, &route).await.map_err(|error| {
        crate::zapisat_v_zhurnal(format!("route-prepare engine={engine} tab={tab_id} attempt={generation} denied"));
        error
    })?;
    let (current_engine, current) = session_tab(&s, &label, &id, tab_id)?;
    if current_engine != engine
        || current.browser_id != tab.browser_id
        || current.route_generation != expected_generation
        || crate::browser_lock::locked_global()
    {
        return Err("Вкладка изменилась во время подготовки пути. Повторите действие.".into());
    }
    let channel = crate::okna_app::kanal(&s, &label, &id)?;
    // Consume the attempt before sending: a fast native ACK can precede its
    // session snapshot. A stale UI must never reuse that attempt's identity.
    let previous = last_sent()
        .lock()
        .map_err(|_| "Состояние занято")?
        .insert(key.clone(), generation);
    if channel
        .try_send(for_window(
            &label,
            crate::sessiya::Komanda::RouteApply {
                id: tab_id,
                route,
                generation,
                prepared: descriptor,
                expected_browser: tab.browser_id,
            },
        ))
        .is_err()
    {
        let mut sent = last_sent().lock().map_err(|_| "Состояние занято")?;
        if sent.get(&key) == Some(&generation) {
            if let Some(old) = previous {
                sent.insert(key, old);
            } else {
                sent.remove(&key);
            }
        }
        return Err("Движок занят или остановлен".into());
    }
    match tokio::time::timeout(std::time::Duration::from_secs(30), receiver).await {
        Ok(Ok(result)) => result,
        _ => Err("Движок не подтвердил изменение пути. Проверьте текущий путь вкладки.".into()),
    }
}

async fn prepare(
    app: &tauri::AppHandle,
    id: &str,
    engine: u64,
    route: &RouteChoice,
) -> Result<NativeRoute, String> {
    let s: State<crate::Sostoyanie> = app.state();
    let (settings, inherit) = {
        let map = s.vkladki.lock().map_err(|_| "Состояние занято")?;
        let v = map
            .get(id)
            .filter(|v| v.zapusk_id == engine && v.proc.is_some())
            .ok_or("Движок остановлен")?;
        let inherit = v
            .inherit_route
            .clone()
            .ok_or("Путь супервкладки недоступен")?;
        let settings = v
            .route_settings
            .clone()
            .ok_or("Путь супервкладки недоступен")?;
        (settings, inherit)
    };
    s.routes
        .prepare(id, engine, &settings, route, &inherit)
        .await
}

/// Probe the tab's confirmed route, never the super-tab's default by accident.
#[tauri::command]
pub async fn tab_route_check_ip(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    s: State<'_, crate::Sostoyanie>,
    id: String,
    tab_id: u64,
    expected_generation: u64,
) -> Result<serde_json::Value, String> {
    if crate::browser_lock::locked_global() { return Err("Браузер заблокирован".into()); }
    crate::okna_app::kanal(&s, window.label(), &id)?;
    let (engine, tab) = session_tab(&s, window.label(), &id, tab_id)?;
    if tab.route_pending || tab.route_generation != expected_generation || tab.browser_id <= 0 {
        return Err("Путь меняется или вкладка ещё не загружена".into());
    }
    let route = prepare(&app, &id, engine, &tab.route).await?;
    let port = route.proxy.strip_prefix("http://127.0.0.1:")
        .filter(|_| route.validate()).and_then(|v| v.parse::<u16>().ok())
        .ok_or("Выбранный путь недоступен")?;
    let result = crate::set_status::proverit_ip_port(port).await?;
    let (current_engine, current) = session_tab(&s, window.label(), &id, tab_id)?;
    if crate::browser_lock::locked_global() || current_engine != engine || current.route_pending
        || current.route_generation != expected_generation || current.browser_id != tab.browser_id {
        return Err("Вкладка или путь изменились. Проверьте выход заново.".into());
    }
    Ok(result)
}

pub fn translation_port(
    s: &crate::Sostoyanie,
    super_id: &str,
    engine: u64,
    data: &serde_json::Value,
) -> Option<u16> {
    let label = data["label"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or("main");
    let id = data["id"].as_u64()?;
    let (current_engine, tab) = session_tab(s, label, super_id, id).ok()?;
    if current_engine != engine
        || tab.route_pending
        || data["route_generation"].as_u64()? != tab.route_generation
        || data["browser_id"].as_i64()? != i64::from(tab.browser_id)
    {
        return None;
    }
    let key = data["route_key"].as_str()?;
    let map = s.vkladki.lock().ok()?;
    let v = map
        .get(super_id)
        .filter(|v| v.zapusk_id == engine && v.proc.is_some())?;
    let inherit = v.inherit_route.as_ref()?;
    if key == inherit.key {
        return v.nash_proxy.as_ref().map(|p| p.port);
    }
    drop(map);
    s.routes.port_for_key(super_id, engine, key)
}

/// Native stdout already belongs to a checked engine generation.
pub fn receive(
    app: &tauri::AppHandle,
    super_id: &str,
    engine: u64,
    data: &serde_json::Value,
) -> bool {
    let kind = data["tip"].as_str().unwrap_or("");
    if kind != "route-result" && kind != "route-needed" {
        return false;
    }
    let label = data["label"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or("main")
        .to_owned();
    let (Some(id), Some(generation), Some(browser_id)) = (
        data["id"].as_u64(),
        data["generation"].as_u64(),
        data["browser_id"]
            .as_i64()
            .and_then(|v| i32::try_from(v).ok()),
    ) else {
        return true;
    };
    if kind == "route-result" {
        if data["ok"] == true {
            crate::perevod::otmenit(super_id, id);
        }
        let key = (super_id.into(), engine, label, id);
        if let Ok(mut sent) = last_sent().lock() {
            sent.entry(key.clone())
                .and_modify(|g| *g = (*g).max(generation))
                .or_insert(generation);
        }
        if let Ok(mut map) = pending().lock() {
            if map
                .get(&key)
                .is_some_and(|p| p.generation == generation && p.browser_id == browser_id)
            {
                if let Some(p) = map.remove(&key) {
                    let result = if data["ok"] == true {
                        Ok(())
                    } else {
                        Err(crate::tab_routes::change_error_message(data["error_code"].as_str()).into())
                    };
                    let _ = p.sender.send(result);
                }
            }
        }
        crate::zapisat_v_zhurnal(format!(
            "route-result engine={engine} tab={id} attempt={generation} ok={} reason={}",
            data["ok"] == true,
            if data["ok"] == true { "none" } else { crate::tab_routes::change_error_code(data["error_code"].as_str()) }
        ));
        return true;
    }
    let Ok(route) = serde_json::from_value::<RouteChoice>(data["route"].clone()) else {
        return true;
    };
    let app = app.clone();
    let super_id = super_id.to_owned();
    tauri::async_runtime::spawn(async move {
        let result = prepare(&app, &super_id, engine, &route).await;
        let s: State<crate::Sostoyanie> = app.state();
        if !s.vkladki.lock().ok().is_some_and(|v| {
            v.get(&super_id)
                .is_some_and(|v| v.zapusk_id == engine && v.proc.is_some())
        }) {
            return;
        }
        let command = match result {
            Ok(prepared) => crate::sessiya::Komanda::RouteApply {
                id,
                route,
                generation,
                prepared,
                expected_browser: browser_id,
            },
            Err(_) => crate::sessiya::Komanda::RouteFailed {
                id,
                generation,
                expected_browser: browser_id,
                error: "Выбранный путь недоступен. Соединение заблокировано.".into(),
            },
        };
        if let Ok(channel) = crate::okna_app::kanal(&s, &label, &super_id) {
            let _ = channel.try_send(for_window(&label, command));
        }
    });
    true
}

pub fn release_engine(super_id: &str, engine: u64) {
    if let Ok(mut map) = pending().lock() {
        map.retain(|(s, g, _, _), _| s != super_id || *g != engine);
    }
    if let Ok(mut map) = last_sent().lock() {
        map.retain(|(s, g, _, _), _| s != super_id || *g != engine);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn old_waiter_drop_cannot_remove_a_new_waiter_with_repeated_native_identity() {
        let key = ("waiter-race-fixture".into(), 1, "main".into(), 1);
        let old_token = Arc::new(());
        let guard = WaitGuard {
            key: key.clone(),
            token: old_token,
        };
        let new_token = Arc::new(());
        let (sender, _receiver) = tokio::sync::oneshot::channel();
        pending().lock().unwrap().insert(
            key.clone(),
            Pending {
                token: new_token.clone(),
                generation: 1,
                browser_id: 7,
                sender,
            },
        );
        drop(guard);
        let mut map = pending().lock().unwrap();
        assert!(map
            .get(&key)
            .is_some_and(|p| Arc::ptr_eq(&p.token, &new_token)));
        map.remove(&key);
    }

    #[test]
    fn super_route_label_uses_real_names_without_leaking_secrets() {
        let vyhody = vec![crate::nastrojki::Vyhod {
            id: "v1".into(),
            nazvanie: "Мой VPN".into(),
            adres: "https://sub.example.test/secret-token-123".into(),
            proxy_uzel: String::new(),
        }];
        assert_eq!(super_route_label("", "", &vyhody), "Прямое");
        assert_eq!(
            super_route_label("https://sub.example.test/secret-token-123", "DE-2", &vyhody),
            "DE-2"
        );
        assert_eq!(
            super_route_label("https://sub.example.test/secret-token-123", "", &vyhody),
            "Мой VPN"
        );
        assert_eq!(
            super_route_label("vless://uuid@1.2.3.4:443#KZ-1%20Reality", "", &vyhody),
            "KZ-1 Reality"
        );
        assert_eq!(
            super_route_label("socks5://user:pass@127.0.0.1:1080", "", &vyhody),
            "127.0.0.1:1080"
        );
        assert_eq!(
            super_route_label(
                "https://sub.example.test/secret-token-123",
                r#"{"dns":{"servers":["1.1.1.1"]},"remarks":"🇩🇪 DE-2","outbounds":[{"protocol":"vless"}]}"#,
                &vyhody
            ),
            "🇩🇪 DE-2"
        );
        assert_eq!(
            super_route_label(
                "https://sub.example.test/secret-token-123",
                r#"{"dns":{"servers":["1.1.1.1"]},"outbounds":[{"protocol":"vless","tag":"proxy"}]}"#,
                &vyhody
            ),
            "Мой VPN"
        );
        assert_eq!(
            super_route_label(
                "https://other.example.test/sub",
                r#"{"dns":{"servers":["1.1.1.1"]},"outbounds":[{"protocol":"vless","tag":"proxy"}]}"#,
                &vyhody
            ),
            "other.example.test"
        );
    }
}
