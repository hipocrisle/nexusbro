//! CI-only native CEF control. No app bootstrap, protocol interception or URL replay.
use cef::*;
use std::sync::atomic::{AtomicBool, Ordering};
static CONTEXT_READY: AtomicBool = AtomicBool::new(false);
static EXIT_REQUESTED: AtomicBool = AtomicBool::new(false);
use std::{
    cell::RefCell,
    collections::HashMap,
    io::BufRead,
    time::{Duration, Instant},
};
thread_local! { static FIXTURE_URL:RefCell<Option<String>>=const{RefCell::new(None)}; }
thread_local! { static REGISTRATIONS: RefCell<HashMap<i32, Registration>> = RefCell::new(HashMap::new()); }
thread_local! { static LIVE:RefCell<Vec<Browser>>=const{RefCell::new(Vec::new())}; }
fn argument(prefix: &str) -> Option<String> {
    std::env::args().find_map(|s| s.strip_prefix(prefix).map(str::to_owned))
}
fn receipt(message: &str) {
    use std::io::Write;
    if let Some(path) = argument("--probe-style-log=") {
        if let Ok(mut file) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
        {
            let _ = writeln!(file, "{message}");
        }
    }
}
fn top_level() -> bool {
    std::env::args().any(|a| a == "--probe-top-level")
}
#[cfg(target_os = "windows")]
fn native_handle(parent: usize) -> sys::cef_window_handle_t {
    sys::HWND(parent as *mut sys::HWND__)
}
#[cfg(not(target_os = "windows"))]
fn native_handle(parent: usize) -> sys::cef_window_handle_t {
    parent as sys::cef_window_handle_t
}
#[cfg(target_os = "windows")]
fn handle_value(handle: sys::cef_window_handle_t) -> usize {
    handle.0 as usize
}
#[cfg(not(target_os = "windows"))]
fn handle_value(handle: sys::cef_window_handle_t) -> usize {
    handle as usize
}
fn child_info(parent: usize) -> WindowInfo {
    WindowInfo {
        runtime_style: RuntimeStyle::CHROME,
        ..Default::default()
    }
    .set_as_child(
        native_handle(parent),
        &Rect {
            x: 0,
            y: 0,
            width: 640,
            height: 480,
        },
    )
}
fn native_observer_phase() -> String {
    argument("--probe-observer-phase=").unwrap_or_else(|| "none".into())
}
wrap_dev_tools_message_observer! {struct ProbeObserver{identity:i32,message:i32}impl DevToolsMessageObserver{
 fn on_dev_tools_message(&self,_browser:Option<&mut Browser>,_message:Option<&[u8]>)->i32{0}
 fn on_dev_tools_method_result(&self,browser:Option<&mut Browser>,message:i32,success:i32,_result:Option<&[u8]>){
  if message==self.message&&browser.is_some_and(|b|b.identifier()==self.identity){receipt(&format!("CEF_PROBE page_enable browser={} success={}",self.identity,success!=0));}
 }
}}
fn install_observer(browser: &Browser) {
    let identity = browser.identifier();
    if browser.is_valid() == 0
        || !LIVE.with(|v| v.borrow().iter().any(|b| b.identifier() == identity))
    {
        return;
    }
    let Some(host) = browser.host() else {
        return;
    };
    let message = 100000 + identity;
    let Some(registration) =
        host.add_dev_tools_message_observer(Some(&mut ProbeObserver::new(identity, message)))
    else {
        receipt("CEF_PROBE observer_registration_failed");
        return;
    };
    let old = REGISTRATIONS.with(|v| v.borrow_mut().insert(identity, registration));
    drop(old);
    receipt(&format!("CEF_PROBE observer_ready browser={identity}"));
    let sent = host.execute_dev_tools_method(message, Some(&CefString::from("Page.enable")), None)
        == message;
    receipt(&format!(
        "CEF_PROBE page_enable_sent browser={identity} accepted={sent}"
    ));
}
wrap_task! {struct InstallObserver{browser:Browser,identity:i32}impl Task{fn execute(&self){if self.browser.identifier()==self.identity{install_observer(&self.browser);}}}}
fn begin_observer(browser: &Browser) {
    match native_observer_phase().as_str() {
        "immediate" => install_observer(browser),
        "posted" => {
            let accepted = post_task(
                ThreadId::UI,
                Some(&mut InstallObserver::new(
                    browser.clone(),
                    browser.identifier(),
                )),
            ) != 0;
            receipt(&format!(
                "CEF_PROBE observer_posted browser={} accepted={accepted}",
                browser.identifier()
            ));
        }
        _ => {}
    }
}
wrap_life_span_handler! {struct Life{parent:usize}impl LifeSpanHandler{
 fn on_after_created(&self,b:Option<&mut Browser>){if let Some(b)=b{
  let chrome=b.host().is_some_and(|h|h.runtime_style()==RuntimeStyle::CHROME);
  receipt(&format!("CEF_PROBE created browser={} chrome={chrome}",b.identifier()));
  LIVE.with(|v|v.borrow_mut().push(b.clone()));
  begin_observer(b);
 }}
 fn on_before_close(&self,b:Option<&mut Browser>){if let Some(b)=b{receipt(&format!("CEF_PROBE closed browser={}",b.identifier()));let registration=REGISTRATIONS.with(|v|v.borrow_mut().remove(&b.identifier()));drop(registration);LIVE.with(|v|v.borrow_mut().retain(|x|x.identifier()!=b.identifier()));}}
 fn on_before_popup(&self,_b:Option<&mut Browser>,_f:Option<&mut Frame>,_popup_id:i32,_url:Option<&CefString>,_name:Option<&CefString>,_disp:WindowOpenDisposition,_gesture:i32,_features:Option<&PopupFeatures>,info:Option<&mut WindowInfo>,client:Option<&mut Option<Client>>,_settings:Option<&mut BrowserSettings>,_extra:Option<&mut Option<DictionaryValue>>,_no_js:Option<&mut i32>)->i32{
  let(Some(info),Some(client))=(info,client)else{return 1;};
  if !top_level(){*info=child_info(self.parent);}else{info.runtime_style=RuntimeStyle::CHROME;}
  *client=Some(ProbeClient::new(self.parent));0
 }
}}
wrap_load_handler! {struct ProbeLoad;impl LoadHandler{
 fn on_load_end(&self,browser:Option<&mut Browser>,frame:Option<&mut Frame>,_status:i32){
  if let (Some(browser),Some(frame))=(browser,frame){let bound=frame.browser().is_some_and(|b|b.identifier()==browser.identifier());let url=CefString::from(&frame.url()).to_string();
   // Only the original streamed fixture's completed response requests exit.
   // The server holds its tail until the external diagnostic has finished.
   let original=FIXTURE_URL.with(|v|v.borrow().as_ref().is_some_and(|expected|*expected==url));
   if bound&&frame.is_valid()!=0&&frame.is_main()!=0&&original{EXIT_REQUESTED.store(true,Ordering::Release);receipt("CEF_PROBE fixture_root_loaded");}
  }
 }
}}
wrap_client! {struct ProbeClient{parent:usize}impl Client{
 fn life_span_handler(&self)->Option<LifeSpanHandler>{Some(Life::new(self.parent))}
 fn load_handler(&self)->Option<LoadHandler>{Some(ProbeLoad::new())}
}}
wrap_browser_process_handler! {struct Process;impl BrowserProcessHandler{fn on_context_initialized(&self){CONTEXT_READY.store(true,Ordering::Release);}}}
wrap_app! {struct ProbeApp;impl App{
 fn browser_process_handler(&self)->Option<BrowserProcessHandler>{Some(Process::new())}
 fn on_before_command_line_processing(&self,kind:Option<&CefString>,line:Option<&mut CommandLine>){
  if kind.is_some_and(|s|!s.to_string().is_empty()){return;}
  if let Some(line)=line{for flag in ["disable-gpu","disable-background-networking","disable-component-update"]{line.append_switch(Some(&CefString::from(flag)));}}
 }
}}
fn main() {
    std::process::exit(run());
}
fn run() -> i32 {
    let _ = api_hash(sys::CEF_API_VERSION_LAST, 0);
    let args = args::Args::new();
    let mut app = ProbeApp::new();
    if std::env::args().any(|a| a.starts_with("--type=")) {
        return execute_process(
            Some(args.as_main_args()),
            Some(&mut app),
            std::ptr::null_mut(),
        )
        .max(0);
    }
    if std::env::var("GITHUB_ACTIONS").as_deref() != Ok("true") {
        eprintln!("CI-only diagnostic");
        return 2;
    }
    let mut input = String::new();
    if std::io::stdin()
        .lock()
        .lines()
        .take(1)
        .next()
        .and_then(Result::ok)
        .map(|s| {
            input = s;
        })
        .is_none()
    {
        return 2;
    }
    let Ok(plan) = serde_json::from_str::<serde_json::Value>(&input) else {
        return 2;
    };
    let Some(url) = plan
        .get("url")
        .and_then(|v| v.as_str())
        .filter(|s| s.starts_with("http://127.0.0.1:") && s.len() < 2048)
    else {
        return 2;
    };
    FIXTURE_URL.with(|v| *v.borrow_mut() = Some(url.to_owned()));
    let profile = argument("--user-data-dir=").unwrap_or_default();
    let cef_dir = argument("--probe-cef=")
        .or_else(|| std::env::var("CEF_PATH").ok())
        .unwrap_or_else(|| {
            std::env::current_exe()
                .unwrap()
                .parent()
                .unwrap()
                .to_string_lossy()
                .into_owned()
        });
    let settings = Settings {
        no_sandbox: 1,
        external_message_pump: 1,
        root_cache_path: CefString::from(profile.as_str()),
        resources_dir_path: CefString::from(cef_dir.as_str()),
        locales_dir_path: CefString::from(format!("{cef_dir}/locales").as_str()),
        log_severity: LogSeverity::DISABLE,
        ..Default::default()
    };
    if initialize(
        Some(args.as_main_args()),
        Some(&settings),
        Some(&mut app),
        std::ptr::null_mut(),
    ) != 1
    {
        return 3;
    }
    // CreateBrowserSync requires the initialized browser context, not merely
    // CefInitialize returning. Pump the native callback before creating roots.
    let context_deadline = Instant::now() + Duration::from_secs(10);
    while !CONTEXT_READY.load(Ordering::Acquire) {
        if Instant::now() >= context_deadline {
            return 4;
        }
        do_message_loop_work();
        std::thread::sleep(Duration::from_millis(2));
    }
    let info = WindowInfo {
        runtime_style: RuntimeStyle::CHROME,
        ..Default::default()
    };
    let Some(parent) = browser_host_create_browser_sync(
        Some(&info),
        Some(&mut ProbeClient::new(Default::default())),
        Some(&CefString::from("data:text/html,NativeCEFParent")),
        Some(&BrowserSettings::default()),
        None,
        None,
    ) else {
        shutdown();
        return 4;
    };
    let Some(host) = parent.host() else {
        shutdown();
        return 4;
    };
    let handle = handle_value(host.window_handle());
    let mut context = host.request_context();
    for address in ["about:blank", url] {
        let info = if top_level() {
            WindowInfo {
                runtime_style: RuntimeStyle::CHROME,
                ..Default::default()
            }
        } else {
            child_info(handle)
        };
        if browser_host_create_browser_sync(
            Some(&info),
            Some(&mut ProbeClient::new(handle)),
            Some(&CefString::from(address)),
            Some(&BrowserSettings::default()),
            None,
            context.as_mut(),
        )
        .is_none()
        {
            eprintln!("CEF_PROBE root_creation_failed");
        }
    }
    let deadline = Instant::now() + Duration::from_secs(60);
    while Instant::now() < deadline
        && !EXIT_REQUESTED.load(Ordering::Acquire)
        && !LIVE.with(|v| v.borrow().is_empty())
    {
        do_message_loop_work();
        std::thread::sleep(Duration::from_millis(2));
    }
    let browsers = LIVE.with(|v| v.borrow().clone());
    for b in browsers {
        if let Some(h) = b.host() {
            h.close_browser(1);
        }
    }
    let close_deadline = Instant::now() + Duration::from_secs(5);
    while Instant::now() < close_deadline && !LIVE.with(|v| v.borrow().is_empty()) {
        do_message_loop_work();
        std::thread::sleep(Duration::from_millis(2));
    }
    let drained = LIVE.with(|v| v.borrow().is_empty());
    receipt(&format!("CEF_PROBE drained={drained}"));
    if drained {
        shutdown();
        0
    } else {
        5
    }
}
