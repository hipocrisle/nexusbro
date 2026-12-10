//! Register the early observer after Chromium conditional DOM features, before
//! any real page navigation. Missing/late bootstrap never authorizes unloading.
use cef::*;
use rand_core::{OsRng, RngCore};
use std::{
    cell::RefCell,
    collections::HashMap,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
};
thread_local! {static REGISTRATIONS:RefCell<HashMap<i32,Registration>>=Default::default();}
pub struct Bootstrap {
    pending: AtomicBool,
    approved: AtomicBool,
    closed: AtomicBool,
    seen_real: AtomicBool,
    initial_target_failed: AtomicBool,
    initial_blank_pending: AtomicBool,
    target: Mutex<String>,
    name: String,
    nonce: String,
    timezone: String,
    timezone_approved: AtomicBool,
    timezone_targets: crate::cef_timezone::TargetState,
    native_popup_ticket: Option<u64>,
    native_popup_window: bool,
}
impl Bootstrap {
    pub fn new(target: &str) -> anyhow::Result<Arc<Self>> {
        let timezone=crate::cef_timezone::desired().map_err(|reason|anyhow::anyhow!("Не удалось применить часовой пояс супервкладки: {reason}"))?;
        Self::with_timezone(target,timezone)
    }
    pub fn new_native_popup(target:&str,timezone:&str,ticket:u64,window_surface:bool)->anyhow::Result<Arc<Self>>{
        Self::with_mode(target,timezone,Some(ticket),window_surface)
    }
    pub fn native_popup_ticket(&self)->Option<u64>{self.native_popup_ticket}
    pub fn native_popup_window(&self)->bool{self.native_popup_window}
    fn may_replace_initial_document(&self)->bool{self.native_popup_ticket.is_none()}
    fn with_timezone(target:&str,timezone:&str)->anyhow::Result<Arc<Self>>{
        Self::with_mode(target,timezone,None,false)
    }
    fn with_mode(target:&str,timezone:&str,native_popup_ticket:Option<u64>,native_popup_window:bool)->anyhow::Result<Arc<Self>>{
        if !crate::timezone_protocol::valid_id(timezone){anyhow::bail!("Недопустимый часовой пояс супервкладки");}
        let mut bytes = [0u8; 32];
        OsRng
            .try_fill_bytes(&mut bytes)
            .map_err(|_| anyhow::anyhow!("Не удалось подготовить защиту вкладки"))?;
        let hex = |bytes: &[u8]| bytes.iter().map(|v| format!("{v:02x}")).collect::<String>();
        Ok(Arc::new(Self {
            pending: AtomicBool::new(true),
            approved: AtomicBool::new(false),
            closed: AtomicBool::new(false),
            seen_real: AtomicBool::new(false),
            initial_target_failed: AtomicBool::new(false),
            initial_blank_pending: AtomicBool::new(true),
            target: Mutex::new(target.into()),
            name: format!("__nb_memory_{}", hex(&bytes[..16])),
            nonce: hex(&bytes[16..]),
            timezone: timezone.into(),
            timezone_approved: AtomicBool::new(timezone.is_empty()),
            timezone_targets:Arc::new(Mutex::new(crate::timezone_targets::Targets::default())),
            native_popup_ticket,
            native_popup_window,
        }))
    }
    pub fn extra(&self) -> anyhow::Result<DictionaryValue> {
        let value = dictionary_value_create()
            .ok_or_else(|| anyhow::anyhow!("Не удалось подготовить параметры вкладки"))?;
        value.set_string(
            Some(&CefString::from("nb_memory_name")),
            Some(&CefString::from(self.name.as_str())),
        );
        value.set_string(
            Some(&CefString::from("nb_memory_nonce")),
            Some(&CefString::from(self.nonce.as_str())),
        );
        Ok(value)
    }
    pub fn timezone_ready(&self)->bool{
        crate::timezone_protocol::navigation_allowed(&self.timezone,self.timezone_approved.load(Ordering::Acquire))
            &&self.timezone_targets.lock().map(|s|!s.failed()).unwrap_or(false)
    }
    pub fn approved(&self) -> bool {
        self.approved.load(Ordering::Acquire) && !self.closed.load(Ordering::Acquire) && self.timezone_ready()
    }
    /// User navigation before setup supersedes the initial saved URL. No page
    /// can run before its script-on-new-document has been registered.
    /// Only the explicitly requested initial owned blank may lack a URL/method
    /// in CEF's first callbacks. This never identifies an HTTP bootstrap blank.
    pub fn owned_blank_navigation(&self,url:&str)->bool{
        self.may_replace_initial_document()&&self.approved()&&!self.seen_real.load(Ordering::Acquire)
            &&self.target.lock().unwrap().as_str()=="about:blank"
            &&(url.is_empty()||url=="about:blank")
    }
    pub fn rejects_initial_document(&self, url: &str) -> bool {
        self.may_replace_initial_document()&&(url.is_empty() || url == "about:blank")
            && self.target.lock().unwrap().as_str() != "about:blank"
    }
    /// Permit only the browser's first internal blank navigation. It starts the
    /// renderer needed to acknowledge CDP registration, while real URLs wait.
    pub fn allow_initial_blank(&self, url: &str) -> bool {
        url == "about:blank" && self.initial_blank_pending.swap(false, Ordering::AcqRel)
    }
    pub fn defer(&self, url: &str) -> bool {
        // A Chromium-created popup owns its original request, including POST,
        // inherited empty documents and the opener's synchronous document.write.
        if !self.may_replace_initial_document(){return false;}
        if (self.pending.load(Ordering::Acquire)||!self.timezone_ready()) && !url.is_empty() {
            *self.target.lock().unwrap() = url.into();
            true
        } else {
            false
        }
    }
    pub fn skip_address(&self, url: &str) -> bool {
        if !url.is_empty() && url != "about:blank" {
            self.seen_real.store(true, Ordering::Release);
            return false;
        }
        !self.seen_real.load(Ordering::Acquire)
            && self.target.lock().unwrap().as_str() != "about:blank"
    }
    /// Terminal network failure ends the initial loading wait, not the initial
    /// blank/history suppression. Called only after a native latest-URL error.
    pub fn mark_terminal_failure(&self,browser:i32,failed_url:&str,epoch:u64)->Option<String>{
        if self.closed.load(Ordering::Acquire)||self.pending.load(Ordering::Acquire)
            ||crate::memory_guard::native_error_epoch(browser,failed_url)!=Some(epoch){return None;}
        let logical_target=self.target.lock().unwrap().clone();
        self.initial_target_failed.store(true,Ordering::Release);Some(logical_target)
    }
    pub fn waiting_for_target(&self) -> bool {
        !self.initial_target_failed.load(Ordering::Acquire)
            && !self.seen_real.load(Ordering::Acquire)
            && self.target.lock().unwrap().as_str() != "about:blank"
    }
    pub fn close(&self, identity: i32) {
        self.closed.store(true, Ordering::Release);
        if let Ok(mut targets)=self.timezone_targets.lock(){targets.clear();}
        self.pending.store(false, Ordering::Release);
        self.approved.store(false, Ordering::Release);
        REGISTRATIONS.with(|r| {
            r.borrow_mut().remove(&identity);
        });
    }
}
fn requires_native_host_navigation(target: &str) -> bool {
    reqwest::Url::parse(target)
        .ok()
        .is_some_and(|u| matches!(u.scheme(), "file" | "nb-lite" | "nb-start"))
}

fn finish(browser: &Browser, setup: &Arc<Bootstrap>, approved: bool) {
    if setup.closed.load(Ordering::Acquire) || !setup.pending.load(Ordering::Acquire) {
        return;
    }
    // Existing memory-only failure may keep pages live. A requested timezone
    // is different: never expose the real page with the host's fallback zone.
    if !setup.timezone_ready(){
        if !setup.pending.swap(false,Ordering::AcqRel){return;}
        setup.approved.store(false,Ordering::Release);
        eprintln!("NEXUSBRO_TIMEZONE stage=blocked browser={} reason=ack_missing_or_failed",browser.identifier());
        if let Some(ticket)=setup.native_popup_ticket(){
            // Never replace a popup's document or turn a failed timezone guard
            // into a navigable host-zone page. Close only this owned browser.
            crate::cef_vkladki::web_popup::bootstrap_ready(ticket,false);
            if post_task(ThreadId::UI,Some(&mut NativePopupBootstrapClose::new(browser.clone())))!=1 {
                // A failed task queue cannot turn the failed guard into a
                // live host-zone popup. close_browser sends no nested CDP.
                if let Some(host)=browser.host(){host.close_browser(1);}
            }
            return;
        }
        // Static application error on our initial blank only. No real URL,
        // page code, Date shim or untrusted timezone value is evaluated.
        if browser.is_valid()!=0&&!setup.seen_real.load(Ordering::Acquire){
            if let Some(frame)=browser.main_frame().filter(|f|f.is_main()!=0){
                let current=CefString::from(&frame.url()).to_string();
                if current.is_empty()||current=="about:blank"{
                    frame.execute_java_script(Some(&CefString::from("document.documentElement.style.cssText='background:#18191b;color:#e5e5e7;font:14px/1.6 system-ui;padding:32px';(document.body||document.documentElement.appendChild(document.createElement('body'))).textContent='Не удалось применить часовой пояс. Страница не открыта.';")),None,0);
                }
            }
        }
        return;
    }
    if !crate::cef_timezone::root_ready(browser,&setup.timezone,&setup.timezone_targets){return;}
    if !crate::cef_popup_gate::ensure(browser,setup.clone(),approved){return;}
    if !setup.pending.swap(false,Ordering::AcqRel){return;}
    setup.approved.store(approved, Ordering::Release);
    eprintln!(
        "NEXUSBRO_MEMORY_BOOTSTRAP browser={} registered={approved} safety={}",
        browser.identifier(),
        if approved { "early" } else { "keep" }
    );
    if let Some(ticket)=setup.native_popup_ticket(){
        crate::cef_vkladki::web_popup::bootstrap_ready(ticket,setup.timezone_ready());
        return; // No load_url, location.replace, or owned-blank recreation EVER.
    }
    if browser.is_valid() == 0 {
        return;
    }
    let target = setup.target.lock().unwrap().clone();
    if approved&&target=="about:blank"{
        // The first internal blank predates script registration. Recreate only
        // the explicitly requested owned blank, so it gets the same early
        // observer and full media/edit protections as a normal web document.
        if let Some(frame)=browser.main_frame(){
            let current=CefString::from(&frame.url()).to_string();
            eprintln!("NEXUSBRO_MEMORY_BOOTSTRAP stage=owned_blank browser={} initial_empty={} initial_blank={}",browser.identifier(),current.is_empty(),current=="about:blank");
            if setup.owned_blank_navigation(&current){
                // Some CEF initial-empty callbacks omit the GET method entirely.
                // Seed only this owned navigation, never unknown web documents.
                crate::memory_guard::navigation_to(browser.identifier(),true,"about:blank");
                frame.execute_java_script(Some(&CefString::from("location.replace(\"about:blank\")")),None,0);
            }
        }
    }
    if !target.is_empty() && target != "about:blank" {
        if let Some(frame) = browser.main_frame() {
            // Local files and DISPLAY_ISOLATED internal player documents must be
            // opened by the native host. JavaScript from the opaque bootstrap
            // blank is forbidden to navigate to file:// or nb-lite://; do not
            // weaken Chromium's scheme isolation.
            if requires_native_host_navigation(&target) {
                frame.load_url(Some(&CefString::from(target.as_str())));
            } else if CefString::from(&frame.url()).to_string() == "about:blank" {
                // The blank exists only to start Chromium, not as a user history
                // entry. Replace it rather than append a second navigation.
                let script = format!("location.replace({});", serde_json::json!(target));
                frame.execute_java_script(Some(&CefString::from(script.as_str())), None, 0);
            } else {
                frame.load_url(Some(&CefString::from(target.as_str())));
            }
        }
    }
}
/// Gate callback already executes on the CEF UI queue. Re-entering finish
/// requires the same retained Bootstrap and cannot replay a consumed finish.
pub fn popup_gate_finished(browser:&Browser,setup:Arc<Bootstrap>,approved:bool){
    finish(browser,&setup,approved);
}
wrap_task! {
    struct NativePopupBootstrapClose{browser:Browser}
    impl Task{fn execute(&self){if let Some(host)=self.browser.host(){host.close_browser(1);}}}
}
fn registration_params(setup:&Bootstrap)->serde_json::Value{
    let owned_blank={setup.may_replace_initial_document()&&setup.target.lock().unwrap().as_str()=="about:blank"};
    serde_json::json!({
        "source":crate::cef_memory_renderer::new_document_script(&setup.name,&setup.nonce,owned_blank),
        // finish() performs a fresh history-neutral navigation AFTER this ACK.
        // Capturing the initial empty document as well creates a second native
        // token whose delayed IPC can consume that fresh navigation's GET epoch.
        "runImmediately":false
    })
}
wrap_dev_tools_message_observer! {
    struct BootstrapObserver{setup:Arc<Bootstrap>,message:i32,enable:i32,timezone:i32,attach:i32}
    impl DevToolsMessageObserver{
        fn on_dev_tools_message(&self,browser:Option<&mut Browser>,message:Option<&[u8]>)->i32{
            if self.timezone!=0&&!self.setup.closed.load(Ordering::Acquire){if let(Some(browser),Some(message))=(browser,message){crate::cef_timezone::observe(browser,&self.setup.timezone,&self.setup.timezone_targets,message);}}
            0 // Never consume another native observer's CDP message.
        }
        fn on_dev_tools_method_result(&self,browser:Option<&mut Browser>,message_id:i32,success:i32,result:Option<&[u8]>){
            if message_id!=self.message && message_id!=self.enable && (self.timezone==0||message_id!=self.timezone)&&(self.attach==0||message_id!=self.attach){return;}
            let Some(browser)=browser else{return;};
            if !self.setup.pending.load(Ordering::Acquire){return;}
            if message_id==self.enable{
                eprintln!("NEXUSBRO_MEMORY_BOOTSTRAP stage=page_enable browser={} success={}",browser.identifier(),success!=0);
                if success==0{finish(browser,&self.setup,false);return;}
                if self.timezone!=0{
                    eprintln!("NEXUSBRO_TIMEZONE stage=autoattach browser={}",browser.identifier());
                    if !crate::cdp::send_deferred(browser,self.attach,"Target.setAutoAttach",crate::cef_timezone::auto_attach_params()){finish(browser,&self.setup,false);}
                }else{
                    let params=registration_params(&self.setup);
                    if !crate::cdp::send_deferred(browser,self.message,"Page.addScriptToEvaluateOnNewDocument",params){finish(browser,&self.setup,false);}
                }
                return;
            }
            if self.attach!=0&&message_id==self.attach{
                eprintln!("NEXUSBRO_TIMEZONE stage=autoattach_ack browser={} success={}",browser.identifier(),success!=0);
                if success==0{finish(browser,&self.setup,false);return;}
                if !crate::cdp::send_deferred(browser,self.timezone,"Emulation.setTimezoneOverride",serde_json::json!({"timezoneId":self.setup.timezone})){finish(browser,&self.setup,false);}
                return;
            }
            if self.timezone!=0&&message_id==self.timezone{
                eprintln!("NEXUSBRO_TIMEZONE stage=ack browser={} success={}",browser.identifier(),success!=0);
                if success==0{finish(browser,&self.setup,false);return;}
                self.setup.timezone_approved.store(true,Ordering::Release);
                let params=registration_params(&self.setup);
                if !crate::cdp::send_deferred(browser,self.message,"Page.addScriptToEvaluateOnNewDocument",params){finish(browser,&self.setup,false);}
                return;
            }
            let registered=success!=0&&result.filter(|s|s.len()<4096).and_then(|s|serde_json::from_slice::<serde_json::Value>(s).ok()).is_some_and(|v|v["identifier"].as_str().is_some_and(|s|!s.is_empty()));
            eprintln!("NEXUSBRO_MEMORY_BOOTSTRAP stage=method_result browser={} success={} identifier_present={} error_code={}",browser.identifier(),success!=0,registered,result.filter(|s|s.len()<4096).and_then(|s|serde_json::from_slice::<serde_json::Value>(s).ok()).and_then(|v|v["code"].as_i64()).unwrap_or(0));
            finish(browser,&self.setup,registered);
        }
    }
}
wrap_task! {
    struct BootstrapTimeout{browser:Browser,setup:Arc<Bootstrap>}
    impl Task{fn execute(&self){if self.setup.pending.load(Ordering::Acquire){eprintln!("NEXUSBRO_MEMORY_BOOTSTRAP stage=deadline browser={}",self.browser.identifier());}finish(&self.browser,&self.setup,false);}}
}
wrap_task! {
    struct StartBootstrap{browser:Browser,identity:i32,setup:Arc<Bootstrap>}
    impl Task{fn execute(&self){
        if self.browser.is_valid()==0 || self.browser.identifier()!=self.identity
            || self.setup.closed.load(Ordering::Acquire) || !self.setup.pending.load(Ordering::Acquire){return;}
        start_now(&self.browser,self.setup.clone());
    }}
}
/// OnAfterCreated precedes the popup's RenderFrameCreated callback. Executing
/// Page.enable inside that callback creates a DevTools host with an unready
/// renderer channel during the popup pause (CEF #4308). Finish creation first.
pub fn start(browser:&Browser,setup:Arc<Bootstrap>){
    if setup.closed.load(Ordering::Acquire)||!setup.pending.load(Ordering::Acquire){return;}
    if post_task(ThreadId::UI,Some(&mut StartBootstrap::new(browser.clone(),browser.identifier(),setup.clone())))!=1{
        finish(browser,&setup,false);
    }
}
fn start_now(browser: &Browser, setup: Arc<Bootstrap>) {
    let timezone_required=!setup.timezone.is_empty();
    let Some(enable) = crate::cdp::reserve(if timezone_required{4}else{2}) else {
        finish(browser, &setup, false);
        return;
    };
    let attach=if timezone_required{enable+1}else{0};
    let timezone=if timezone_required{enable+2}else{0};
    let message = enable + if timezone_required{3}else{1};
    let Some(host) = browser.host() else {
        eprintln!(
            "NEXUSBRO_MEMORY_BOOTSTRAP stage=host_missing browser={}",
            browser.identifier()
        );
        finish(browser, &setup, false);
        return;
    };
    let Some(registration) = host.add_dev_tools_message_observer(Some(
        &mut BootstrapObserver::new(setup.clone(), message, enable, timezone, attach),
    )) else {
        finish(browser, &setup, false);
        return;
    };
    eprintln!(
        "NEXUSBRO_MEMORY_BOOTSTRAP stage=observer_ready browser={}",
        browser.identifier()
    );
    REGISTRATIONS.with(|r| {
        r.borrow_mut().insert(browser.identifier(), registration);
    });
    if !crate::cdp::send(browser, enable, "Page.enable", serde_json::json!({})) {
        eprintln!(
            "NEXUSBRO_MEMORY_BOOTSTRAP stage=command_rejected browser={}",
            browser.identifier()
        );
        finish(browser, &setup, false);
        return;
    }
    if post_delayed_task(
        ThreadId::UI,
        Some(&mut BootstrapTimeout::new(browser.clone(), setup.clone())),
        8000,
    ) != 1
    {
        eprintln!(
            "NEXUSBRO_MEMORY_BOOTSTRAP stage=timer_rejected browser={}",
            browser.identifier()
        );
        finish(browser, &setup, false);
    }
}

#[cfg(test)]
mod owned_blank_tests {
    use super::*;
    #[test]
    fn only_approved_initial_owned_blank_can_use_empty_native_metadata(){
        let owned=Bootstrap::with_timezone("about:blank","").unwrap();
        assert!(!owned.owned_blank_navigation(""));
        owned.approved.store(true,Ordering::Release);
        assert!(owned.owned_blank_navigation(""));assert!(owned.owned_blank_navigation("about:blank"));
        assert!(!owned.owned_blank_navigation("https://site.test/"));
        owned.skip_address("https://site.test/");assert!(!owned.owned_blank_navigation("about:blank"));
        let web=Bootstrap::with_timezone("https://site.test/","").unwrap();web.approved.store(true,Ordering::Release);
        assert!(!web.owned_blank_navigation(""));assert!(!web.owned_blank_navigation("about:blank"));assert!(web.rejects_initial_document("about:blank"));
        let closed=Bootstrap::with_timezone("about:blank","").unwrap();closed.approved.store(true,Ordering::Release);closed.closed.store(true,Ordering::Release);
        assert!(!closed.owned_blank_navigation("about:blank"));
    }
    #[test]
    fn registration_never_captures_the_old_initial_document(){
        for target in ["about:blank","https://site.test/","about:blank#fragment",""]{
            let setup=Bootstrap::with_timezone(target,"").unwrap();
            let params=registration_params(&setup);
            assert_eq!(params["runImmediately"],false);
            let source=params["source"].as_str().unwrap();
            assert!(source.contains(if target=="about:blank"{"const nativeOwnedBlank=true;"}else{"const nativeOwnedBlank=false;"}));
        }
    }

    #[test]
    fn terminal_error_releases_loading_wait_without_arming_initial_blank(){
        let browser=908;let target="https://logical.test/";let failed="https://redirected.test/";
        let setup=Bootstrap::with_timezone(target,"").unwrap();
        crate::memory_guard::navigation_to(browser,true,failed);
        assert!(crate::memory_guard::native_load_error(browser,failed));
        let epoch=crate::memory_guard::native_error_epoch(browser,failed).unwrap();
        assert!(setup.waiting_for_target());assert!(setup.mark_terminal_failure(browser,failed,epoch).is_none());
        setup.approved.store(true,Ordering::Release);
        assert!(setup.mark_terminal_failure(browser,failed,epoch).is_none()); // registration pending
        setup.pending.store(false,Ordering::Release);
        assert!(setup.mark_terminal_failure(browser,"https://different.test/",epoch).is_none());
        assert!(setup.mark_terminal_failure(browser,failed,epoch+1).is_none());assert!(setup.waiting_for_target());
        assert_eq!(setup.mark_terminal_failure(browser,failed,epoch).as_deref(),Some(target));
        assert!(!setup.waiting_for_target());assert!(!setup.seen_real.load(Ordering::Acquire));
        assert!(setup.skip_address("about:blank"));assert!(setup.rejects_initial_document("about:blank"));
        assert!(!setup.owned_blank_navigation("about:blank"));
        crate::memory_guard::navigation_to(browser,true,failed); // same-URL retry invalidates old event
        assert!(setup.mark_terminal_failure(browser,failed,epoch).is_none());
        assert!(crate::memory_guard::native_load_error(browser,failed));
        let next=crate::memory_guard::native_error_epoch(browser,failed).unwrap();
        setup.closed.store(true,Ordering::Release);assert!(setup.mark_terminal_failure(browser,failed,next).is_none());
        crate::memory_guard::closed(browser);
    }

    #[test]
    fn unknown_safety_can_stop_loading_without_granting_document_approval(){
        let browser=909;let url="https://failed.test/";let setup=Bootstrap::with_timezone(url,"").unwrap();
        crate::memory_guard::navigation_to(browser,true,url);assert!(crate::memory_guard::native_load_error(browser,url));
        let epoch=crate::memory_guard::native_error_epoch(browser,url).unwrap();
        setup.pending.store(false,Ordering::Release); // finish(approved=false), safety remains unknown
        assert!(!setup.approved());assert!(crate::memory_guard::reason(browser).is_some());
        assert!(setup.mark_terminal_failure(browser,url,epoch).is_some());assert!(!setup.waiting_for_target());
        assert!(!setup.approved());assert!(crate::memory_guard::reason(browser).is_some());
        assert!(setup.rejects_initial_document("about:blank"));assert!(setup.skip_address("about:blank"));
        crate::memory_guard::closed(browser);
    }

    #[test]
    fn native_popup_never_defers_or_claims_replaceable_initial_document(){
        for target in ["about:blank","", "https://site.test/post"]{
            for surface in [false,true]{
                let setup=Bootstrap::new_native_popup(target,"Asia/Almaty",19,surface).unwrap();
                assert_eq!(setup.native_popup_ticket(),Some(19));
                assert_eq!(setup.native_popup_window(),surface);
                assert!(!setup.may_replace_initial_document());
                for url in ["", "about:blank", "https://site.test/redirect"]{
                    assert!(!setup.defer(url));
                    assert!(!setup.rejects_initial_document(url));
                    assert!(!setup.owned_blank_navigation(url));
                }
                assert_eq!(setup.target.lock().unwrap().as_str(),target);
                setup.pending.store(false,Ordering::Release);
                setup.approved.store(true,Ordering::Release);
                setup.timezone_approved.store(true,Ordering::Release);
                assert!(!setup.owned_blank_navigation("about:blank"));
                assert!(!setup.defer("https://other.test/"));
                assert_eq!(setup.target.lock().unwrap().as_str(),target);
                let params=registration_params(&setup);
                assert_eq!(params["runImmediately"],false);
                assert!(params["source"].as_str().unwrap().contains("const nativeOwnedBlank=false;"));
            }
        }
        let normal=Bootstrap::with_timezone("about:blank","").unwrap();
        assert_eq!(normal.native_popup_ticket(),None);assert!(!normal.native_popup_window());
        assert!(normal.may_replace_initial_document());
    }
    #[test]
    fn timezone_failure_keeps_all_later_real_navigation_deferred(){
        let setup=Bootstrap::with_timezone("https://site.test/","Asia/Almaty").unwrap();
        assert!(!setup.timezone_ready());assert!(!setup.approved());
        assert!(setup.allow_initial_blank("about:blank"));
        assert!(!setup.allow_initial_blank("about:blank"));
        assert!(setup.defer("https://site.test/"));
        setup.pending.store(false,Ordering::Release); // failed ACK or deadline
        assert!(setup.defer("https://other.test/"));assert!(!setup.approved());
        setup.timezone_approved.store(true,Ordering::Release);
        assert!(setup.timezone_ready());assert!(!setup.defer("https://site.test/"));
    }
    #[test]
    fn default_system_does_not_wait_for_a_timezone_command(){
        let setup=Bootstrap::with_timezone("https://site.test/","").unwrap();
        assert!(setup.timezone_ready());
        setup.pending.store(false,Ordering::Release);
        assert!(!setup.defer("https://site.test/"));
    }

    #[test]
    fn isolated_internal_player_and_file_schemes_require_native_host_navigation() {
        assert!(requires_native_host_navigation("file:///tmp/page.html"));
        assert!(requires_native_host_navigation(
            "nb-lite://player/0123456789abcdef0123456789abcdef0123456789abcdef/player.html"
        ));
        assert!(requires_native_host_navigation("nb-start://newtab"));
        assert!(!requires_native_host_navigation("https://example.com/"));
        assert!(!requires_native_host_navigation("about:blank"));
    }

}
