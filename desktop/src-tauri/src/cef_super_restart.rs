//! Single-engine restart: final normal-context cookie escrow, never private data.
use super::Konteyner;
use crate::{
    cef_cookie_transfer::Pending,
    super_cookie_escrow::{self as escrow, CookieSnapshot, EphemeralKey, Scope},
    super_restart_protocol::{self as wire, ContextSnapshot, Prepare, Snapshot},
};
use cef::*;
use std::{
    cell::RefCell,
    io::{BufRead, Write},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    time::{Duration, Instant},
};
use zeroize::Zeroizing;
const DEADLINE: Duration = Duration::from_secs(25);
fn owned_carrier_window(
    identity_matches: bool,
    nonzero: bool,
    pid_matches: bool,
    thread_matches: bool,
    parent_matches: bool,
) -> bool {
    identity_matches && nonzero && pid_matches && thread_matches && parent_matches
}
#[cfg(target_os = "windows")]
wrap_task! {struct CloseCarrier{browser:Browser,identity:i32,parent:u32}impl Task{fn execute(&self){
 use windows::Win32::{Foundation::HWND,System::Threading::{GetCurrentProcessId,GetCurrentThreadId},UI::WindowsAndMessaging::*};
 unsafe{
  let raw=super::handle(&self.browser);let hwnd=HWND(raw as usize as _);let mut pid=0;let thread=GetWindowThreadProcessId(hwnd,Some(&mut pid));
  let parent_matches=GetParent(hwnd).ok().is_some_and(|p|p.0 as usize as u32==self.parent);
  if owned_carrier_window(self.browser.identifier()==self.identity,raw!=0,pid==GetCurrentProcessId(),thread==GetCurrentThreadId(),parent_matches){
   if DestroyWindow(hwnd).is_err(){eprintln!("NEXUSBRO_SUPER_RESTART carrier_child_close_failed");}
  }else{eprintln!("NEXUSBRO_SUPER_RESTART carrier_child_close_ownership_refused");}
 }
}}}
wrap_life_span_handler! {struct Life{closed:Arc<AtomicBool>,parent:u32}impl LifeSpanHandler{
 fn do_close(&self,browser:Option<&mut Browser>)->i32{
  #[cfg(target_os="windows")]{
   // CEF's default sends WM_CLOSE to the top-level ancestor (Tauri). Like
   // ordinary tab closure, defer destruction of ONLY our owned child HWND
   // until this callback has returned, preserving OnBeforeClose and ACKs.
   if let Some(browser)=browser{if post_task(ThreadId::UI,Some(&mut CloseCarrier::new(browser.clone(),browser.identifier(),self.parent)))!=1{eprintln!("NEXUSBRO_SUPER_RESTART carrier_child_close_schedule_failed");}}
   return 1;
  }
  #[cfg(not(target_os="windows"))]{let _=browser;0}
 }
 fn on_before_close(&self,_browser:Option<&mut Browser>){self.closed.store(true,Ordering::Release);}
}}

wrap_request_handler! {struct BlankOnly{}impl RequestHandler{fn on_before_browse(&self,_b:Option<&mut Browser>,_f:Option<&mut Frame>,r:Option<&mut Request>,_u:i32,_redirect:i32)->i32{if r.is_some_and(|r|CefString::from(&r.url()).to_string()=="about:blank"){0}else{1}}}}
fn carrier_ready(valid_browser: bool, valid_frame: bool, main: bool, url: &str) -> bool {
    valid_browser && valid_frame && main && url == "about:blank"
}
wrap_load_handler! {struct CarrierLoaded{loaded:Arc<AtomicBool>}impl LoadHandler{
 fn on_load_end(&self,b:Option<&mut Browser>,f:Option<&mut Frame>,_http_status_code:i32){
  let browser_id=b.as_ref().filter(|b|b.is_valid()!=0).map(|b|b.identifier());
  if let Some(frame)=f{let bound=frame.browser().is_some_and(|b|Some(b.identifier())==browser_id);let url=CefString::from(&frame.url()).to_string();if carrier_ready(bound,frame.is_valid()!=0,frame.is_main()!=0,&url){self.loaded.store(true,Ordering::Release);}}
 }
}}
wrap_client! {struct Carrier{closed:Arc<AtomicBool>,loaded:Arc<AtomicBool>,parent:u32}impl Client{fn life_span_handler(&self)->Option<LifeSpanHandler>{Some(Life::new(self.closed.clone(),self.parent))}fn request_handler(&self)->Option<RequestHandler>{Some(BlankOnly::new())}fn load_handler(&self)->Option<LoadHandler>{Some(CarrierLoaded::new(self.loaded.clone()))}}}
wrap_completion_callback! {struct Flushed{done:Arc<AtomicBool>}impl CompletionCallback{fn on_complete(&self){self.done.store(true,Ordering::Release);}}}
#[derive(Debug, PartialEq, Eq)]
enum WorkerAck {
    Ignore,
    Fail,
    SendStop,
    Complete,
}
fn worker_ack(stage: u8, message: i32, enable: i32, success: bool, bound: bool) -> WorkerAck {
    if message != enable && message != enable + 1 {
        return WorkerAck::Ignore;
    }
    if !success || !bound {
        return WorkerAck::Fail;
    }
    if message == enable {
        return if stage == 0 {
            WorkerAck::SendStop
        } else {
            WorkerAck::Ignore
        };
    }
    if stage == 3 {
        WorkerAck::Complete
    } else {
        WorkerAck::Fail
    }
}
// 0: enable pending; 4: enable acknowledged, waiting for a regular UI tick;
// 3: stop pending; 1: complete; 2: failed. No callback sends another CDP call.
fn record_enable_ack(state: &std::sync::atomic::AtomicU8) -> bool {
    state.compare_exchange(0, 4, Ordering::AcqRel, Ordering::Acquire).is_ok()
}
fn claim_worker_stop(state: &std::sync::atomic::AtomicU8) -> bool {
    state.compare_exchange(4, 3, Ordering::AcqRel, Ordering::Acquire).is_ok()
}
wrap_dev_tools_message_observer! {
 struct WorkerStopped{browser:i32,enable:i32,done:Arc<std::sync::atomic::AtomicU8>}
 impl DevToolsMessageObserver{
  fn on_dev_tools_method_result(&self,b:Option<&mut Browser>,id:i32,success:i32,_r:Option<&[u8]>){
   let bound=b.as_ref().is_some_and(|b|b.identifier()==self.browser&&b.is_valid()!=0);
   let action=worker_ack(self.done.load(Ordering::Acquire),id,self.enable,success!=0,bound);
   match action{
    WorkerAck::Ignore=>{},
    WorkerAck::Fail=>{self.done.store(2,Ordering::Release);eprintln!("NEXUSBRO_SUPER_RESTART phase=service_worker_ack engine={} stage={} success=false",generation().unwrap_or(0),if id==self.enable{"enable"}else{"stop"});},
    WorkerAck::SendStop=>{
     // Chromium is still iterating its DevTools observer list here. Record
     // the ACK only; sending the next CDP command here re-enters that list.
     if !record_enable_ack(&self.done){return;}
     eprintln!("NEXUSBRO_SUPER_RESTART phase=service_worker_ack engine={} stage=enable success=true",generation().unwrap_or(0));
    },
    WorkerAck::Complete=>{self.done.store(1,Ordering::Release);eprintln!("NEXUSBRO_SUPER_RESTART phase=service_worker_ack engine={} stage=stop success=true",generation().unwrap_or(0));}
   }
  }
  fn on_dev_tools_agent_detached(&self,b:Option<&mut Browser>){if b.is_some_and(|b|b.identifier()==self.browser){self.done.store(2,Ordering::Release);}}
 }
}
struct StopWorkers {
    _registration: Registration,
    done: Arc<std::sync::atomic::AtomicU8>,
    browser: i32,
    enable: i32,
}
impl StopWorkers {
    fn start(browser: &Browser) -> anyhow::Result<Self> {
        let message = crate::cdp::reserve(2).ok_or_else(|| anyhow::anyhow!("restart cdp ids"))?;
        let done = Arc::new(std::sync::atomic::AtomicU8::new(0));
        let registration = browser
            .host()
            .and_then(|h| {
                h.add_dev_tools_message_observer(Some(&mut WorkerStopped::new(
                    browser.identifier(),
                    message,
                    done.clone(),
                )))
            })
            .ok_or_else(|| anyhow::anyhow!("restart worker observer"))?;
        anyhow::ensure!(
            crate::cdp::send(
                browser,
                message,
                "ServiceWorker.enable",
                serde_json::json!({})
            ),
            "restart worker enable refused"
        );
        Ok(Self {
            _registration: registration,
            done,
            browser: browser.identifier(),
            enable: message,
        })
    }
    /// Call from the ordinary UI maintenance tick, after CDP observers return.
    fn poll(&self, browser: &Browser) -> anyhow::Result<bool> {
        anyhow::ensure!(browser.is_valid() != 0 && browser.identifier() == self.browser, "restart worker carrier changed");
        if claim_worker_stop(&self.done) {
            if !crate::cdp::send(browser, self.enable + 1, "ServiceWorker.stopAllWorkers", serde_json::json!({})) {
                self.done.store(2, Ordering::Release);
                anyhow::bail!("restart worker stop refused");
            }
        }
        match self.done.load(Ordering::Acquire) {
            0 | 3 | 4 => Ok(false),
            1 => Ok(true),
            _ => anyhow::bail!("restart worker stop failed"),
        }
    }
}
#[cfg(test)]
mod worker_scheduling_tests {
    use super::*;
    #[test]
    fn enable_callback_only_records_readiness_and_poll_claims_stop_once() {
        let state = std::sync::atomic::AtomicU8::new(0);
        assert!(!claim_worker_stop(&state));
        assert!(record_enable_ack(&state));
        assert_eq!(state.load(Ordering::Acquire), 4);
        assert!(!record_enable_ack(&state));
        // Stop cannot be acknowledged until the regular poll sends it.
        assert_eq!(worker_ack(4, 101, 100, true, true), WorkerAck::Fail);
        assert!(claim_worker_stop(&state));
        assert_eq!(state.load(Ordering::Acquire), 3);
        assert!(!claim_worker_stop(&state));
        assert_eq!(worker_ack(3, 101, 100, true, true), WorkerAck::Complete);
    }
}


// A SharedWorker with extendedLifetime may outlive its last page for minutes.
// This CEF child is one Super; target enumeration is local to this process.
// Only shared_worker targets have the supported Close implementation used here.
#[derive(serde::Deserialize)]
struct TargetInfo {
    #[serde(rename = "targetId")]
    id: String,
    #[serde(rename = "type")]
    kind: String,
}
#[derive(serde::Deserialize)]
struct TargetList {
    #[serde(rename = "targetInfos")]
    targets: Vec<TargetInfo>,
}
fn shared_ids(bytes: &[u8]) -> Result<Vec<String>, ()> {
    if bytes.len() > 128 * 1024 {
        return Err(());
    }
    let list: TargetList = serde_json::from_slice(bytes).map_err(|_| ())?;
    if list.targets.len() > 4096 {
        return Err(());
    }
    let mut ids = std::collections::BTreeSet::new();
    for target in list.targets {
        if target.kind != "shared_worker" {
            continue;
        }
        if target.id.is_empty()
            || target.id.len() > 128
            || !target
                .id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        {
            return Err(());
        }
        ids.insert(target.id);
        if ids.len() > wire::MAX_CONTEXTS {
            return Err(());
        }
    }
    Ok(ids.into_iter().collect())
}
type TargetReply = Arc<std::sync::Mutex<Option<Result<Vec<String>, ()>>>>;
wrap_dev_tools_message_observer! {struct TargetsObserved{browser:i32,message:i32,list:bool,reply:TargetReply}impl DevToolsMessageObserver{
 fn on_dev_tools_method_result(&self,b:Option<&mut Browser>,id:i32,success:i32,result:Option<&[u8]>){
  if id!=self.message{return;}
  let value=if success==0||!b.is_some_and(|b|b.identifier()==self.browser){Err(())}else if self.list{result.ok_or(()).and_then(shared_ids)}else{Ok(Vec::new())};
  if let Ok(mut reply)=self.reply.lock(){if reply.is_none(){*reply=Some(value);}}
 }
}}
struct TargetCall {
    _registration: Registration,
    reply: TargetReply,
}
impl TargetCall {
    fn start(browser: &Browser, list: bool, target: Option<&str>) -> anyhow::Result<Self> {
        let message =
            crate::cdp::reserve(1).ok_or_else(|| anyhow::anyhow!("restart target ids"))?;
        let reply = Arc::new(std::sync::Mutex::new(None));
        let registration = browser
            .host()
            .and_then(|h| {
                h.add_dev_tools_message_observer(Some(&mut TargetsObserved::new(
                    browser.identifier(),
                    message,
                    list,
                    reply.clone(),
                )))
            })
            .ok_or_else(|| anyhow::anyhow!("restart target observer"))?;
        let (method, params) = if list {
            ("Target.getTargets", serde_json::json!({}))
        } else {
            (
                "Target.closeTarget",
                serde_json::json!({"targetId":target.ok_or_else(||anyhow::anyhow!("restart shared target"))?}),
            )
        };
        anyhow::ensure!(
            crate::cdp::send(browser, message, method, params),
            "restart target command refused"
        );
        Ok(Self {
            _registration: registration,
            reply,
        })
    }
}
#[derive(Default)]
struct SharedDrain {
    query: Option<TargetCall>,
    closes: Vec<TargetCall>,
    attempted: std::collections::HashSet<String>,
    done: bool,
}
impl SharedDrain {
    fn poll(&mut self, browser: &Browser) -> anyhow::Result<bool> {
        if self.done {
            return Ok(true);
        }
        // ACKs, including "already gone", are followed by actual target absence.
        if self
            .closes
            .iter()
            .any(|c| c.reply.lock().map(|r| r.is_none()).unwrap_or(true))
        {
            return Ok(false);
        }
        self.closes.clear();
        if self.query.is_none() {
            self.query = Some(TargetCall::start(browser, true, None)?);
            return Ok(false);
        }
        let reply = self
            .query
            .as_ref()
            .unwrap()
            .reply
            .lock()
            .ok()
            .and_then(|mut r| r.take());
        let Some(reply) = reply else {
            return Ok(false);
        };
        self.query = None;
        let ids =
            reply.map_err(|_| anyhow::anyhow!("restart shared worker enumeration refused"))?;
        if ids.is_empty() {
            self.done = true;
            return Ok(true);
        }
        for id in ids {
            if self.attempted.insert(id.clone()) {
                anyhow::ensure!(
                    self.attempted.len() <= wire::MAX_CONTEXTS,
                    "restart shared worker bound"
                );
                self.closes
                    .push(TargetCall::start(browser, false, Some(&id))?);
            }
        }
        // A successful close can precede its targetDestroyed notification. Poll
        // absence within the ONE overall restart deadline, without repeat closes.
        Ok(false)
    }
}
struct Anchor {
    key: String,
    legacy: bool,
    browser: Browser,
    context: RequestContext,
    closed: Arc<AtomicBool>,
    loaded: Arc<AtomicBool>,
    pending: Option<Pending>,
    preflight_done: bool,
    snapshot: Option<ContextSnapshot>,
    flushed: Arc<AtomicBool>,
    workers: Option<StopWorkers>,
}
impl Drop for Anchor {
    fn drop(&mut self) {
        if !self.closed.load(Ordering::Acquire) {
            if let Some(host) = self.browser.host() {
                host.close_browser(1);
            }
        }
    }
}
#[derive(Default)]
struct State {
    prepare: Option<Prepare>,
    anchors: Vec<Anchor>,
    started: Option<Instant>,
    sent: bool,
    acked: bool,
    failed: bool,
    closing: bool,
    snapshot_wire: Option<Zeroizing<String>>,
    shared: SharedDrain,
    loaded_logged: bool,
    admitted: bool,
    global: bool,
    last_phase: &'static str,
    last_ordinal: usize,
}
thread_local! {static STATE:RefCell<State>=RefCell::new(State::default());}
fn profile() -> Option<String> {
    std::env::args().find_map(|s| s.strip_prefix("--nb-profile-key=").map(str::to_owned))
}
fn generation() -> Option<u64> {
    std::env::args().find_map(|s| {
        s.strip_prefix("--nb-engine-generation=")
            .and_then(|s| s.parse().ok())
    })
}
fn emit(value: serde_json::Value) -> anyhow::Result<()> {
    let bytes = Zeroizing::new(serde_json::to_string(&value)?);
    anyhow::ensure!(bytes.len() <= wire::MAX_TOTAL_BYTES, "restart frame bound");
    println!("NB-UI {}", bytes.as_str());
    std::io::stdout().flush()?;
    Ok(())
}
fn anchor(k: &Konteyner, key: String, mut context: RequestContext) -> anyhow::Result<Anchor> {
    let closed = Arc::new(AtomicBool::new(false));
    let loaded = Arc::new(AtomicBool::new(false));
    #[cfg(target_os = "windows")]
    let parent = sys::HWND(k.okno as usize as *mut sys::HWND__);
    #[cfg(not(target_os = "windows"))]
    let parent = k.okno as sys::cef_window_handle_t;
    // The carrier only loads owned about:blank. Alloy keeps it out of
    // Chromium’s profile window lifecycle when it closes after restore.
    let info = WindowInfo {
        runtime_style: RuntimeStyle::ALLOY,
        ..Default::default()
    }
    .set_as_child(
        parent,
        &Rect {
            x: 0,
            y: 0,
            width: 1,
            height: 1,
        },
    );
    let browser = browser_host_create_browser_sync(
        Some(&info),
        Some(&mut Carrier::new(closed.clone(), loaded.clone(), k.okno)),
        Some(&CefString::from("about:blank")),
        Some(&BrowserSettings::default()),
        None,
        Some(&mut context),
    )
    .ok_or_else(|| anyhow::anyhow!("restart carrier unavailable"))?;
    let _ = crate::okna::sistema::pokazat(super::handle(&browser), false);
    let legacy = k.routes.borrow().is_legacy(&key);
    Ok(Anchor {
        key,
        legacy,
        browser,
        context,
        closed,
        loaded,
        pending: None,
        preflight_done: false,
        snapshot: None,
        flushed: Arc::new(AtomicBool::new(false)),
        workers: None,
    })
}
/// Construct carriers before closing any real page. Failure leaves the old pages intact.
pub fn begin(k: &Konteyner, prepare: &Prepare) -> bool {
    if !prepare.request.valid()
        || generation() != Some(prepare.request.engine)
        || EphemeralKey::from_base64(prepare.key.expose()).is_err()
    {
        return false;
    }
    STATE.with(|slot|{let mut s=slot.borrow_mut();if let Some(old)=&s.prepare{if old.request!=prepare.request{return false;}if s.failed{s.shared=SharedDrain::default();for a in &mut s.anchors{if a.snapshot.is_none(){a.pending=None;a.workers=None;}else if !a.flushed.load(Ordering::Acquire){if let Some(m)=a.context.cookie_manager(None){let _=m.flush_store(Some(&mut Flushed::new(a.flushed.clone())));}}}}s.failed=false;s.started=Some(Instant::now());if let Some(wire)=&s.snapshot_wire{println!("NB-UI {}",wire.as_str());let _=std::io::stdout().flush();}return true;}
 let result=(||->anyhow::Result<Vec<Anchor>>{let contexts=k.routes.borrow().restart_contexts()?;anyhow::ensure!(contexts.len()<=wire::MAX_CONTEXTS,"restart contexts bound");contexts.into_iter().map(|(key,c)|anchor(k,key,c)).collect()})();
 match result{Ok(anchors)=>{eprintln!("NEXUSBRO_SUPER_RESTART phase=carriers_ready engine={} normal_contexts={}",prepare.request.engine,anchors.len());s.prepare=Some(prepare.clone());s.anchors=anchors;s.started=Some(Instant::now());true},Err(_)=>{let _=emit(serde_json::json!({"tip":"super-restart-refused","request":prepare.request,"reason":"cookie_capture_aborted"}));false}}
 })
}
pub fn ack(request: &crate::app_shutdown_protocol::Request) {
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        if s.sent && s.prepare.as_ref().is_some_and(|p| p.request == *request) {
            s.acked = true;
        }
    });
}
pub fn active() -> bool {
    STATE.with(|s| s.borrow().prepare.is_some())
}
/// Read every existing normal jar BEFORE closing a real page. These are
/// admission checks only; final custody still captures after actual page drain.
pub fn preflight_tick() -> Option<crate::app_shutdown_protocol::Request> {
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        if s.prepare.is_none() || s.admitted || s.failed || s.global { return None; }
        let mut stage = if s.last_phase.starts_with("preflight_") { s.last_phase } else { "preflight_anchor" };
        let mut ordinal = s.last_ordinal;
        let result = (|| -> anyhow::Result<bool> {
            anyhow::ensure!(s.started.is_some_and(|t|t.elapsed()<DEADLINE), "restart preflight timeout");
            for (index, a) in s.anchors.iter_mut().enumerate() {
                ordinal = index + 1;
                if a.preflight_done { continue; }
                stage = "preflight_anchor";
                if a.closed.load(Ordering::Acquire) { anyhow::bail!("restart carrier closed"); }
                if !a.loaded.load(Ordering::Acquire) { continue; }
                stage = "preflight_cookie_request";
                if a.pending.is_none() { a.pending = Some(Pending::get(&a.browser).map_err(anyhow::Error::msg)?); }
                stage = "preflight_cookie_reply";
                if let Some(reply) = a.pending.as_mut().and_then(|p|p.poll()) {
                    let clear = reply.map_err(anyhow::Error::msg)?;
                    stage = "preflight_cookie_schema";
                    if let Some(category) = escrow::capture_refusal_category(&clear) {
                        eprintln!("NEXUSBRO_SUPER_RESTART phase=schema_refused engine={} category={} context_ordinal={}",generation().unwrap_or(0),category,ordinal);
                    }
                    let cookies=CookieSnapshot::from_cdp_result(&clear).map_err(anyhow::Error::msg)?;
                    let _=cookies.session_params().map_err(anyhow::Error::msg)?;
                    let (total, session, persistent) = cookies.counts();
                    eprintln!("NEXUSBRO_SUPER_RESTART phase=preflight_jar engine={} context_ordinal={} legacy={} total={} session={} persistent={}",generation().unwrap_or(0),ordinal,a.legacy,total,session,persistent);
                    a.pending = None; a.preflight_done = true;
                }
            }
            Ok(s.anchors.iter().all(|a|a.preflight_done))
        })();
        s.last_phase=stage; s.last_ordinal=ordinal;
        match result {
            Ok(true) => { s.admitted = true; s.started = Some(Instant::now()); let request = s.prepare.as_ref().unwrap().request.clone(); eprintln!("NEXUSBRO_SUPER_RESTART phase=preflight_accepted engine={} normal_contexts={}",request.engine,s.anchors.len()); Some(request) }
            Ok(false) => None,
            Err(_) => { s.failed = true; eprintln!("NEXUSBRO_SUPER_RESTART phase=capture_refused engine={} stage={} context_ordinal={}",s.prepare.as_ref().unwrap().request.engine,stage,ordinal); None }
        }
    })
}
/// Cancellation is safe only BEFORE sending cookie custody. Accepted secret
/// custody must never be replayed over a resumed, changing live profile.
pub fn take_abort_request() -> Option<crate::app_shutdown_protocol::Request> {
    let old = STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        if !s.failed || s.sent || s.acked || s.global { return None; }
        let request = s.prepare.as_ref()?.request.clone();
        Some((request, std::mem::take(&mut *s)))
    });
    // Native close tasks/callbacks must never run under STATE's RefCell borrow.
    old.map(|(request,state)| { drop(state); request })
}
pub fn abort_complete(request: &crate::app_shutdown_protocol::Request, recovered: bool) {
    eprintln!("NEXUSBRO_SUPER_RESTART phase=abort_complete engine={} recovered={}",request.engine,recovered);
    let reason = if recovered { "cookie_capture_aborted" } else { "cookie_capture_recovery_failed" };
    let _ = emit(serde_json::json!({"tip":"super-restart-refused","request":request,"reason":reason}));
}
/// An explicit whole-app close always wins over an unfinished settings edit.
/// Normal application exit does not promise session-cookie persistence.
pub fn global_shutdown(request: &crate::app_shutdown_protocol::Request) {
    if !request.valid() || generation()!=Some(request.engine) { return; }
    STATE.with(|slot| { let mut s=slot.borrow_mut(); s.global=true; s.failed=false; s.closing=false; });
}
/// Called after every actual ordinary/extra-window close callback, before the
/// normal AppShutdown completion barrier. Carriers remain alive until custody ACK.
pub fn poll(pages_closed: bool) -> bool {
    STATE.with(|slot|{
 let mut s=slot.borrow_mut();
 if s.global {
  if !s.closing { for a in &s.anchors { if let Some(host)=a.browser.host(){host.close_browser(1);} } s.closing=true; }
  return s.anchors.iter().all(|a|a.closed.load(Ordering::Acquire));
 }
 if s.prepare.is_none(){return true;}if s.failed{return false;}if !s.admitted{return false;}
 let mut failure_phase=if s.last_phase.is_empty(){"drain"}else{s.last_phase};
 let mut ordinal=s.last_ordinal;
 let work=(||->anyhow::Result<bool>{
  anyhow::ensure!(s.started.is_some_and(|t|t.elapsed()<DEADLINE),"restart cookie timeout");
  if !pages_closed{return Ok(false);}
  // Once custody is acknowledged, wait only for the close callbacks.
  if s.closing {
   failure_phase="carrier_close";
   return Ok(s.anchors.iter().all(|a|a.closed.load(Ordering::Acquire)));
  }
  failure_phase="anchor_load";
  if let Some((index,_))=s.anchors.iter().enumerate().find(|(_,a)|!a.loaded.load(Ordering::Acquire)){ordinal=index+1;return Ok(false);}
  if !s.loaded_logged{eprintln!("NEXUSBRO_SUPER_RESTART phase=carriers_loaded engine={} normal_contexts={}",s.prepare.as_ref().unwrap().request.engine,s.anchors.len());s.loaded_logged=true;}
  let prepare=s.prepare.as_ref().unwrap().clone();let key=EphemeralKey::from_base64(prepare.key.expose()).map_err(anyhow::Error::msg)?;let profile=profile().ok_or_else(||anyhow::anyhow!("restart profile"))?;
  if !s.sent{
   failure_phase="shared_workers";
   if let Some(browser)=s.anchors.first().map(|a|a.browser.clone()){if !s.shared.poll(&browser)?{return Ok(false);}}
   for (index,a) in s.anchors.iter_mut().enumerate(){
    ordinal=index+1;
    if a.snapshot.is_some(){continue;}
    failure_phase="service_workers";
    // Real page close callbacks completed. Stop
    // context service workers before the final jar read; no late writer is
    // allowed between custody capture and normal CefShutdown.
    if a.workers.is_none(){a.workers=Some(StopWorkers::start(&a.browser)?);}
    if !a.workers.as_ref().unwrap().poll(&a.browser)?{continue;}
    failure_phase="cookie_request";
    if a.pending.is_none(){a.pending=Some(Pending::get(&a.browser).map_err(anyhow::Error::msg)?);}
    failure_phase="cookie_reply";
    if let Some(reply)=a.pending.as_mut().and_then(|p|p.poll()){
     let clear=reply.map_err(anyhow::Error::msg)?;failure_phase="cookie_schema";let cookies=CookieSnapshot::from_cdp_result(&clear).map_err(anyhow::Error::msg)?;
     let (total, session, persistent) = cookies.counts();
     eprintln!("NEXUSBRO_SUPER_RESTART phase=final_jar engine={} context_ordinal={} legacy={} total={} session={} persistent={}",prepare.request.engine,ordinal,a.legacy,total,session,persistent);
     let scope=Scope{profile_key:profile.clone(),context_key:a.key.clone(),generation:prepare.request.engine,attempt:1};
     failure_phase="cookie_seal";
     let sealed=escrow::seal(&scope,&key,&cookies.canonical_bytes()).map_err(anyhow::Error::msg)?;a.pending=None;a.snapshot=Some(ContextSnapshot{scope,sealed});
     failure_phase="cookie_flush";
     let manager=a.context.cookie_manager(None).ok_or_else(||anyhow::anyhow!("restart cookie manager"))?;anyhow::ensure!(manager.flush_store(Some(&mut Flushed::new(a.flushed.clone())))!=0,"restart flush refused");
    }
   }
   if let Some((index,a))=s.anchors.iter().enumerate().find(|(_,a)|a.snapshot.is_none()){
    ordinal=index+1;failure_phase=if a.pending.is_some(){"cookie_reply"}else{"service_workers"};return Ok(false);
   }
   failure_phase="cookie_flush_wait";
   if let Some((index,_))=s.anchors.iter().enumerate().find(|(_,a)|!a.flushed.load(Ordering::Acquire)){ordinal=index+1;return Ok(false);}
   failure_phase="snapshot_export";
   let snapshot=Snapshot{request:prepare.request.clone(),contexts:s.anchors.iter_mut().filter_map(|a|a.snapshot.take()).collect()};
   eprintln!("NEXUSBRO_SUPER_RESTART phase=final_cookie_custody engine={} normal_contexts={}",prepare.request.engine,snapshot.contexts.len());
   let value=serde_json::json!({"tip":"super-restart-snapshot","snapshot":snapshot});let encoded=Zeroizing::new(serde_json::to_string(&value)?);anyhow::ensure!(encoded.len()<=wire::MAX_TOTAL_BYTES,"restart frame bound");s.snapshot_wire=Some(encoded);emit(value)?;s.sent=true;
  }
  failure_phase="parent_custody_ack";
  if !s.acked{return Ok(false);}
  failure_phase="carrier_close";
  if !s.closing{for a in &s.anchors{if let Some(host)=a.browser.host(){host.close_browser(1);}}s.closing=true;}
  Ok(s.anchors.iter().all(|a|a.closed.load(Ordering::Acquire)))
 })();s.last_phase=failure_phase;s.last_ordinal=ordinal;match work{Ok(done)=>{if done{s.anchors.clear();}done},Err(_)=>{s.failed=true;eprintln!("NEXUSBRO_SUPER_RESTART phase=capture_refused engine={} stage={} context_ordinal={}",s.prepare.as_ref().unwrap().request.engine,failure_phase,ordinal);if s.sent { let _=emit(serde_json::json!({"tip":"super-restart-refused","request":s.prepare.as_ref().unwrap().request,"reason":"cookie_custody_or_flush_failed"})); }false}}
})
}
fn pump_until(
    deadline: Instant,
    mut ready: impl FnMut() -> anyhow::Result<bool>,
) -> anyhow::Result<()> {
    loop {
        do_message_loop_work();
        if ready()? {
            return Ok(());
        }
        anyhow::ensure!(Instant::now() < deadline, "restart restore timeout");
        std::thread::sleep(Duration::from_millis(2));
    }
}
fn wait(mut pending: Pending, deadline: Instant) -> anyhow::Result<Zeroizing<Vec<u8>>> {
    let mut reply = None;
    pump_until(deadline, || {
        if let Some(r) = pending.poll() {
            reply = Some(r.map_err(anyhow::Error::msg)?);
            Ok(true)
        } else {
            Ok(false)
        }
    })?;
    Ok(reply.unwrap())
}
/// The parent sends exactly one bounded private stdin frame before the relay.
/// No saved ordinary Browser is created until every normal route jar verifies.
pub fn restore_startup(k: &Konteyner) -> anyhow::Result<()> {
    // Leave room inside the existing 25s parent startup/window deadline.
    let deadline = Instant::now() + Duration::from_secs(20);
    let mut line = Zeroizing::new(String::new());
    let stdin = std::io::stdin();
    let mut reader = std::io::Read::take(stdin.lock(), (wire::MAX_TOTAL_BYTES + 1) as u64);
    reader.read_line(&mut line)?;
    anyhow::ensure!(
        line.len() <= wire::MAX_TOTAL_BYTES && line.ends_with('\n'),
        "restart restore frame bound"
    );
    let restore: wire::Restore = serde_json::from_str(&line)?;
    let profile = profile().ok_or_else(|| anyhow::anyhow!("restart profile"))?;
    anyhow::ensure!(
        generation() == Some(restore.generation)
            && restore.generation != restore.snapshot.request.engine
            && restore
                .snapshot
                .valid_for(&restore.snapshot.request, &profile),
        "restart restore binding"
    );
    anyhow::ensure!(
        !crate::privatnost::process_privatnyj() || restore.snapshot.contexts.is_empty(),
        "private cookie import refused"
    );
    let key = EphemeralKey::from_base64(restore.key.expose()).map_err(anyhow::Error::msg)?;
    let result = (|| -> anyhow::Result<()> {
        for (index, item) in restore.snapshot.contexts.into_iter().enumerate() {
            let ordinal = index + 1;
            let clear =
                escrow::open(&item.scope, &key, &item.sealed).map_err(anyhow::Error::msg)?;
            let cookies = CookieSnapshot::from_cdp_result(&clear).map_err(anyhow::Error::msg)?;
            let mut context = None;
            pump_until(deadline, || {
                context = k
                    .routes
                    .borrow_mut()
                    .restart_open(&item.scope.context_key)?;
                Ok(context.is_some())
            })?;
            let a = anchor(k, item.scope.context_key, context.unwrap())?;
            // NetworkHandler binds StoragePartition only after the actual
            // carrier main-frame renderer/load exists. Browser-context-only
            // ServiceWorker ACKs are not a renderer-readiness proof.
            pump_until(deadline, || Ok(a.loaded.load(Ordering::Acquire)))?;
            let (exp_total, exp_session, _) = cookies.counts();
            let pre_raw = wait(
                Pending::get(&a.browser).map_err(anyhow::Error::msg)?,
                deadline,
            )?;
            let (pre_total, pre_session, pre_persistent) =
                CookieSnapshot::from_cdp_result(&pre_raw)
                    .map(|s| s.counts())
                    .unwrap_or((0, 0, 0));
            eprintln!(
                "NEXUSBRO_SUPER_RESTART phase=restore_pre_jar engine={} context_ordinal={} legacy={} expected_total={} expected_session={} total={} session={} persistent={}",
                restore.generation, ordinal, a.legacy, exp_total, exp_session, pre_total, pre_session, pre_persistent
            );
            wait(
                Pending::restore(&a.browser, &cookies).map_err(anyhow::Error::msg)?,
                deadline,
            )?;
            let readback = wait(
                Pending::get(&a.browser).map_err(anyhow::Error::msg)?,
                deadline,
            )?;
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .as_secs();
            cookies
                .verify_readback_at(&readback, now)
                .map_err(anyhow::Error::msg)?;
            let (rb_total, rb_session, rb_persistent) =
                CookieSnapshot::from_cdp_result(&readback)
                    .map(|s| s.counts())
                    .unwrap_or((0, 0, 0));
            eprintln!(
                "NEXUSBRO_SUPER_RESTART phase=restore_readback_jar engine={} context_ordinal={} legacy={} total={} session={} persistent={}",
                restore.generation, ordinal, a.legacy, rb_total, rb_session, rb_persistent
            );
            if let Some(host) = a.browser.host() {
                host.close_browser(1);
            }
            pump_until(deadline, || Ok(a.closed.load(Ordering::Acquire)))?;
        }
        eprintln!(
            "NEXUSBRO_SUPER_RESTART phase=all_normal_jars_verified engine={}",
            restore.generation
        );
        emit(serde_json::json!({"tip":"super-restart-restored","engine":restore.generation}))?;
        Ok(())
    })();
    if result.is_err() {
        eprintln!("Single-Super cookie restore refused; no ordinary navigation admitted");
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn expired_preflight_never_admits_closure_and_can_abort_without_custody() {
        let request=crate::app_shutdown_protocol::Request{nonce:"ab".repeat(16),engine:4001};
        STATE.with(|slot|{let mut s=slot.borrow_mut();*s=State::default();s.prepare=Some(Prepare{request:request.clone(),key:crate::super_hibernation_protocol::WireKey::new("unused-unit-key".into())});s.started=Some(Instant::now()-DEADLINE-Duration::from_secs(1));});
        assert!(preflight_tick().is_none());
        assert!(!STATE.with(|s|s.borrow().admitted));
        assert_eq!(take_abort_request(),Some(request));assert!(!active());
    }
    #[test]
    fn cancellation_cannot_resume_after_custody_or_override_global_close() {
        let request=crate::app_shutdown_protocol::Request{nonce:"cd".repeat(16),engine:4002};
        STATE.with(|slot|{let mut s=slot.borrow_mut();*s=State::default();s.prepare=Some(Prepare{request:request.clone(),key:crate::super_hibernation_protocol::WireKey::new("unused-unit-key".into())});s.failed=true;s.sent=true;});
        assert!(take_abort_request().is_none());
        STATE.with(|slot|{let mut s=slot.borrow_mut();s.sent=false;s.global=true;});
        assert!(take_abort_request().is_none());
        STATE.with(|slot|*slot.borrow_mut()=State::default());
    }
    #[test]
    fn carrier_close_cannot_destroy_foreign_parent_process_thread_or_identity() {
        assert!(owned_carrier_window(true, true, true, true, true));
        for missing in 0..5 {
            let mut fields = [true; 5];
            fields[missing] = false;
            assert!(!owned_carrier_window(
                fields[0], fields[1], fields[2], fields[3], fields[4]
            ));
        }
    }
    #[test]
    fn carrier_network_readiness_requires_actual_owned_main_blank_load() {
        assert!(carrier_ready(true, true, true, "about:blank"));
        assert!(!carrier_ready(false, true, true, "about:blank"));
        assert!(!carrier_ready(true, false, true, "about:blank"));
        assert!(!carrier_ready(true, true, false, "about:blank"));
        assert!(!carrier_ready(true, true, true, ""));
        assert!(!carrier_ready(true, true, true, "https://example.test/"));
    }
    #[test]
    fn service_worker_stop_requires_enabled_ack_then_exact_stop_ack() {
        let enable = 301;
        assert_eq!(
            worker_ack(0, enable, enable, true, true),
            WorkerAck::SendStop
        );
        assert_eq!(
            worker_ack(3, enable + 1, enable, true, true),
            WorkerAck::Complete
        );
        assert_eq!(
            worker_ack(0, enable + 1, enable, true, true),
            WorkerAck::Fail
        );
        assert_eq!(worker_ack(0, enable, enable, false, true), WorkerAck::Fail);
        assert_eq!(
            worker_ack(3, enable + 1, enable, false, true),
            WorkerAck::Fail
        );
        assert_eq!(worker_ack(0, enable, enable, true, false), WorkerAck::Fail);
        assert_eq!(
            worker_ack(3, enable + 1, enable, true, false),
            WorkerAck::Fail
        );
        assert_eq!(worker_ack(3, enable, enable, true, true), WorkerAck::Ignore);
        assert_eq!(
            worker_ack(0, enable + 2, enable, true, true),
            WorkerAck::Ignore
        );
    }
    #[test]
    fn shared_barrier_never_selects_dedicated_service_page_or_worklet_targets() {
        let bytes=br#"{"targetInfos":[{"targetId":"A1","type":"shared_worker","url":"not-retained"},{"targetId":"A2","type":"worker"},{"targetId":"A3","type":"service_worker"},{"targetId":"A4","type":"page"},{"targetId":"A5","type":"worklet"}]}"#;
        assert_eq!(shared_ids(bytes).unwrap(), vec!["A1"]);
        assert!(shared_ids(
            br#"{"targetInfos":[{"targetId":"bad/target","type":"shared_worker"}]}"#
        )
        .is_err());
        assert!(shared_ids(&vec![b' '; 128 * 1024 + 1]).is_err());
    }
    #[test]
    fn closing_carriers_requires_exported_exact_request_custody_ack() {
        let request = crate::app_shutdown_protocol::Request {
            nonce: "ab".repeat(16),
            engine: 4001,
        };
        STATE.with(|slot| {
            let mut state = slot.borrow_mut();
            *state = State::default();
            state.prepare = Some(Prepare {
                request: request.clone(),
                key: crate::super_hibernation_protocol::WireKey::new(
                    "not-used-by-this-state-test".into(),
                ),
            });
        });
        ack(&request);
        assert!(!STATE.with(|s| s.borrow().acked));
        STATE.with(|s| s.borrow_mut().sent = true);
        let mut stale = request.clone();
        stale.engine += 1;
        ack(&stale);
        assert!(!STATE.with(|s| s.borrow().acked));
        stale = request.clone();
        stale.nonce = "cd".repeat(16);
        ack(&stale);
        assert!(!STATE.with(|s| s.borrow().acked));
        ack(&request);
        assert!(STATE.with(|s| s.borrow().acked));
        STATE.with(|s| *s.borrow_mut() = State::default());
    }
}
