//! Preserve correlation IDs across interleaved native CDP clients.
//! ExecuteDevToolsMethod rewrites IDs below its high-water mark; raw protocol
//! messages preserve the IDs reserved before observers are installed.
use cef::*;
use serde_json::{json, Value};
use std::sync::atomic::{AtomicI32, Ordering};
use zeroize::Zeroizing;
static NEXT: AtomicI32 = AtomicI32::new(1);
/// Exhaustion fails closed rather than wrapping into an outstanding request.
pub fn reserve(count: i32) -> Option<i32> {
    if count <= 0 {
        return None;
    }
    NEXT.fetch_update(Ordering::Relaxed, Ordering::Relaxed, |value| {
        value.checked_add(count)
    })
    .ok()
}
pub fn send(browser: &Browser, id: i32, method: &str, params: Value) -> bool {
    if id <= 0 || method.is_empty() || !params.is_object() {
        return false;
    }
    let Some(host) = browser.host() else {
        return false;
    };
    let message = Zeroizing::new(json!({"id":id,"method":method,"params":params}).to_string());
    host.send_dev_tools_message(Some(message.as_bytes())) != 0
}

const MAX_DEFERRED_BYTES: usize = 256 * 1024;
fn deferred_admitted(valid: bool, identity_matches: bool, bytes: usize) -> bool {
    valid && identity_matches && bytes > 0 && bytes <= MAX_DEFERRED_BYTES
}
wrap_task! {
    struct DeferredCommand { browser: Browser, identity: i32, message: std::sync::Arc<Zeroizing<String>> }
    impl Task {
        fn execute(&self) {
            if !deferred_admitted(self.browser.is_valid() != 0, self.browser.identifier() == self.identity, self.message.len()) { return; }
            // Correlation IDs and params were serialized before enqueueing.
            // A rejected actual send leaves its observer pending: the existing
            // bounded bootstrap deadline refuses admission instead of guessing.
            if !self.browser.host().is_some_and(|host| host.send_dev_tools_message(Some(self.message.as_bytes())) != 0) {
                eprintln!("NEXUSBRO_CDP deferred_command_rejected browser={}", self.identity);
            }
        }
    }
}
/// For calls made INSIDE a CDP observer: never re-enter Chromium's observer
/// iteration. Success means queued, not acknowledged; caller retains its usual
/// ACK admission and timeout. Ordinary send() intentionally remains synchronous.
pub fn send_deferred(browser: &Browser, id: i32, method: &str, params: Value) -> bool {
    if id <= 0 || method.is_empty() || !params.is_object() || browser.is_valid() == 0 {
        return false;
    }
    let message = Zeroizing::new(json!({"id":id,"method":method,"params":params}).to_string());
    if !deferred_admitted(true, true, message.len()) {
        return false;
    }
    post_task(
        ThreadId::UI,
        Some(&mut DeferredCommand::new(
            browser.clone(),
            browser.identifier(),
            std::sync::Arc::new(message),
        )),
    ) == 1
}
#[cfg(test)]
mod deferred_tests {
    use super::*;
    #[test]
    fn queued_command_requires_same_live_browser_and_bounded_payload() {
        assert!(deferred_admitted(true, true, MAX_DEFERRED_BYTES));
        assert!(!deferred_admitted(false, true, 1));
        assert!(!deferred_admitted(true, false, 1));
        assert!(!deferred_admitted(true, true, 0));
        assert!(!deferred_admitted(true, true, MAX_DEFERRED_BYTES + 1));
    }
}
