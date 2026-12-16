//! Built-in local Speed Dial / Start Page (`nb-start://newtab`).
//! Pure read-only HTML/CSS/JS served locally via CEF SchemeHandlerFactory.
//! Zero network calls, zero privileged JS APIs, strict CSP, private-profile safe.
use cef::*;
use serde::Serialize;
use std::sync::{Arc, Mutex};

pub const SCHEME: &str = "nb-start";
pub const DOMAIN: &str = "newtab";

pub fn is_start_url(url: &str) -> bool {
    url == "nb-start://newtab" || url == "nb-start://newtab/"
}

pub fn register_scheme(registrar: &SchemeRegistrar) -> bool {
    let flags = SchemeOptions::STANDARD.get_raw()
        | SchemeOptions::SECURE.get_raw()
        | SchemeOptions::DISPLAY_ISOLATED.get_raw();
    registrar.add_custom_scheme(Some(&CefString::from(SCHEME)), flags as i32) != 0
}

pub fn install(context: &RequestContext) -> bool {
    let mut factory = StartPageFactory::new();
    context.register_scheme_handler_factory(
        Some(&CefString::from(SCHEME)),
        Some(&CefString::from(DOMAIN)),
        Some(&mut factory),
    ) != 0
}

#[derive(Serialize)]
struct Tile {
    title: String,
    url: String,
    host: String,
}

#[derive(Serialize)]
struct StartData {
    theme: String,
    search: String,
    private_mode: bool,
    super_name: String,
    super_route: String,
    tiles: Vec<Tile>,
}

#[derive(serde::Deserialize, Default)]
#[serde(default)]
struct SuperRow {
    id: String,
    nazvanie: String,
    proxy: String,
    proxy_uzel: String,
}

fn load_super_identity(vyhody: &[crate::nastrojki::Vyhod]) -> (String, String) {
    let Some(super_id) = std::env::args()
        .find_map(|a| a.strip_prefix("--user-data-dir=").map(str::to_owned))
        .and_then(|p| {
            std::path::Path::new(&p)
                .file_name()
                .map(|n| n.to_string_lossy().into_owned())
        })
        .filter(|s| !s.is_empty())
    else {
        return (String::new(), String::new());
    };
    let Some(dir) = crate::brauzer::papka_profilej().parent().map(|p| p.to_path_buf()) else {
        return (String::new(), String::new());
    };
    for file in ["vkladki.json", "sohranennye.json"] {
        let Ok(raw) = std::fs::read(dir.join(file)) else { continue; };
        let Ok(rows) = serde_json::from_slice::<Vec<SuperRow>>(&raw) else { continue; };
        if let Some(row) = rows.into_iter().find(|r| r.id == super_id) {
            let name: String = row.nazvanie.trim().chars().take(48).collect();
            let route = crate::tab_route_parent::super_route_label(&row.proxy, &row.proxy_uzel, vyhody);
            return (name, route);
        }
    }
    (String::new(), String::new())
}

fn load_bookmarks(limit: usize) -> Vec<Tile> {
    if crate::privatnost::process_privatnyj() {
        return Vec::new();
    }
    let Some(dir) = crate::brauzer::papka_profilej().parent().map(|p| p.to_path_buf()) else {
        return Vec::new();
    };
    let raw = match std::fs::read(dir.join("zakladki.json")) {
        Ok(b) => b,
        Err(_) => return Vec::new(),
    };
    let items: Vec<crate::biblioteka::Zapis> = serde_json::from_slice(&raw).unwrap_or_default();
    let mut out = Vec::with_capacity(items.len().min(limit));
    for item in items.into_iter().rev() {
        if out.len() >= limit {
            break;
        }
        let Ok(parsed) = reqwest::Url::parse(&item.adres) else {
            continue;
        };
        if !matches!(parsed.scheme(), "http" | "https") {
            continue;
        }
        let Some(host) = parsed.host_str().filter(|h| !h.is_empty()) else {
            continue;
        };
        let host = host.strip_prefix("www.").unwrap_or(host).to_string();
        let title = if item.nazvanie.trim().is_empty() {
            host.clone()
        } else {
            item.nazvanie.trim().chars().take(60).collect()
        };
        out.push(Tile {
            title,
            url: item.adres,
            host,
        });
    }
    out
}

fn palette(theme: &str) -> (&'static str, &'static str, &'static str, &'static str, &'static str, &'static str) {
    // (bg, card, border, text, muted, accent)
    match theme {
        "svetlaya" => ("#f8f9fb", "#ffffff", "#d0d6e0", "#242830", "#5a6371", "#237b52"),
        "pesok" => ("#faf7f1", "#fffdf9", "#d6cbb8", "#353027", "#716553", "#865c2e"),
        "grafit" => ("#25272a", "#1d1f22", "#43474f", "#eff0f3", "#a9aeb8", "#bbcaf0"),
        "sistemnaya" | "nexus" => ("#0c1116", "#10161d", "#1d2a34", "#e9f4f0", "#7f9694", "#4be3a6"),
        "okean" => ("#20272e", "#181f26", "#3d4d5b", "#edf3f7", "#9fb4c4", "#8ed4ef"),
        "sliva" => ("#29242e", "#201c24", "#4d4158", "#f3eef7", "#b8a8c6", "#d5b3f1"),
        _ => ("#202124", "#191a1d", "#3a3d45", "#eceef2", "#a6aab6", "#87d9a0"),
    }
}

fn render_html() -> Vec<u8> {
    let settings = crate::nastrojki::zagruzit();
    let (bg, card, border, text, muted, accent) = palette(&settings.tema);
    let (super_name, super_route) = load_super_identity(&settings.vyhody);
    let data = StartData {
        theme: settings.tema,
        search: settings.poisk,
        private_mode: crate::privatnost::process_privatnyj(),
        super_name,
        super_route,
        tiles: load_bookmarks(12),
    };
    let json = serde_json::to_string(&data)
        .unwrap_or_else(|_| "{}".into())
        .replace('<', "\\u003c")
        .replace('>', "\\u003e")
        .replace('&', "\\u0026");

    let html = format!(
        r#"<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Новая вкладка · NexusBro</title>
<style>
:root{{--bg:{bg};--card:{card};--border:{border};--text:{text};--muted:{muted};--accent:{accent};}}
@media(prefers-color-scheme:light){{:root.system-theme{{--bg:#f8f9fb;--card:#fff;--border:#d0d6e0;--text:#242830;--muted:#5a6371;--accent:#237b52}}}}
*{{box-sizing:border-box}}
[hidden]{{display:none!important}}
button:focus-visible,a:focus-visible{{outline:2px solid var(--accent);outline-offset:3px}}
@media(prefers-reduced-motion:reduce){{.tile:hover{{transform:none!important}}}}
html,body{{margin:0;min-height:100vh;background:var(--bg);color:var(--text);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}}
body{{display:flex;flex-direction:column;align-items:center;padding:36px 24px 56px;position:relative;overflow-x:hidden}}
#nbRain{{position:fixed;inset:0;width:100%;height:100%;pointer-events:none;opacity:.22;z-index:0}}
.wrap{{position:relative;z-index:1;width:100%;max-width:720px;margin:auto 0;display:flex;flex-direction:column;gap:26px}}
.rain-toggle{{position:fixed;right:16px;bottom:14px;z-index:2;padding:5px 10px;border-radius:8px;background:color-mix(in srgb,var(--card) 86%,transparent);border:1px solid var(--border);color:var(--muted);font:inherit;font-size:11px;cursor:pointer}}
.rain-toggle:hover{{color:var(--text);border-color:var(--accent)}}
.head{{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap}}
.clock{{font-size:52px;font-weight:600;letter-spacing:-1.5px;line-height:1;font-variant-numeric:tabular-nums}}
.date{{margin-top:6px;color:var(--muted);font-size:13px}}
.badge{{display:inline-flex;align-items:center;gap:7px;max-width:100%;padding:6px 13px;border-radius:999px;background:var(--card);border:1px solid var(--border);color:var(--muted);font-size:12px}}
.badge b{{overflow:hidden;text-overflow:ellipsis;min-width:0;color:var(--text);font-weight:600;white-space:nowrap}}
.badge .sep{{opacity:.5}}
.badge .dot{{width:7px;height:7px;border-radius:50%;background:var(--muted);flex:none}}
.badge .dot.vpn{{background:var(--accent)}}
.badge .route{{min-width:0;color:var(--accent);font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:240px}}
.badge .route.direct{{color:var(--muted);font-weight:400}}
.search-form{{display:flex;align-items:center;gap:10px;padding:6px 8px 6px 16px;border-radius:16px;background:var(--card);border:1px solid var(--border);transition:border-color .15s,box-shadow .15s}}
.search-form:focus-within{{border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 18%,transparent)}}
.search-form input{{flex:1;min-width:0;height:38px;border:0;background:transparent;color:var(--text);font:inherit;font-size:15px;outline:none}}
.search-form button{{height:36px;padding:0 16px;border:0;border-radius:11px;background:var(--accent);color:var(--bg);font:inherit;font-size:13px;font-weight:600;cursor:pointer}}
.search-form button:hover{{filter:brightness(1.06)}}
.sec-head{{display:flex;align-items:center;justify-content:space-between;margin-bottom:10px}}
.sec-head h2{{margin:0;font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(168px,1fr));gap:10px}}
.tile{{display:flex;align-items:center;gap:11px;padding:12px 13px;border-radius:13px;background:var(--card);border:1px solid var(--border);color:var(--text);text-decoration:none;min-width:0;transition:border-color .15s,transform .12s}}
.tile:hover{{border-color:var(--accent);transform:translateY(-1px)}}
.glyph{{flex:0 0 34px;width:34px;height:34px;border-radius:10px;display:grid;place-items:center;font-weight:600;font-size:14px;background:color-mix(in srgb,var(--accent) 16%,var(--bg));color:var(--accent)}}
.meta{{min-width:0;display:flex;flex-direction:column;gap:2px}}
.meta strong{{font-size:13px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.meta small{{font-size:11px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.empty{{padding:22px 18px;border-radius:13px;background:var(--card);border:1px dashed var(--border);color:var(--muted);font-size:13px;line-height:1.55}}
.tips{{display:flex;flex-wrap:wrap;gap:8px;margin-top:4px}}
.tip{{padding:5px 9px;border-radius:8px;background:var(--card);border:1px solid var(--border);font-size:11px;color:var(--muted)}}
.tip kbd{{font-family:inherit;color:var(--text);font-weight:600;margin-right:4px}}
</style>
</head>
<body>
<canvas id="nbRain" aria-hidden="true"></canvas>
<main class="wrap">
  <header class="head">
    <div><div class="clock" id="clock"></div><div class="date" id="date"></div></div>
    <div class="badge" id="badge" hidden></div>
  </header>
  <form class="search-form" id="form" autocomplete="off">
    <input aria-label="Поиск или адрес сайта" id="q" type="text" placeholder="Поиск или адрес сайта…" autofocus>
    <button type="submit">Перейти</button>
  </form>
  <section>
    <div class="sec-head"><h2 id="secTitle">Быстрые закладки</h2></div>
    <div id="tiles"></div>
  </section>
  <div class="tips">
    <span class="tip"><kbd>Ctrl+T</kbd>Новая вкладка</span>
    <span class="tip"><kbd>Ctrl+Shift+A</kbd>Поиск по вкладкам</span>
    <span class="tip"><kbd>Ctrl+L</kbd>Адресная строка</span>
    <span class="tip"><kbd>Ctrl+P</kbd>Печать / PDF</span>
  </div>
</main>
<button type="button" class="rain-toggle" id="rainToggle" hidden>Матричный дождь</button>
<script>
const DATA={json};
document.documentElement.classList.toggle("system-theme",DATA.theme==="sistemnaya");
const engines={{google:"https://www.google.com/search?q=",yandex:"https://yandex.ru/search/?text=",duckduckgo:"https://duckduckgo.com/?q="}};
const labels={{google:"Google",yandex:"Яндекс",duckduckgo:"DuckDuckGo"}};
function tick(){{
  const d=new Date();
  document.getElementById("clock").textContent=d.toLocaleTimeString("ru-RU",{{hour:"2-digit",minute:"2-digit"}});
  document.getElementById("date").textContent=d.toLocaleDateString("ru-RU",{{weekday:"long",day:"numeric",month:"long"}});
}}
let clockTimer=null;
function syncClock(){{
  if(clockTimer!==null)clearInterval(clockTimer);
  clockTimer=null;
  if(!document.hidden){{tick();clockTimer=setInterval(tick,15000);}}
}}
document.addEventListener("visibilitychange",syncClock);
syncClock();
const q=document.getElementById("q");
q.placeholder="Поиск в "+(labels[DATA.search]||"DuckDuckGo")+" или адрес сайта…";
(function(){{
  const b=document.getElementById("badge");
  if(!b)return;
  if(DATA.private_mode){{
    b.hidden=false;
    const isVpn=!!DATA.super_route&&DATA.super_route!=="Прямое";
    const dot=document.createElement("span");dot.className="dot"+(isVpn?" vpn":"");
    const name=document.createElement("b");name.textContent=DATA.super_name?"Приватная · "+DATA.super_name:"Приватная вкладка";
    const sep=document.createElement("span");sep.className="sep";sep.textContent="·";
    const sub=document.createElement("span");sub.className="route"+(isVpn?"":" direct");sub.textContent=DATA.super_route||"без локальных закладок";
    b.title=[name.textContent,sub.textContent].join(" · ");
    b.append(dot,name,sep,sub);
    document.getElementById("secTitle").textContent="Приватный режим";
  }}else if(DATA.super_name||DATA.super_route){{
    b.hidden=false;
    const isVpn=!!DATA.super_route&&DATA.super_route!=="Прямое";
    const dot=document.createElement("span");dot.className="dot"+(isVpn?" vpn":"");
    const name=document.createElement("b");name.textContent=DATA.super_name||"Супер-вкладка";
    const sep=document.createElement("span");sep.className="sep";sep.textContent="·";
    const sub=document.createElement("span");sub.className="route"+(isVpn?"":" direct");sub.textContent=DATA.super_route||"Прямое";
    b.title=[name.textContent,sub.textContent].join(" · ");
    b.append(dot,name,sep,sub);
  }}
}})();
document.getElementById("form").addEventListener("submit",e=>{{
  e.preventDefault();
  const text=q.value.trim();
  if(!text)return;
  if(/^https?:\/\//i.test(text)){{location.href=text;return;}}
  if(!/\s/.test(text)&&(text.includes(".")||/^localhost(?::|\/|$)/i.test(text))){{location.href="https://"+text;return;}}
  location.href=(engines[DATA.search]||engines.duckduckgo)+encodeURIComponent(text);
}});
const box=document.getElementById("tiles");
if(!DATA.private_mode&&DATA.tiles&&DATA.tiles.length){{
  const grid=document.createElement("div");grid.className="grid";
  for(const t of DATA.tiles){{
    const a=document.createElement("a");a.className="tile";a.href=t.url;a.title=t.title;
    const g=document.createElement("span");g.className="glyph";g.textContent=(Array.from(t.title||t.host)[0]||"·").toUpperCase();
    const m=document.createElement("span");m.className="meta";
    const s=document.createElement("strong");s.textContent=t.title;
    const h=document.createElement("small");h.textContent=t.host;
    m.append(s,h);a.append(g,m);grid.append(a);
  }}
  box.append(grid);
}}else{{
  const p=document.createElement("div");p.className="empty";
  p.textContent=DATA.private_mode?"Приватные вкладки не показывают ваши сохранённые закладки и не пишут историю.":"Добавьте нужные сайты в закладки звёздочкой ★ в адресной строке — они сразу появятся здесь быстрыми плитками.";
  box.append(p);
}}
(function(){{
  const cvs=document.getElementById("nbRain"),btn=document.getElementById("rainToggle");
  if(!cvs||!btn)return;
  const reduced=window.matchMedia&&window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const light=matchMedia("(prefers-color-scheme: light)");
  function defaultRain(){{return !reduced&&(DATA.theme==="nexus"||(DATA.theme==="sistemnaya"&&!light.matches));}}
  let stored=null;try{{stored=localStorage.getItem("nb_start_rain");}}catch{{}}
  let on=stored!==null?stored==="1":defaultRain();
  btn.hidden=false;
  const ctx=cvs.getContext("2d");
  const glyphs="01アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワヲンNEXUS";
  let drops=[],timer=null,baseColor;
  function init(){{
    cvs.width=Math.max(300,innerWidth);cvs.height=Math.max(300,innerHeight);
    const cols=Math.floor(cvs.width/18);
    drops=Array.from({{length:cols}},(_,i)=>(i*17+7)%Math.max(10,Math.floor(cvs.height/18)));
    baseColor=getComputedStyle(document.body).backgroundColor;ctx.fillStyle=baseColor;ctx.fillRect(0,0,cvs.width,cvs.height);
  }}
  function step(){{
    if(!on||document.hidden)return;
    ctx.globalAlpha=.14;ctx.fillStyle=baseColor;
    ctx.fillRect(0,0,cvs.width,cvs.height);
    ctx.globalAlpha=1;ctx.font="13px monospace";
    for(let i=0;i<drops.length;i++){{
      const ch=glyphs[(i*13+drops[i]*7)%glyphs.length];
      const y=drops[i]*18;
      ctx.fillStyle=(drops[i]%7===0)?"rgba(165,255,218,0.82)":"rgba(75,227,166,0.48)";
      ctx.fillText(ch,i*18+4,y);
      if(y>cvs.height&&((i*31+drops[i])%11===0))drops[i]=0;else drops[i]++;
    }}
  }}
  function sync(){{
    btn.textContent=on?"Дождь: Вкл":"Дождь: Выкл";
    cvs.style.display=on?"block":"none";
    if(timer){{clearInterval(timer);timer=null;}}
    btn.setAttribute("aria-pressed",String(on));
    if(on&&!document.hidden&&ctx){{init();for(let k=0;k<18;k++)step();timer=setInterval(step,75);}}
  }}
  btn.addEventListener("click",()=>{{on=!on;stored=on?"1":"0";try{{localStorage.setItem("nb_start_rain",on?"1":"0");}}catch{{}}sync();}});
  document.addEventListener("visibilitychange",sync);
  light.addEventListener("change",()=>{{
    if(DATA.theme!=="sistemnaya")return;
    if(stored===null)on=defaultRain();
    sync();
  }});
  addEventListener("resize",()=>{{if(on&&!document.hidden&&ctx)init();}});
  sync();
}})();
</script>
</body>
</html>"#
    );
    html.into_bytes()
}

wrap_scheme_handler_factory! {
    struct StartPageFactory;
    impl SchemeHandlerFactory {
        fn create(
            &self,
            _browser: Option<&mut Browser>,
            frame: Option<&mut Frame>,
            _scheme_name: Option<&CefString>,
            request: Option<&mut Request>,
        ) -> Option<ResourceHandler> {
            let (Some(frame), Some(request)) = (frame, request) else { return None; };
            if frame.is_main() == 0 || CefString::from(&request.method()).to_string() != "GET" {
                return None;
            }
            let req_url = CefString::from(&request.url()).to_string();
            if !is_start_url(&req_url) {
                return None;
            }
            Some(StartPageResource::new(
                Arc::new(render_html()),
                Arc::new(Mutex::new(0)),
            ))
        }
    }
}

wrap_resource_handler! {
    struct StartPageResource { bytes: Arc<Vec<u8>>, cursor: Arc<Mutex<usize>> }
    impl ResourceHandler {
        fn open(
            &self,
            _request: Option<&mut Request>,
            handle_request: Option<&mut i32>,
            _callback: Option<&mut Callback>,
        ) -> i32 {
            if let Some(handle) = handle_request { *handle = 1; }
            1
        }
        fn response_headers(
            &self,
            response: Option<&mut Response>,
            response_length: Option<&mut i64>,
            _redirect: Option<&mut CefString>,
        ) {
            if let Some(response) = response {
                response.set_status(200);
                response.set_mime_type(Some(&CefString::from("text/html")));
                response.set_charset(Some(&CefString::from("utf-8")));
                response.set_header_by_name(Some(&CefString::from("Cache-Control")), Some(&CefString::from("no-store")), 1);
                response.set_header_by_name(Some(&CefString::from("X-Content-Type-Options")), Some(&CefString::from("nosniff")), 1);
                response.set_header_by_name(Some(&CefString::from("Referrer-Policy")), Some(&CefString::from("no-referrer")), 1);
                response.set_header_by_name(
                    Some(&CefString::from("Content-Security-Policy")),
                    Some(&CefString::from("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action https: http:")),
                    1,
                );
            }
            if let Some(length) = response_length { *length = self.bytes.len() as i64; }
        }
        fn read(
            &self,
            data_out: *mut u8,
            bytes_to_read: i32,
            bytes_read: Option<&mut i32>,
            _callback: Option<&mut ResourceReadCallback>,
        ) -> i32 {
            let Some(read) = bytes_read else { return 0; };
            *read = 0;
            if bytes_to_read <= 0 || data_out.is_null() { return 0; }
            let Ok(mut cursor) = self.cursor.lock() else { return 0; };
            let count = (bytes_to_read as usize).min(self.bytes.len().saturating_sub(*cursor));
            if count == 0 { return 0; }
            unsafe {
                std::ptr::copy_nonoverlapping(self.bytes.as_ptr().add(*cursor), data_out, count);
            }
            *cursor += count;
            *read = count as i32;
            1
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn start_url_matching_is_strict() {
        assert!(is_start_url("nb-start://newtab"));
        assert!(is_start_url("nb-start://newtab/"));
        assert!(!is_start_url("nb-start://newtab/evil"));
        assert!(!is_start_url("nb-start://other/"));
    }
}
