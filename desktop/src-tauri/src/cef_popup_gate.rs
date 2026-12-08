//! Browser-target GLOBAL auto-attachment is a private capability. Arm once
//! before admitting the first real document; release renderer-created children
//! only after native context adoption and their normal timezone bootstrap ACK.
use crate::{
    cef_private_devtools::{self, Ticket},
    memory_bootstrap::{self, Bootstrap},
};
use cef::*;
use serde_json::{json, Value};
use std::{
    cell::RefCell,
    collections::HashMap,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
const DEADLINE: Duration = Duration::from_secs(12);
const MAX_ENTRIES: usize = 4096;
const MAX_QUARANTINED: usize = 64;
struct Entry {
    browser: Browser,
    setup: Arc<Bootstrap>,
    approved: bool,
    result: Arc<Mutex<Option<Option<Value>>>>,
    registration: Option<Registration>,
    target: Option<String>,
    manual_attach_started: bool,
    manual_attach: Option<Ticket>,
    done: bool,
    protected: bool,
    resume_requested: bool,
    resumed: bool,
    resume_started: Option<Instant>,
    close_issued: bool,
    started: Instant,
}
struct Attached {
    target: String,
    waiting: bool,
    paused_on_attach: bool,
    timezone: Option<Ticket>,
    timezone_ready: bool,
    resume: Option<Ticket>,
    close: Option<Ticket>,
    closing: bool,
    started: Instant,
}
#[derive(Default)]
struct State {
    entries: HashMap<i32, Entry>,
    sessions: HashMap<String, Attached>,
    failed: bool,
    discovery: Option<Ticket>,
    discovery_started: bool,
    discovery_ready: bool,
    arm: Option<Ticket>,
    arm_started: bool,
    armed: bool,
}
thread_local! { static STATE:RefCell<State> = RefCell::new(State::default()); }
fn may_arm(discovery_ready: bool, failed: bool, arm_started: bool) -> bool {
    discovery_ready && !failed && !arm_started
}
fn may_attach_normal(
    native: bool,
    approved: bool,
    armed: bool,
    target_known: bool,
    session_known: bool,
    started: bool,
    failed: bool,
) -> bool {
    !native && approved && armed && target_known && !session_known && !started && !failed
}
fn manual_attach_ack(reply: &Value, target: &str, sessions: &[(String, String)]) -> bool {
    token(reply, "sessionId").is_some_and(|session| {
        sessions
            .iter()
            .all(|(id, known)| id != &session || known == target)
    })
}
fn custom() -> bool {
    crate::cef_timezone::desired().is_ok_and(|s| !s.is_empty())
}
wrap_dev_tools_message_observer! {
    struct InfoObserver { browser:i32, id:i32, result:Arc<Mutex<Option<Option<Value>>>> }
    impl DevToolsMessageObserver {
        fn on_dev_tools_method_result(&self,browser:Option<&mut Browser>,message_id:i32,success:i32,result:Option<&[u8]>){
            if message_id!=self.id{return;}
            if !browser.is_some_and(|browser|browser.is_valid()!=0&&browser.identifier()==self.browser){if let Ok(mut slot)=self.result.lock(){*slot=Some(None);}return;}
            let info=if success!=0 { result.filter(|s|s.len()<=65536).and_then(|s|serde_json::from_slice::<Value>(s).ok()).and_then(|v|v.get("targetInfo").cloned()) }else{None};
            if let Ok(mut slot)=self.result.lock(){*slot=Some(info);}
        }
    }
}
wrap_task! {
    struct Begin { browser:Browser, setup:Arc<Bootstrap>, approved:bool }
    impl Task {fn execute(&self){begin(&self.browser,self.setup.clone(),self.approved);}}
}
wrap_task! {
 struct CloseNative{browser:Browser,identity:i32}
 impl Task{fn execute(&self){if self.browser.is_valid()!=0&&self.browser.identifier()==self.identity{if let Some(host)=self.browser.host(){host.close_browser(1);}}}}
}
fn close_native(browser: &Browser) {
    if post_task(
        ThreadId::UI,
        Some(&mut CloseNative::new(browser.clone(), browser.identifier())),
    ) != 1
    {
        if let Some(host) = browser.host() {
            host.close_browser(1);
        }
    }
}
fn ensure_result(done: bool, protected: bool, native: bool) -> bool {
    done && (!native || protected)
}
fn target_protected(
    armed: bool,
    native: bool,
    target: Option<&str>,
    ready: &[(String, bool)],
) -> bool {
    armed
        && target.is_some_and(|target| {
            ready
                .iter()
                .any(|(ready, paused)| ready == target && (!native || *paused))
        })
}
fn resume_timed_out(
    requested: bool,
    resumed: bool,
    started: Option<Instant>,
    now: Instant,
) -> bool {
    requested
        && !resumed
        && started.is_some_and(|started| now.saturating_duration_since(started) > DEADLINE)
}
fn begin(browser: &Browser, setup: Arc<Bootstrap>, approved: bool) {
    let id = browser.identifier();
    let reserved = STATE.with(|s| {
        s.borrow()
            .entries
            .get(&id)
            .is_some_and(|entry| Arc::ptr_eq(&entry.setup, &setup) && !entry.done)
    });
    if !reserved || browser.is_valid() == 0 {
        return;
    }
    let Some(message) = crate::cdp::reserve(1) else {
        STATE.with(|s| {
            if let Some(entry) = s.borrow_mut().entries.get_mut(&id) {
                if let Ok(mut result) = entry.result.lock() {
                    *result = Some(None);
                }
            }
        });
        return;
    };
    let result = Arc::new(Mutex::new(None));
    let mut observer = InfoObserver::new(id, message, result.clone());
    let registration = browser
        .host()
        .and_then(|host| host.add_dev_tools_message_observer(Some(&mut observer)));
    let registered = registration.is_some();
    let old = STATE.with(|s| {
        let mut state = s.borrow_mut();
        let Some(entry) = state
            .entries
            .get_mut(&id)
            .filter(|entry| Arc::ptr_eq(&entry.setup, &setup) && !entry.done)
        else {
            return registration;
        };
        entry.approved = approved;
        entry.result = result.clone();
        std::mem::replace(&mut entry.registration, registration)
    });
    drop(old);
    if !registered || !crate::cdp::send(browser, message, "Target.getTargetInfo", json!({})) {
        if let Ok(mut result) = result.lock() {
            *result = Some(None);
        }
    }
}
/// Called from a CDP observer: only enqueue work, never send nested CDP.
pub fn ensure(browser: &Browser, setup: Arc<Bootstrap>, approved: bool) -> bool {
    if !custom() && setup.native_popup_ticket().is_none() {
        return true;
    }
    let existing = STATE.with(|s| {
        let s = s.borrow();
        s.entries
            .get(&browser.identifier())
            .map(|e| ensure_result(e.done, e.protected, setup.native_popup_ticket().is_some()))
    });
    if let Some(done) = existing {
        return done;
    }
    // Reserve identity before posting, including a failure tombstone. Otherwise
    // two observer completions could enqueue duplicate native registrations.
    let admitted = STATE.with(|s| {
        let mut s = s.borrow_mut();
        if s.entries.len() >= MAX_ENTRIES || s.failed {
            return false;
        }
        s.entries.insert(
            browser.identifier(),
            Entry {
                browser: browser.clone(),
                setup: setup.clone(),
                approved,
                result: Arc::new(Mutex::new(None)),
                registration: None,
                target: None,
                manual_attach_started: false,
                manual_attach: None,
                done: false,
                protected: false,
                resume_requested: false,
                resumed: false,
                resume_started: None,
                close_issued: false,
                started: Instant::now(),
            },
        );
        true
    });
    if !admitted {
        if setup.native_popup_ticket().is_some() {
            close_native(browser);
            return false;
        }
        return true; // Confirmed ordinary timezone remains usable without popup capability.
    }
    if admitted {
        if post_task(
            ThreadId::UI,
            Some(&mut Begin::new(browser.clone(), setup, approved)),
        ) != 1
        {
            STATE.with(|s| {
                if let Some(entry) = s.borrow_mut().entries.get_mut(&browser.identifier()) {
                    if let Ok(mut result) = entry.result.lock() {
                        *result = Some(None);
                    }
                }
            });
        }
    }
    false
}
pub fn opener_ready(browser: i32) -> bool {
    if !custom() {
        return true;
    }
    cef_private_devtools::controller().is_some_and(|c| c.alive())
        && STATE.with(|s| {
            let state = s.borrow();
            !state.failed
                && state
                    .entries
                    .get(&browser)
                    .is_some_and(|e| e.done && e.protected)
        })
}
/// The registry calls this only after actual native adoption and bootstrap.
/// Event delivery can lag the CEF callback; remember intent until its session
/// arrives. A missing/failed session is never silently resumed.
pub fn resume_popup(browser: i32) -> bool {
    if !custom() {
        return true;
    }
    let alive = cef_private_devtools::controller().is_some_and(|c| c.alive());
    let (ready, close) = STATE.with(|s| {
        let mut state = s.borrow_mut();
        let failed = state.failed || !alive;
        let Some(entry) = state.entries.get_mut(&browser) else {
            return (false, None);
        };
        if failed || !entry.done || !entry.protected {
            if entry.setup.native_popup_ticket().is_some() && !entry.close_issued {
                entry.close_issued = true;
                entry.protected = false;
                return (false, Some(entry.browser.clone()));
            }
            return (false, None);
        }
        if !entry.resume_requested {
            entry.resume_requested = true;
            entry.resume_started = Some(Instant::now());
        }
        (true, None)
    });
    if let Some(browser) = close {
        if let Some(host) = browser.host() {
            host.close_browser(1);
        }
    }
    ready
}
pub fn forget(browser: i32) {
    // Drop CEF Registration outside RefCell to avoid destructor reentrancy.
    let old = STATE.with(|s| {
        let mut state = s.borrow_mut();
        let old = state.entries.remove(&browser);
        if let Some(target) = old.as_ref().and_then(|entry| entry.target.as_ref()) {
            state
                .sessions
                .retain(|_, session| &session.target != target);
        }
        old
    });
    drop(old);
}
fn token(value: &Value, key: &str) -> Option<String> {
    value
        .get(key)
        .and_then(Value::as_str)
        .filter(|s| {
            !s.is_empty()
                && s.len() <= 128
                && s.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
        })
        .map(str::to_owned)
}
pub fn poll() {
    let controller = cef_private_devtools::controller();
    let alive = controller.as_ref().is_some_and(|c| c.alive());
    let events = controller
        .as_ref()
        .map(|c| c.take_events(64))
        .unwrap_or_default();
    let mut completed = Vec::new();
    let mut relations = Vec::new();
    let mut close = Vec::new();
    let mut removed = Vec::new();
    STATE.with(|slot|{
        let mut state=slot.borrow_mut();
        // Discovery installs Chromium's force-agent-host-creation observer before
        // arming popup throttling; otherwise Alloy can create its Page host only
        // after navigation already suspended the renderer protocol queue.
        if custom()&&!state.discovery_started&&!state.entries.is_empty(){
            state.discovery_started=true;
            state.discovery=controller.as_ref().filter(|c|c.alive()).and_then(|c|c.send("Target.setDiscoverTargets",json!({"discover":true,"filter":[{"type":"page"},{"exclude":true}]}),None).ok());
            if state.discovery.is_none(){state.failed=true;}
        }
        if let Some(reply)=state.discovery.as_ref().and_then(|ticket|ticket.poll()){
            state.discovery_ready=reply.is_ok();state.discovery=None;
            if !state.discovery_ready{state.failed=true;}
            eprintln!("NEXUSBRO_POPUP_GATE stage=discovery ready={}",state.discovery_ready);
        }
        if may_arm(state.discovery_ready,state.failed,state.arm_started){
            state.arm_started=true;
            state.arm=controller.as_ref().filter(|c|c.alive()).and_then(|c|c.send("Target.setAutoAttach",json!({"autoAttach":true,"waitForDebuggerOnStart":true,"flatten":true,"filter":[{"type":"page"},{"exclude":true}]}),None).ok());
            if state.arm.is_none(){state.failed=true;}
        }
        if let Some(reply)=state.arm.as_ref().and_then(|ticket|ticket.poll()){
            state.armed=state.discovery_ready&&reply.is_ok();state.arm=None;if !state.armed{state.failed=true;}
            eprintln!("NEXUSBRO_POPUP_GATE stage=global_arm ready={}",state.armed);
        }
        for event in events {
            let params=&event["params"];
            match event["method"].as_str(){
                Some("Target.attachedToTarget") if params["targetInfo"]["type"]=="page"=>{
                    let (Some(session),Some(target))=(token(params,"sessionId"),token(&params["targetInfo"],"targetId"))else{state.failed=true;continue;};
                    let waiting=params["waitingForDebugger"].as_bool()==Some(true);
                    eprintln!("NEXUSBRO_POPUP_GATE stage=page_attached waiting={waiting}");
                    if let Some(existing)=state.sessions.get(&session){if existing.target!=target{state.failed=true;}continue;}
                    if state.sessions.len()>=MAX_ENTRIES {
                        state.failed=true;
                        // Bound a final event-burst quarantine. Never resume it;
                        // keep its close ticket just like any other paused target.
                        if waiting&&state.sessions.len()<MAX_ENTRIES+MAX_QUARANTINED{state.sessions.insert(session,Attached{target,waiting,paused_on_attach:waiting,timezone:None,timezone_ready:false,resume:None,close:None,closing:true,started:Instant::now()});}
                        continue;
                    }
                    state.sessions.insert(session,Attached{target,waiting,paused_on_attach:waiting,timezone:None,timezone_ready:false,resume:None,close:None,closing:false,started:Instant::now()});
                },
                Some("Target.attachedToTarget") if params["waitingForDebugger"]==true=>{state.failed=true;},
                Some("Target.detachedFromTarget")=>{if let Some(session)=token(params,"sessionId"){state.sessions.remove(&session);}},
                Some("Target.targetDestroyed")=>{if let Some(target)=token(params,"targetId"){state.sessions.retain(|_,session|session.target!=target);}},
                _=>{}
            }
        }
        for(session_id,session)in state.sessions.iter_mut(){
            if !custom()||session.closing||session.timezone_ready{continue;}
            if session.timezone.is_none(){session.timezone=controller.as_ref().filter(|c|c.alive()).and_then(|c|c.send("Emulation.setTimezoneOverride",json!({"timezoneId":crate::cef_timezone::desired().unwrap_or("")}),Some(session_id)).ok());if session.timezone.is_none(){session.closing=true;}}
            if let Some(reply)=session.timezone.as_ref().and_then(|ticket|ticket.poll()){
                session.timezone=None;session.timezone_ready=reply.is_ok();if !session.timezone_ready{session.closing=true;}
                eprintln!("NEXUSBRO_POPUP_GATE stage=private_timezone_ack ready={}",session.timezone_ready);
            }
        }
        let known_sessions:Vec<(String,String)>=state.sessions.iter().map(|(id,session)|(id.clone(),session.target.clone())).collect();
        let armed=state.armed;
        let ready_targets:Vec<(String,bool)>=state.sessions.values().filter(|session|session.timezone_ready&&!session.closing).map(|session|(session.target.clone(),session.paused_on_attach)).collect();
        let paused_targets:Vec<String>=state.sessions.values().filter(|session|session.paused_on_attach).map(|session|session.target.clone()).collect();
        let rejected_targets:Vec<String>=state.sessions.values().filter(|session|session.closing).map(|session|session.target.clone()).collect();
        let transport_failed=state.failed||custom()&&!alive;
        for (&id,entry) in state.entries.iter_mut(){
            let native=entry.setup.native_popup_ticket().is_some();
            if transport_failed&&entry.done&&native{entry.protected=false;}
            if !entry.done {
                let info=entry.result.lock().ok().and_then(|mut slot|slot.take());
                let failed=if let Some(info)=info{
                    if let Some(info)=info{
                        entry.target=token(&info,"targetId");
                        if let Some(ticket)=entry.setup.native_popup_ticket(){relations.push((ticket,info["openerId"].as_str().is_some_and(|s|!s.is_empty())));}
                        if custom(){entry.target.is_none()}else{entry.done=true;entry.protected=entry.target.is_some();!entry.protected}
                    }else{true}
                }else{false};
                // Ordinary roots hold their original navigation until core and
                // private ACKs. A newly recreated routed root can predate global
                // PAGE discovery; attach this exact CEF-reported target once.
                // Native popups MUST arrive through paused automatic attachment.
                let session_known=entry.target.as_ref().is_some_and(|target|known_sessions.iter().any(|(_,known)|known==target));
                let mut manual_failed=false;
                if custom()&&may_attach_normal(native,entry.approved,armed,entry.target.is_some(),session_known,entry.manual_attach_started,failed||transport_failed){
                    entry.manual_attach_started=true;
                    entry.manual_attach=controller.as_ref().filter(|c|c.alive()).and_then(|c|c.send("Target.attachToTarget",json!({"targetId":entry.target.as_ref().unwrap(),"flatten":true}),None).ok());
                    manual_failed=entry.manual_attach.is_none();
                    eprintln!("NEXUSBRO_POPUP_GATE stage=normal_attach_queued browser={id} queued={}",!manual_failed);
                }
                if let Some(reply)=entry.manual_attach.as_ref().and_then(|ticket|ticket.poll()){
                    entry.manual_attach=None;
                    let ack=reply.as_ref().ok().is_some_and(|value|entry.target.as_deref().is_some_and(|target|manual_attach_ack(value,target,&known_sessions)));
                    manual_failed=!ack;
                    eprintln!("NEXUSBRO_POPUP_GATE stage=normal_attach_ack browser={id} ready={ack}");
                }
                if custom()&&!manual_failed&&entry.manual_attach.is_none()&&target_protected(armed,native,entry.target.as_deref(),&ready_targets){entry.done=true;entry.protected=true;}
                let session_failed=entry.target.as_ref().is_some_and(|target|rejected_targets.contains(target));
                if failed||manual_failed||session_failed||entry.started.elapsed()>DEADLINE||transport_failed{entry.done=true;entry.protected=false;}
                if entry.done {
                    let paused=entry.target.as_ref().is_some_and(|target|paused_targets.contains(target));
                    if entry.protected||!native&&!paused{completed.push((entry.browser.clone(),entry.setup.clone(),entry.approved));}
                    if let Some(registration)=entry.registration.take(){removed.push(registration);}
                    eprintln!("NEXUSBRO_POPUP_GATE browser={id} ready={}",entry.protected);
                }
            }
            // A missing attachedToTarget event is not success. Retain the
            // linked resume intent only for one bounded deadline.
            if native&&resume_timed_out(entry.resume_requested,entry.resumed,entry.resume_started,Instant::now()){entry.protected=false;}
            let paused=entry.target.as_ref().is_some_and(|target|paused_targets.contains(target));
            if (native||paused)&&entry.done&&!entry.protected&&!entry.close_issued{entry.close_issued=true;close.push(entry.browser.clone());}
        }
        let requests:Vec<String>=state.entries.values().filter(|entry|entry.resume_requested&&entry.done&&entry.protected&&!entry.close_issued).filter_map(|entry|entry.target.clone()).collect();
        let mut resumed=Vec::new();let mut failed_targets=Vec::new();
        for (session_id,session) in state.sessions.iter_mut(){
            if !session.waiting&&!session.closing{continue;}
            if !session.closing&&session.timezone_ready&&session.resume.is_none()&&requests.contains(&session.target){
                session.resume=controller.as_ref().filter(|c|c.alive()).and_then(|c|c.send("Runtime.runIfWaitingForDebugger",json!({}),Some(session_id)).ok());
                if session.resume.is_none(){session.closing=true;failed_targets.push(session.target.clone());}
            }
            if let Some(reply)=session.resume.as_ref().and_then(|ticket|ticket.poll()){
                session.resume=None;
                if reply.is_ok(){session.waiting=false;resumed.push(session.target.clone());eprintln!("NEXUSBRO_POPUP_GATE stage=renderer_resumed");}
                else{session.closing=true;failed_targets.push(session.target.clone());}
            }
            if session.waiting&&(session.started.elapsed()>DEADLINE||transport_failed){session.closing=true;failed_targets.push(session.target.clone());}
            if session.closing&&session.close.is_none(){
                // Keep the close ticket until its ACK (unlike a fire-and-forget
                // dropped ticket). Known native surfaces also close by HWND.
                session.close=controller.as_ref().filter(|c|c.alive()).and_then(|c|c.send("Target.closeTarget",json!({"targetId":session.target}),None).ok());
            }
            if let Some(reply)=session.close.as_ref().and_then(|ticket|ticket.poll()){
                if !reply.is_ok_and(|value|value.get("success").and_then(Value::as_bool)!=Some(false)){failed_targets.push(session.target.clone());}
                // Do not call it resumed or silently remove its ownership:
                // actual detached/targetDestroyed events retire the session.
                session.waiting=false;session.closing=false;
            }
        }
        for entry in state.entries.values_mut(){
            if entry.target.as_ref().is_some_and(|target|resumed.contains(target)){entry.resumed=true;}
            if entry.target.as_ref().is_some_and(|target|failed_targets.contains(target))&&entry.setup.native_popup_ticket().is_some(){
                entry.protected=false;if !entry.close_issued{entry.close_issued=true;close.push(entry.browser.clone());}
            }
        }
    });
    drop(removed);
    for (ticket, related) in relations {
        crate::cef_vkladki::web_popup::set_related(ticket, related);
    }
    for browser in close {
        if let Some(host) = browser.host() {
            host.close_browser(1);
        }
    }
    for (browser, setup, approved) in completed {
        let normal = setup.native_popup_ticket().is_none();
        memory_bootstrap::popup_gate_finished(&browser, setup, approved);
        // Finish schedules original ordinary navigation only after core ACKs.
        // The next regular poll then releases a newly paused ordinary page.
        if normal {
            let _ = resume_popup(browser.identifier());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_approved_known_ordinary_roots_allow_one_manual_attach() {
        assert!(may_attach_normal(
            false, true, true, true, false, false, false
        ));
        assert!(!may_attach_normal(
            true, true, true, true, false, false, false
        ));
        assert!(!may_attach_normal(
            false, false, true, true, false, false, false
        ));
        assert!(!may_attach_normal(
            false, true, false, true, false, false, false
        ));
        assert!(!may_attach_normal(
            false, true, true, false, false, false, false
        ));
        assert!(!may_attach_normal(
            false, true, true, true, true, false, false
        ));
        assert!(!may_attach_normal(
            false, true, true, true, false, true, false
        ));
        assert!(!may_attach_normal(
            false, true, true, true, false, false, true
        ));
    }
    #[test]
    fn manual_attach_ack_never_authorizes_a_foreign_or_malformed_session() {
        let known = vec![("owned-session".into(), "owned-target".into())];
        assert!(manual_attach_ack(
            &json!({"sessionId":"owned-session"}),
            "owned-target",
            &known
        ));
        assert!(!manual_attach_ack(
            &json!({"sessionId":"owned-session"}),
            "foreign-target",
            &known
        ));
        assert!(!manual_attach_ack(&json!({}), "owned-target", &known));
        assert!(!manual_attach_ack(
            &json!({"sessionId":"bad/session"}),
            "owned-target",
            &known
        ));
        // A valid ACK alone does not satisfy target_protected: actual attached
        // session TZ ACK remains mandatory, with paused=true for native popups.
        assert!(manual_attach_ack(
            &json!({"sessionId":"new-session"}),
            "owned-target",
            &known
        ));
        assert!(!target_protected(true, false, Some("owned-target"), &[]));
    }
    #[test]
    fn discovery_ack_must_precede_one_time_global_arm() {
        assert!(!may_arm(false, false, false)); // discovery pending
        assert!(!may_arm(false, true, false)); // discovery failed
        assert!(may_arm(true, false, false)); // ACK allows first arm
        assert!(!may_arm(true, false, true)); // no repeated arm
        assert!(!may_arm(true, true, false)); // transport failure stays closed
    }
    #[test]
    fn a_native_failure_never_reenters_successful_bootstrap_finish() {
        assert!(!ensure_result(false, true, true));
        assert!(!ensure_result(true, false, true));
        assert!(ensure_result(true, true, true));
        // Ordinary pages already have their timezone ACK: unavailable popup pipe
        // disables future popups, without breaking normal browsing.
        assert!(ensure_result(true, false, false));
    }
    #[test]
    fn arm_ack_alone_cannot_admit_an_unpaused_native_popup() {
        let unpaused = vec![("owned".to_owned(), false)];
        let paused = vec![("owned".to_owned(), true)];
        assert!(!target_protected(true, true, Some("owned"), &unpaused));
        assert!(target_protected(true, false, Some("owned"), &unpaused));
        assert!(target_protected(true, true, Some("owned"), &paused));
        assert!(!target_protected(false, true, Some("owned"), &paused));
        assert!(!target_protected(true, true, Some("foreign"), &paused));
        assert!(!target_protected(true, true, Some("owned"), &[]));
    }
    #[test]
    fn a_missing_attach_event_does_not_leave_resume_intent_unbounded() {
        let start = Instant::now();
        let late = start + DEADLINE + Duration::from_millis(1);
        assert!(resume_timed_out(true, false, Some(start), late));
        assert!(!resume_timed_out(true, true, Some(start), late));
        assert!(!resume_timed_out(false, false, Some(start), late));
        assert!(!resume_timed_out(true, false, Some(start), start));
    }
}
