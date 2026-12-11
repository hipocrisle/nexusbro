//! Настройки оболочки. Чтение/запись вызываются только из фоновых команд.
use serde::{Deserialize, Serialize};
use std::sync::Mutex;
pub(crate) static ZAPIS: Mutex<()> = Mutex::new(());

#[derive(Clone, Serialize, Deserialize)]
pub struct Vyhod { pub id: String, pub nazvanie: String, pub adres: String, #[serde(default)] pub proxy_uzel: String }

#[derive(Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Nastrojki {
    pub tema: String,
    pub shrift: String,
    pub razmer_shrifta: u32,
    pub plotnost: String,
    pub masshtab_stranic: u32,
    pub memory_saver:bool,
    pub memory_saver_minutes:u32,
    pub vyhody: Vec<Vyhod>,
    pub panel_shirina: u32,
    pub panel_svernuta: bool,
    pub panel_zakladok: bool,
    pub novaya_stranica: String,
    pub poisk: String,
    pub avtoobnovleniya: bool,
    pub apparatnoe_uskorenie: bool,
    /// Язык, на который переводить страницу по правому клику.
    pub yazyk_perevoda: String,
    /// Уровень фильтрации рекламы/трекеров: "standart" или "strogij".
    pub reklama_uroven: String,
    /// Белый список сайтов, на которых блокировка приостановлена.
    pub reklama_isklyucheniya: Vec<String>,
    /// Пользовательский чёрный список доменов.
    pub reklama_chernyj: Vec<String>,
    /// Одноразовая миграция старого дефолта about:blank -> nb-start://newtab.
    #[serde(default)]
    pub start_page_migrated: bool,
}
impl Default for Nastrojki {
    fn default() -> Self {
        Self {
            tema: "nexus".into(),
            shrift: "system".into(), razmer_shrifta: 14, plotnost: "udobno".into(),
            memory_saver:true,memory_saver_minutes:30,
            masshtab_stranic: 100, vyhody: Vec::new(),
            panel_shirina: 180,
            panel_svernuta: false,
            panel_zakladok: false,
            novaya_stranica: "nb-start://newtab".into(),
            poisk: "duckduckgo".into(),
            avtoobnovleniya: true,
            apparatnoe_uskorenie: true,
            yazyk_perevoda: "ru".into(),
            reklama_uroven: "standart".into(),
            reklama_isklyucheniya: Vec::new(),
            reklama_chernyj: Vec::new(),
            start_page_migrated: true,
        }
    }
}
fn fajl() -> std::path::PathBuf {
    crate::brauzer::papka_profilej()
        .parent()
        .unwrap()
        .join("nastrojki.json")
}
pub fn zagruzit() -> Nastrojki {
    let path = fajl();
    let mut n: Nastrojki = std::fs::read(&path)
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default();
    if !n.start_page_migrated && std::env::var_os("NEXUSBRO_TEST_DATA").is_none() {
        n.start_page_migrated = true;
        if n.novaya_stranica.trim() == "about:blank" {
            n.novaya_stranica = "nb-start://newtab".into();
        }
        if let Ok(raw) = serde_json::to_vec_pretty(&n) {
            let _ = crate::zapis::sohranit_atomarno(&path, &raw);
        }
    }
    n
}
fn proverit(mut n: Nastrojki) -> Result<Nastrojki, String> {
    if !["temnaya", "svetlaya", "sistemnaya", "grafit", "nexus", "okean", "sliva", "pesok"].contains(&n.tema.as_str()) {
        return Err("Неизвестная тема".into());
    }
    if !["duckduckgo", "google", "yandex"].contains(&n.poisk.as_str()) {
        return Err("Неизвестный поиск".into());
    }
    if !["system", "segoe", "arial", "verdana", "georgia", "consolas"].contains(&n.shrift.as_str()) { return Err("Неизвестный шрифт".into()); }
    if !["udobno", "kompaktno"].contains(&n.plotnost.as_str()) { return Err("Неизвестная плотность интерфейса".into()); }
    n.razmer_shrifta = n.razmer_shrifta.clamp(12, 20);
    let yazyk = n.yazyk_perevoda.trim().to_ascii_lowercase();
    if yazyk.is_empty() || yazyk.len() > 12 || !yazyk.chars().all(|c| c.is_ascii_alphabetic() || c == '-') {
        return Err("Неизвестный язык перевода".into());
    }
    n.yazyk_perevoda = yazyk;
    n.masshtab_stranic = n.masshtab_stranic.clamp(50, 200);
    n.memory_saver_minutes=n.memory_saver_minutes.clamp(15,240);
    if n.vyhody.len() > 100 { return Err("Можно сохранить до 100 подключений".into()); }
    let mut ids = std::collections::HashSet::new();
    for v in &mut n.vyhody {
        v.nazvanie = v.nazvanie.trim().into(); v.adres = v.adres.trim().into();
        if v.id.is_empty() || !ids.insert(v.id.clone()) || v.nazvanie.is_empty() || v.nazvanie.chars().count() > 80 || v.adres.is_empty() {
            return Err("У подключения должны быть уникальный ID, название и адрес".into());
        }
        if !crate::vpn::eto_podpiska(&v.adres) && crate::proxy::razobrat_vyhod(&v.adres).is_err() { return Err("Неподдерживаемый адрес подключения".into()); }
    }
    n.panel_shirina = n.panel_shirina.clamp(140, 400);
    let a = n.novaya_stranica.trim();
    if !(a == "about:blank" || a == "nb-start://newtab" || a.starts_with("https://") || a.starts_with("http://")) {
        return Err("Для новой вкладки укажите http://, https://, about:blank или nb-start://newtab".into());
    }
    n.novaya_stranica = a.into();
    if !["standart", "strogij"].contains(&n.reklama_uroven.as_str()) {
        n.reklama_uroven = "standart".into();
    }
    let clean_domains = |list: Vec<String>| -> Vec<String> {
        let mut seen = std::collections::HashSet::new();
        list.into_iter()
            .filter_map(|s| crate::spisok_reklamy::normalizovat_domen(&s))
            .filter(|d| seen.insert(d.clone()))
            .take(500)
            .collect()
    };
    n.reklama_isklyucheniya = clean_domains(n.reklama_isklyucheniya);
    n.reklama_chernyj = clean_domains(n.reklama_chernyj);
    n.start_page_migrated = true;
    Ok(n)
}
pub fn sohranit(n:Nastrojki)->Result<Nastrojki,String>{
    let n=proverit(n)?;
    let _guard=ZAPIS.lock().map_err(|_|"Настройки заняты")?;
    let previous = zagruzit_sync().ok().flatten();
    if let Some(old) = previous {
        for vyh in old.vyhody {
            if !n.vyhody.iter().any(|x| x.id == vyh.id) {
                let _ = crate::browser_sync::record_delete("connection", &vyh.id);
            }
        }
    }
    zapisat(n)
}
fn zapisat(n:Nastrojki)->Result<Nastrojki,String>{
    let p = fajl();
    std::fs::create_dir_all(p.parent().unwrap()).map_err(|e| e.to_string())?;
    let tmp = p.with_extension("tmp");
    std::fs::write(
        &tmp,
        serde_json::to_vec_pretty(&n).map_err(|e| e.to_string())?,
    )
    .map_err(|e| e.to_string())?;
    std::fs::rename(tmp, p).map_err(|e| e.to_string())?;
    Ok(n)
}

#[tauri::command]
pub async fn nastrojki_poluchit() -> Result<Nastrojki, String> {
    tauri::async_runtime::spawn_blocking(zagruzit)
        .await
        .map_err(|e| e.to_string())
}
#[tauri::command]
pub async fn nastrojki_sohranit(app: tauri::AppHandle, nastrojki: Nastrojki) -> Result<Nastrojki, String> {
    let saved = tauri::async_runtime::spawn_blocking(move || sohranit(nastrojki))
        .await
        .map_err(|e| e.to_string())??;
    use tauri::Manager;
    let state: tauri::State<crate::Sostoyanie> = app.state();
    let queues: Vec<_> = state.vkladki.lock().map_err(|e| e.to_string())?.values().filter_map(|v| v.kanal.clone()).collect();
    let enabled=saved.memory_saver;let minutes=saved.memory_saver_minutes;let scale=saved.masshtab_stranic;
    let reklama_uroven=saved.reklama_uroven.clone();
    let reklama_isklyucheniya=saved.reklama_isklyucheniya.clone();
    let reklama_chernyj=saved.reklama_chernyj.clone();
    crate::spisok_reklamy::obnovit_pravila(&reklama_uroven,&reklama_isklyucheniya,&reklama_chernyj);
    tauri::async_runtime::spawn_blocking(move||{
        let mut failed=false;
        for q in queues {
            let mut command=crate::sessiya::Komanda::MemorySettings{enabled,minutes};
            let mut applied=false;
            for _ in 0..20 {
                match q.try_send(command){
                    Ok(())=>{applied=true;break;},
                    Err(std::sync::mpsc::TrySendError::Full(returned))=>{command=returned;std::thread::sleep(std::time::Duration::from_millis(25));},
                    Err(std::sync::mpsc::TrySendError::Disconnected(_))=>break,
                }
            }
            failed|=!applied;
            let _=q.try_send(crate::sessiya::Komanda::Masshtab{procent:scale});
            let _=q.try_send(crate::sessiya::Komanda::ReklamaNastroyki{
                uroven:reklama_uroven.clone(),
                isklyucheniya:reklama_isklyucheniya.clone(),
                chernyj:reklama_chernyj.clone(),
            });
        }
        if failed{Err("Настройки сохранены, но один из движков не принял их. Повторите сохранение.".to_owned())}else{Ok(())}
    }).await.map_err(|e|e.to_string())??;
    use tauri::Emitter;let _=app.emit("nastrojki-izmenilis",&saved);
    Ok(saved)
}

/// Strict reads for sync: missing is a new device; corrupt/unreadable is NOT defaults.
pub fn zagruzit_sync()->Result<Option<Nastrojki>,String>{match std::fs::read(fajl()){Ok(raw)=>serde_json::from_slice(&raw).map(Some).map_err(|_|"Повреждены настройки; синхронизация остановлена".into()),Err(e) if e.kind()==std::io::ErrorKind::NotFound=>Ok(None),Err(_)=>Err("Не удалось прочитать настройки".into())}}
pub fn patch_portable(patch:serde_json::Value,expected:Option<String>)->Result<Nastrojki,String>{
 const FIELDS:&[&str]=&["tema","shrift","razmer_shrifta","plotnost","masshtab_stranic","panel_zakladok","novaya_stranica","poisk","yazyk_perevoda","reklama_uroven","reklama_isklyucheniya","reklama_chernyj"];
 let _guard=ZAPIS.lock().map_err(|_|"Настройки заняты")?;let current=zagruzit_sync()?;
 let portable=current.as_ref().map(|n|{let all=serde_json::to_value(n).unwrap();let fields:serde_json::Map<_,_>=FIELDS.iter().filter_map(|k|all.get(*k).map(|v|((*k).into(),v.clone()))).collect();serde_json::Value::Object(fields).to_string()});
 if portable!=expected{return Err("Настройки изменились во время синхронизации; повторите попытку".into());}
 let mut all=serde_json::to_value(current.unwrap_or_default()).map_err(|_|"Ошибка настроек")?;
 for field in FIELDS{if let Some(value)=patch.get(*field){all[*field]=value.clone();}}
 let n=serde_json::from_value(all).map_err(|_|"Некорректные настройки")?;
 let saved=zapisat(proverit(n)?)?;
 crate::spisok_reklamy::obnovit_pravila(&saved.reklama_uroven,&saved.reklama_isklyucheniya,&saved.reklama_chernyj);
 Ok(saved)
}
pub fn sync_connections()->Result<Vec<Vyhod>,String>{
    let _guard=ZAPIS.lock().map_err(|_|"Настройки заняты")?;
    Ok(zagruzit_sync()?.map(|n|n.vyhody).unwrap_or_default())
}
pub fn sync_apply_connection(key:&str,entry:Option<Vyhod>,expected:Option<&str>)->Result<Nastrojki,String>{
    let _guard=ZAPIS.lock().map_err(|_|"Настройки заняты")?;
    let mut n=zagruzit_sync()?.unwrap_or_default();
    let current=n.vyhody.iter().find(|v|v.id==key).and_then(|v|serde_json::to_string(v).ok());
    if current.as_deref()!=expected{return Err("Подключение изменилось во время синхронизации; повторите попытку".into());}
    match entry {
        Some(v)=>{
            if let Some(slot)=n.vyhody.iter_mut().find(|x|x.id==key){*slot=v;}
            else{if n.vyhody.len()>=500{return Err("Слишком много подключений".into());}n.vyhody.push(v);}
        }
        None=>{n.vyhody.retain(|x|x.id!=key);}
    }
    zapisat(proverit(n)?)
}
