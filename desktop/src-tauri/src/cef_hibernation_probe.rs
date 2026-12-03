//! Disposable-runner-only native prerequisite, never enables product sleep.
//! Parent retains encrypted transient material over stdin/stdout, not disk.
use crate::{
    cef_cookie_transfer::Pending,
    super_cookie_escrow::{self, CookieSnapshot, EphemeralKey, Scope, Sealed},
};
use cef::*;
use serde::Deserialize;
use std::{
    io::{BufRead, Read, Write},
    sync::{
        atomic::{AtomicBool, AtomicI32, Ordering},
        Arc,
    },
    time::{Duration, Instant},
};
use zeroize::{Zeroize, Zeroizing};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    key: String,
    scope: Scope,
    sealed: Option<Sealed>,
    url: String,
}
impl Drop for Plan {
    fn drop(&mut self) {
        self.key.zeroize();
    }
}
struct State {
    loaded: AtomicBool,
    closed: AtomicBool,
    failed: AtomicBool,
    load_error_code: AtomicI32,
    target: String,
}
wrap_load_handler! {
 struct ProbeLoad { state:Arc<State> }
 impl LoadHandler {
  fn on_load_end(&self,_browser:Option<&mut Browser>,frame:Option<&mut Frame>,status:i32){
    if frame.is_some_and(|f|f.is_main()!=0 && CefString::from(&f.url()).to_string()==self.state.target){
      if self.state.target=="about:blank" || (200..300).contains(&status){self.state.loaded.store(true,Ordering::Release);}else{self.state.failed.store(true,Ordering::Release);}
    }
  }
  fn on_load_error(&self,_browser:Option<&mut Browser>,frame:Option<&mut Frame>,code:Errorcode,_text:Option<&CefString>,failed_url:Option<&CefString>){
    if frame.is_some_and(|f|f.is_main()!=0) && failed_url.is_some_and(|url|url.to_string()==self.state.target){
      let native:cef::sys::cef_errorcode_t=code.into();let numeric=native as i32;
      // First matching main-frame failure only. Never export URL/error text or
      // overwrite the cause with a later cancellation during teardown.
      if (-10000..=-1).contains(&numeric){let _=self.state.load_error_code.compare_exchange(0,numeric,Ordering::AcqRel,Ordering::Acquire);}
      self.state.failed.store(true,Ordering::Release);
    }
  }
 }
}
wrap_life_span_handler! {
 struct ProbeLife { state:Arc<State> }
 impl LifeSpanHandler {
  fn on_before_close(&self,_browser:Option<&mut Browser>){self.state.closed.store(true,Ordering::Release);}
 }
}
wrap_client! {
 struct ProbeClient { state:Arc<State> }
 impl Client {
  fn load_handler(&self)->Option<LoadHandler>{Some(ProbeLoad::new(self.state.clone()))}
  fn life_span_handler(&self)->Option<LifeSpanHandler>{Some(ProbeLife::new(self.state.clone()))}
 }
}
wrap_completion_callback! {
 struct Flushed { done:Arc<AtomicBool> }
 impl CompletionCallback {fn on_complete(&self){self.done.store(true,Ordering::Release);}}
}
fn wait(mut condition: impl FnMut() -> bool) -> anyhow::Result<()> {
    let deadline = Instant::now() + Duration::from_secs(20);
    while !condition() {
        anyhow::ensure!(Instant::now() < deadline, "Probe deadline");
        do_message_loop_work();
        std::thread::sleep(Duration::from_millis(5));
    }
    Ok(())
}
fn reply(mut pending: Pending) -> anyhow::Result<Zeroizing<Vec<u8>>> {
    let mut result = None;
    wait(|| {
        result = pending.poll();
        result.is_some()
    })?;
    result
        .unwrap()
        .map_err(|_| anyhow::anyhow!("Probe CDP refused"))
}
fn browser(context: &mut RequestContext, url: &str, owned: &mut Vec<(Browser,Arc<State>)>) -> anyhow::Result<(Browser, Arc<State>)> {
    anyhow::ensure!(owned.len()<2,"Probe browser bound");
    let state = Arc::new(State {
        loaded: AtomicBool::new(false),
        closed: AtomicBool::new(false),
        failed: AtomicBool::new(false),
        load_error_code: AtomicI32::new(0),
        target: url.to_owned(),
    });
    let info = WindowInfo {
        runtime_style: RuntimeStyle::ALLOY,
        bounds: Rect {
            x: 0,
            y: 0,
            width: 640,
            height: 480,
        },
        ..Default::default()
    };
    #[cfg(target_os = "windows")]
    let info = info.set_as_popup(Default::default(), "Native cookie prerequisite");
    let browser = browser_host_create_browser_sync(
        Some(&info),
        Some(&mut ProbeClient::new(state.clone())),
        Some(&CefString::from(url)),
        Some(&BrowserSettings::default()),
        None,
        Some(context),
    )
    .ok_or_else(|| anyhow::anyhow!("Probe browser refused"))?;
    // Register before load can fail, so no early-return path loses its owner.
    owned.push((browser.clone(),state.clone()));
    wait(|| state.loaded.load(Ordering::Acquire) || state.failed.load(Ordering::Acquire))?;
    if state.failed.load(Ordering::Acquire) {
        let code = state.load_error_code.load(Ordering::Acquire);
        if (-10000..=-1).contains(&code) {
            println!("NB-PROBE {}", serde_json::json!({"load_error_code":code}));
            std::io::stdout().flush()?;
        }
        anyhow::bail!("Probe page load refused");
    }
    Ok((browser, state))
}
fn close(browser: Browser, state: Arc<State>) -> anyhow::Result<()> {
    browser
        .host()
        .ok_or_else(|| anyhow::anyhow!("Probe host missing"))?
        .close_browser(0);
    wait(|| state.closed.load(Ordering::Acquire))?;
    drop(browser);
    Ok(())
}
fn stage(name: &'static str) -> anyhow::Result<()> {
    println!("NB-PROBE {}", serde_json::json!({"stage":name}));
    std::io::stdout().flush()?;
    Ok(())
}
/// Cleanup failure never authorizes CEF shutdown; preserve the original
/// refusal when both the operation and its bounded cleanup failed.
fn finish_probe<T,E>(result:Result<T,E>,cleanup:Result<(),E>,shutdown:impl FnOnce())->Result<T,E> {
    match cleanup {
        Ok(())=>{shutdown();result},
        Err(error)=>match result {Err(original)=>Err(original),Ok(_)=>Err(error)},
    }
}

fn close_owned(owned:&mut Vec<(Browser,Arc<State>)>)->anyhow::Result<()> {
    for (browser,state) in owned.iter_mut() {
        if !state.closed.load(Ordering::Acquire) {
            if let Some(host)=browser.host(){host.close_browser(1);}
        }
    }
    // The existing message-pump bound applies to all owned callbacks together.
    wait(||owned.iter().all(|(_,state)|state.closed.load(Ordering::Acquire)))?;
    owned.clear();
    Ok(())
}

/// Called after CEF initialization, before ordinary app browser creation.
/// Success returns only after all browser callbacks, cookie flush and ref drops.
pub fn run(
    root: &std::path::Path,
    bootstrap: crate::tab_routes::RouteBootstrap,
) -> anyhow::Result<()> {
    let mut owned=Vec::new();
    let result=run_inner(root,bootstrap,&mut owned);
    // run_inner has dropped its contexts/registry. Close any remaining owned
    // browsers, wait for their callbacks, and release browser refs BEFORE CEF.
    let cleanup=close_owned(&mut owned);
    let sealed=finish_probe(result,cleanup,shutdown)?;
    // No successful encrypted frame or shutdown ACK can escape a refused probe.
    println!("NB-PROBE {}",serde_json::json!({"sealed":sealed,
        "all_browsers_closed":true,"cookie_flush_completed":true}));
    std::io::stdout().flush()?;
    Ok(())
}

fn run_inner(
    root: &std::path::Path,
    bootstrap: crate::tab_routes::RouteBootstrap,
    owned:&mut Vec<(Browser,Arc<State>)>,
) -> anyhow::Result<Sealed> {
    anyhow::ensure!(
        std::env::var("GITHUB_ACTIONS").as_deref() == Ok("true")
            && std::env::var_os("NEXUSBRO_TEST_DATA").is_some(),
        "Probe requires disposable test runner"
    );
    stage("input")?;
    let mut input = Zeroizing::new(Vec::new());
    let count = std::io::stdin()
        .lock()
        .take((super_cookie_escrow::MAX_BYTES * 2 + 1) as u64)
        .read_until(b'\n', &mut input)?;
    anyhow::ensure!(
        count > 0 && count <= super_cookie_escrow::MAX_BYTES * 2 && input.last() == Some(&b'\n'),
        "Probe frame invalid"
    );
    let plan: Plan = serde_json::from_slice(&input)?;
    let url = reqwest::Url::parse(&plan.url)?;
    anyhow::ensure!(
        matches!(url.scheme(), "http" | "https")
            && matches!(url.host_str(), Some("localhost" | "127.0.0.1"))
            && url.username().is_empty()
            && url.password().is_none(),
        "Probe origin invalid"
    );
    anyhow::ensure!(
        bootstrap.bindings.is_empty() && plan.scope.context_key == bootstrap.inherit.key,
        "Probe scope mismatch"
    );
    let key =
        EphemeralKey::from_base64(&plan.key).map_err(|_| anyhow::anyhow!("Probe key refused"))?;
    let route = bootstrap.inherit.clone();
    let mut registry = crate::cef_route_context::Registry::new(root, bootstrap, false)?;
    stage("context")?;
    let mut context = None;
    let mut context_error = false;
    wait(|| match registry.prepare(&route, false) {
        Ok(value) => {
            context = value;
            context.is_some()
        }
        Err(_) => {
            context_error = true;
            true
        }
    })?;
    anyhow::ensure!(!context_error, "Probe context refused");
    let mut context = context.unwrap();
    // This blank carrier is the only browser before authenticated readback.
    stage("anchor")?;
    let (anchor, anchor_state) = browser(&mut context, "about:blank",owned)?;
    if let Some(sealed) = &plan.sealed {
        stage("open")?;
        let clear = super_cookie_escrow::open(&plan.scope, &key, sealed)
            .map_err(|_| anyhow::anyhow!("Probe envelope refused"))?;
        stage("parse")?;
        let expected = CookieSnapshot::from_cdp_result(&clear)
            .map_err(|_| anyhow::anyhow!("Probe snapshot refused"))?;
        stage("restore")?;
        let _ = reply(
            Pending::restore(&anchor, &expected)
                .map_err(|_| anyhow::anyhow!("Probe restore refused"))?,
        )?;
        stage("readback")?;
        let actual =
            reply(Pending::get(&anchor).map_err(|_| anyhow::anyhow!("Probe readback refused"))?)?;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_secs();
        stage("verify")?;
        if expected.verify_readback_at(&actual, now).is_err() {
            println!(
                "NB-PROBE {}",
                serde_json::json!({"diagnostic":expected.readback_diagnostic_at(&actual,now)})
            );
            std::io::stdout().flush()?;
            anyhow::bail!("Probe readback differs");
        }
        println!("NB-PROBE {{\"readback_before_navigation\":true}}");
        std::io::stdout().flush()?;
        stage("admission")?;
        let mut admission = Vec::new();
        std::io::stdin()
            .lock()
            .take(7)
            .read_until(b'\n', &mut admission)?;
        anyhow::ensure!(admission == b"ADMIT\n", "Probe admission refused");
    }
    stage("target")?;
    let (target, target_state) = browser(&mut context, &plan.url,owned)?;
    stage("target_close")?;
    close(target, target_state)?;
    // Origin page is gone before final capture; carrier has no origin script.
    stage("cookie_capture")?;
    let clear =
        reply(Pending::get(&anchor).map_err(|_| anyhow::anyhow!("Probe snapshot unavailable"))?)?;
    let snapshot = CookieSnapshot::from_cdp_result(&clear)
        .map_err(|_| anyhow::anyhow!("Probe cookie schema unsupported"))?;
    stage("seal")?;
    let sealed = super_cookie_escrow::seal(&plan.scope, &key, &snapshot.canonical_bytes())
        .map_err(|_| anyhow::anyhow!("Probe sealing refused"))?;
    stage("anchor_close")?;
    close(anchor, anchor_state)?;
    stage("flush")?;
    let done = Arc::new(AtomicBool::new(false));
    let manager = context
        .cookie_manager(None)
        .ok_or_else(|| anyhow::anyhow!("Probe cookie manager unavailable"))?;
    anyhow::ensure!(
        manager.flush_store(Some(&mut Flushed::new(done.clone()))) != 0,
        "Probe flush refused"
    );
    wait(|| done.load(Ordering::Acquire))?;
    drop(manager);
    drop(context);
    drop(registry);
    stage("complete")?;
    // Publish only after outer cleanup and CEF shutdown have also succeeded.
    Ok(sealed)
}

#[cfg(test)]
mod cleanup_tests {
    use super::finish_probe;
    use std::cell::Cell;
    #[test]
    fn original_refusal_is_preserved_after_clean_shutdown_without_success_payload() {
        let shutdowns=Cell::new(0);
        let result=finish_probe(Err::<&str,_>("unsupported_cookie"),Ok(()),||shutdowns.set(shutdowns.get()+1));
        assert_eq!(shutdowns.get(),1);
        assert_eq!(result,Err("unsupported_cookie"));
    }
    #[test]
    fn cleanup_failure_never_shuts_down_live_browsers_or_promotes_success() {
        let shutdowns=Cell::new(0);
        let failed=finish_probe(Err::<&str,_>("original_refusal"),Err("live_browser"),||shutdowns.set(shutdowns.get()+1));
        assert_eq!(failed,Err("original_refusal"));
        let not_accepted=finish_probe(Ok("encrypted_payload"),Err("live_browser"),||shutdowns.set(shutdowns.get()+1));
        assert_eq!(not_accepted,Err("live_browser"));
        assert_eq!(shutdowns.get(),0);
    }
    #[test]
    fn successful_payload_is_returned_only_after_shutdown() {
        let shutdown=Cell::new(false);
        let payload=finish_probe::<_,&str>(Ok("encrypted_payload"),Ok(()),||shutdown.set(true)).unwrap();
        assert!(shutdown.get());assert_eq!(payload,"encrypted_payload");
    }
}
