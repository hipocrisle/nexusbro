//! Сохранённые профили и порядок супер-вкладок.
use crate::*;
pub static SOHRANENNYE: Mutex<()> = Mutex::new(());
/// Только палитра интерфейса; произвольный CSS из профиля не принимается.
pub fn cvet_dopustim(cvet: &str) -> bool {
    ["", "#5b9ee8", "#56b6a2", "#72b566", "#d4ae55", "#dc9365", "#d77d8f", "#b48ad8"].contains(&cvet)
}
/// Names only: never accept a file path, SVG or URL from a profile.
pub fn ikona_dopustima(ikona: &str) -> bool {
    ["", "globe", "code", "network", "archive", "shield", "monitor", "tabs", "pin",
     "search", "download", "save", "settings", "text", "check", "book", "briefcase",
     "heart", "music"].contains(&ikona)
}
pub fn obnovit_sohranennye(f: impl FnOnce(&mut Vec<Nastrojki>)) -> Result<(), String> {
    let _lock = SOHRANENNYE.lock().map_err(|e| e.to_string())?;
    let mut list = saved_for_update()?; f(&mut list); sohranit_sohranennye(&list)
}
#[tauri::command]
pub async fn sohranit_vkladku(app: tauri::AppHandle, s: State<'_, Sostoyanie>, id: String) -> Result<Otvet, String> {
    let n = s.vkladki.lock().map_err(|e| e.to_string())?.get(&id).map(|v| v.nastrojki.clone())
        .ok_or_else(|| "Такой супер-вкладки нет".to_string())?;
    tauri::async_runtime::spawn_blocking(move || obnovit_sohranennye(|v| { v.retain(|v| v.id != n.id); v.push(n); }))
        .await.map_err(|e| e.to_string())??;
    let _ = app.emit("vkladki-izmenilis", &id);
    Ok(da())
}
#[tauri::command]
pub async fn peremestit_super(app: tauri::AppHandle, s: State<'_, Sostoyanie>, id: String, pered: Option<String>) -> Result<Otvet, String> {
    let handle = app.clone();
    let result = tauri::async_runtime::spawn_blocking(move || -> Result<Otvet, String> {
        let s: State<Sostoyanie> = handle.state();
        let mut map = s.vkladki.lock().map_err(|e| e.to_string())?;
        let mut order: Vec<_> = map.values().map(|v| (v.nastrojki.poryadok, v.nastrojki.id.clone())).collect();
        order.sort();
        let mut order: Vec<_> = order.into_iter().map(|(_, id)| id).collect();
        let Some(from) = order.iter().position(|n| n == &id) else { return Ok(net("Такой супер-вкладки нет")) };
        if pered.as_deref() == Some(&id) { return Ok(da()) }
        order.remove(from);
        let to = pered.and_then(|id| order.iter().position(|n| n == &id)).unwrap_or(order.len());
        order.insert(to, id);
        let list = order.iter().enumerate().map(|(i,id)| {
            let mut item = map[id].nastrojki.clone();
            item.poryadok = i as i64;
            item
        }).collect::<Vec<_>>();
        sohranit_spisok(&list)?;
        for item in list { map.get_mut(&item.id).unwrap().nastrojki.poryadok = item.poryadok; }
        Ok(da())
    }).await.map_err(|e| e.to_string())??;
    if !result.ok { return Ok(result); }
    let _ = app.emit("vkladki-izmenilis", ""); Ok(da())
}

#[cfg(test)]
mod profile_symbol_tests {
    use super::*;

    #[test]
    fn old_profiles_keep_letters_and_selected_icon_survives_serialization() {
        let mut profile: Nastrojki = serde_json::from_value(serde_json::json!({
            "id":"test-symbol", "nazvanie":"Работа"
        })).unwrap();
        assert!(profile.ikona.is_empty());
        assert!(ikona_dopustima(&profile.ikona));
        profile.ikona = "briefcase".into();
        let restored: Nastrojki = serde_json::from_slice(&serde_json::to_vec(&profile).unwrap()).unwrap();
        assert_eq!(restored.ikona, "briefcase");
    }

    #[test]
    fn icon_names_never_admit_external_content() {
        for value in ["https://example.test/a.svg", "../icon", "<svg/>", "music ", "javascript:alert(1)"] {
            assert!(!ikona_dopustima(value));
        }
        for value in ["", "globe", "briefcase", "heart", "music"] {
            assert!(ikona_dopustima(value));
        }
    }
}
