//! Запуск CEF-движка и вспомогательных процессов (xray).
//!
//! ⛔ Все дочерние процессы (CEF и xray) запускает ОДИН долгоживущий поток
//! `zapuskatel-dvizhkov`: на Linux `PR_SET_PDEATHSIG` привязан к потоку-родителю
//! (если поток завершится — ядро немедленно убьёт дочерний процесс).

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{channel, sync_channel, Sender, SyncSender};
use std::sync::OnceLock;

/// Куда сборка кладёт ресурсы и бинарники (Windows/Linux). Задаётся при старте.
static PAPKA_RESURSOV: OnceLock<PathBuf> = OnceLock::new();

pub fn papka_resursov() -> Option<PathBuf> {
    PAPKA_RESURSOV.get().cloned()
}

pub fn zadat_papku_resursov(p: PathBuf) {
    let _ = PAPKA_RESURSOV.set(p);
}

/// Папка с профилями супер-вкладок.
pub fn papka_profilej() -> PathBuf {
    // Изоляция runtime-прогонов, в том числе на Windows (KnownFolder игнорирует XDG).
    if let Some(test) = std::env::var_os("NEXUSBRO_TEST_DATA").filter(|s| !s.is_empty()) {
        return PathBuf::from(test).join("profili");
    }
    let baza = dirs::data_local_dir().unwrap_or_else(|| PathBuf::from("."));
    baza.join("NexusBro").join("profili")
}

pub fn papka_profilya(id: &str) -> PathBuf {
    if crate::privatnost::eto_id(id) {
        crate::privatnost::papka(id)
    } else {
        papka_profilej().join(id)
    }
}

/// Профиль ещё пуст: ни куки, ни истории.
pub fn profil_svety(id: &str) -> bool {
    let profil = papka_profilya(id);
    let def = profil.join("Default");
    let has_cookies = def.join("Cookies").exists()
        || profil.join("Cookies").exists()
        || profil.join("Network").join("Cookies").exists()
        || def.join("Network").join("Cookies").exists();
    let has_history = def.join("History").exists() || profil.join("History").exists();
    !has_cookies && !has_history
}

enum Zakaz {
    CefOwned {
        komanda: crate::super_process_owner::OwnedCommand,
        lease: crate::super_process_owner::ProfileLease,
        otvet: SyncSender<anyhow::Result<crate::super_process_owner::ProcessOwner>>,
    },
    /// Вспомогательная программа (xray для подписки) — тоже через этот поток.
    Prosto {
        programma: PathBuf,
        dovody: Vec<String>,
        log: Option<PathBuf>,
        otvet: SyncSender<anyhow::Result<Child>>,
    },
}

static ZAPUSKATEL: OnceLock<Sender<Zakaz>> = OnceLock::new();

fn zapuskatel() -> &'static Sender<Zakaz> {
    ZAPUSKATEL.get_or_init(|| {
        let (tx, rx) = channel::<Zakaz>();
        std::thread::Builder::new()
            .name("zapuskatel-dvizhkov".into())
            .spawn(move || {
                while let Ok(z) = rx.recv() {
                    match z {
                        Zakaz::CefOwned {
                            komanda,
                            lease,
                            otvet,
                        } => {
                            let result = crate::super_process_owner::ProcessOwner::spawn_owned(
                                komanda, lease,
                            )
                            .map_err(anyhow::Error::from);
                            if let Err(send) = otvet.send(result) {
                                if let Ok(owner) = send.0 {
                                    crate::cef_dvizhok::ostanovit_owned_process(owner);
                                }
                            }
                        }
                        Zakaz::Prosto {
                            programma,
                            dovody,
                            log,
                            otvet,
                        } => {
                            let _ = otvet.send(zapustit_prosto(&programma, &dovody, log.as_deref()));
                        }
                    }
                }
            })
            .expect("не завёлся поток запуска движков");
        tx
    })
}

pub fn zapustit_cef_owned(
    komanda: crate::super_process_owner::OwnedCommand,
    lease: crate::super_process_owner::ProfileLease,
) -> anyhow::Result<crate::super_process_owner::ProcessOwner> {
    let (otvet, zhdem) = sync_channel(1);
    zapuskatel()
        .send(Zakaz::CefOwned {
            komanda,
            lease,
            otvet,
        })
        .map_err(|_| anyhow::anyhow!("Engine launcher unavailable"))?;
    zhdem
        .recv()
        .map_err(|_| anyhow::anyhow!("Engine launcher stopped"))?
}

pub fn zapustit_sputnik_s_logom(
    programma: &Path,
    dovody: &[String],
    log: Option<PathBuf>,
) -> anyhow::Result<Child> {
    let (otvet, zhdem) = sync_channel(1);
    zapuskatel().send(Zakaz::Prosto {
        programma: programma.to_path_buf(),
        dovody: dovody.to_vec(),
        log,
        otvet,
    })?;
    zhdem.recv()?
}

#[cfg(target_os = "windows")]
fn privyazat_k_zadanie(ditya: &Child) -> anyhow::Result<()> {
    use std::os::windows::io::AsRawHandle;
    use windows::Win32::Foundation::HANDLE;
    use windows::Win32::System::JobObjects::*;
    unsafe {
        let zadanie = CreateJobObjectW(None, None)?;
        let mut predel = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        predel.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(
            zadanie,
            JobObjectExtendedLimitInformation,
            &predel as *const _ as *const core::ffi::c_void,
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        )?;
        AssignProcessToJobObject(zadanie, HANDLE(ditya.as_raw_handle() as _))?;
    }
    Ok(())
}

fn zapustit_prosto(
    programma: &Path,
    dovody: &[String],
    log: Option<&Path>,
) -> anyhow::Result<Child> {
    let mut cmd = Command::new(programma);
    cmd.args(dovody).stdout(Stdio::null()).stderr(Stdio::null());
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        // Console subsystem Xray не должен создавать окно conhost: его закрытие убивает VPN.
        cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    if let Some(dir) = programma.parent() {
        cmd.env("XRAY_LOCATION_ASSET", dir);
    }
    if let Some(log) = log {
        let f = std::fs::File::create(log)?;
        cmd.stdout(Stdio::from(f.try_clone()?))
            .stderr(Stdio::from(f));
    }
    #[cfg(target_os = "linux")]
    unsafe {
        use std::os::unix::process::CommandExt;
        cmd.pre_exec(|| {
            libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL);
            Ok(())
        });
    }
    let ditya = cmd.spawn()?;
    #[cfg(target_os = "windows")]
    privyazat_k_zadanie(&ditya)?;
    Ok(ditya)
}

/// Windows sidecar uses our own process-image namespace. Generic xray.exe is
/// intentionally never selected: unrelated VPN clients may manage that name.
/// Linux retains its existing bundled/system lookup.
pub fn najti_xray() -> Option<PathBuf> {
    let imya = if cfg!(target_os = "windows") {
        "nexusbro-tunnel.exe"
    } else {
        "xray"
    };
    if let Some(res) = PAPKA_RESURSOV.get() {
        for p in ["", "binaries", "xray"] {
            let put = if p.is_empty() {
                res.join(imya)
            } else {
                res.join(p).join(imya)
            };
            if put.exists() {
                return Some(put);
            }
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(r) = exe.parent() {
            for p in [imya, &format!("binaries/{}", imya)] {
                let put = r.join(p);
                if put.exists() {
                    return Some(put);
                }
            }
        }
    }
    #[cfg(target_os = "windows")]
    {
        None
    }
    #[cfg(not(target_os = "windows"))]
    {
        let sistemnyj = Path::new("/usr/bin/xray");
        sistemnyj.exists().then(|| sistemnyj.to_path_buf())
    }
}
