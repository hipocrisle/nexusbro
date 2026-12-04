//! Native negative signals and renderer document epochs. Unknown means keep.
use std::{cell::RefCell, collections::HashMap};
struct NativeError {
    epoch: u64,
    failed_url: String,
    confirmed_token: Option<String>,
}
#[derive(Default)]
struct Protection {
    edited: bool,
    non_get: bool,
    pending_get: Option<bool>,
    token: Option<String>,
    capture: bool,
    navigation_epoch: u64,
    navigation_url: String,
    navigation_get: bool,
    // Diagnostic-only completion; never grants safe-to-close/unload permission.
    diagnostic_complete: bool,
    error_eligible: bool,
    error: Option<NativeError>,
    pending_error_document: Option<(u64, String, String)>,
}
thread_local! { static DOCUMENTS:RefCell<HashMap<i32,Protection>>=Default::default(); }
/// Read-only binding for current main-frame connection metadata. No unload permission.
pub fn site_info_epoch(browser:i32)->u64 {
    DOCUMENTS.with(|m|m.borrow().get(&browser).map(|p|p.navigation_epoch).unwrap_or(0))
}
pub fn navigation(browser: i32, get: bool) {
    navigation_to(browser, get, "");
}
pub fn navigation_to(browser: i32, get: bool, url: &str) {
    DOCUMENTS.with(|m| {
        let mut m = m.borrow_mut();
        let p = m.entry(browser).or_default();
        p.pending_get = Some(get);
        p.navigation_epoch = p.navigation_epoch.saturating_add(1);
        p.navigation_url = url.into();
        p.navigation_get = get;
        p.diagnostic_complete = false;
        p.error_eligible = true;
        p.error = None;
        p.pending_error_document = None;
    });
}
fn set_document(p: &mut Protection, token: String) {
    if p.token.as_ref() != Some(&token) {
        p.edited = false;
        p.non_get = !p.pending_get.take().unwrap_or(false);
        p.token = Some(token);
    }
}
pub fn document(browser: i32, token: String) {
    DOCUMENTS.with(|m| {
        let mut m = m.borrow_mut();
        let p = m.entry(browser).or_default();
        set_document(p, token);
        p.error = None;
        p.error_eligible = false;
        p.pending_error_document = None;
    });
}
/// Only the native main-frame load-error callback may create this candidate.
/// Renderer messages alone cannot convert an unknown document into an error page.
pub fn native_load_error(browser: i32, failed_url: &str) -> bool {
    DOCUMENTS.with(|m| {
        let mut m = m.borrow_mut();
        let Some(p) = m.get_mut(&browser) else {
            return false;
        };
        if !p.error_eligible
            || p.navigation_url != failed_url
            || !(failed_url.starts_with("http://") || failed_url.starts_with("https://"))
        {
            return false;
        }
        let pending = p
            .pending_error_document
            .take()
            .filter(|(epoch, url, _)| *epoch == p.navigation_epoch && url == failed_url);
        let confirmed_token = pending.map(|(_, _, token)| {
            set_document(p, token.clone());
            token
        });
        p.error = Some(NativeError {
            epoch: p.navigation_epoch,
            failed_url: failed_url.into(),
            confirmed_token,
        });
        true
    })
}
/// A queued loading-failure event cannot settle a newer navigation, including
/// a same-URL retry. This is a candidate epoch, not a safe-to-close approval.
pub fn native_error_epoch(browser: i32, failed_url: &str) -> Option<u64> {
    DOCUMENTS.with(|m| {
        let m = m.borrow();
        let p = m.get(&browser)?;
        let error = p.error.as_ref().filter(|e| {
            e.epoch == p.navigation_epoch
                && e.failed_url == failed_url
                && e.failed_url == p.navigation_url
        })?;
        Some(error.epoch)
    })
}
/// Bind a queued UI diagnostic to the native main-frame navigation, including
/// same-URL retries. This observer does not classify an error as safe to unload.
pub fn diagnostic_epoch(browser: i32, url: &str) -> Option<u64> {
    DOCUMENTS.with(|m| {
        let m = m.borrow();
        let p = m.get(&browser)?;
        (!p.diagnostic_complete && p.navigation_url == url).then_some(p.navigation_epoch)
    })
}
pub fn load_succeeded(browser: i32) {
    DOCUMENTS.with(|m| {
        if let Some(p) = m.borrow_mut().get_mut(&browser) {
            p.diagnostic_complete = true;
            p.error = None;
            p.error_eligible = false;
            p.pending_error_document = None;
        }
    });
}
/// Both URLs come from authenticated native CEF frame metadata, not page JS.
pub fn error_document(browser: i32, current_url: &str, renderer_url: &str, token: String) -> bool {
    DOCUMENTS.with(|m| {
        let mut m = m.borrow_mut();
        let Some(p) = m.get_mut(&browser) else {
            return false;
        };
        if !matches!(
            renderer_url,
            "chrome-error://chromewebdata/" | "chrome-error://chromewebdata"
        ) {
            return false;
        }
        let Some(error) = p.error.as_ref().filter(|e| {
            e.epoch == p.navigation_epoch
                && e.failed_url == current_url
                && e.failed_url == p.navigation_url
        }) else {
            // Native load and renderer IPC callbacks can arrive in either order.
            // Store a candidate only; it grants no permission without LoadError.
            if p.error_eligible && p.navigation_url == current_url {
                p.pending_error_document = Some((p.navigation_epoch, current_url.into(), token));
            }
            return false;
        };
        let epoch = error.epoch;
        set_document(p, token.clone());
        p.error = Some(NativeError {
            epoch,
            failed_url: current_url.into(),
            confirmed_token: Some(token),
        });
        true
    })
}
pub fn confirmed_error(browser: i32, current_url: &str) -> bool {
    DOCUMENTS.with(|m| {
        m.borrow().get(&browser).is_some_and(|p| {
            p.error.as_ref().is_some_and(|e| {
                e.epoch == p.navigation_epoch
                    && e.failed_url == current_url
                    && e.failed_url == p.navigation_url
                    && e.confirmed_token.is_some()
                    && e.confirmed_token == p.token
            })
        })
    })
}
/// A confirmed Chromium-owned error document has no owner web application state.
/// Keep native editing, capture and POST protection even for this narrow case.
pub fn error_reason(browser: i32, current_url: &str) -> Option<&'static str> {
    if !confirmed_error(browser, current_url) {
        return Some("Состояние документа ещё неизвестно");
    }
    DOCUMENTS.with(|m| {
        let m = m.borrow();
        let p = m.get(&browser).unwrap();
        if p.capture {
            Some("Вкладка использует камеру, микрофон или захват экрана")
        } else if p.edited {
            Some("Во вкладке был ввод; перезагрузите страницу после сохранения данных")
        } else if p.non_get || !p.navigation_get {
            Some("Страница получена отправкой формы и не выгружается")
        } else {
            None
        }
    })
}
pub fn token(browser: i32) -> Option<String> {
    DOCUMENTS.with(|m| m.borrow().get(&browser).and_then(|p| p.token.clone()))
}
pub fn capture(browser: i32, active: bool) {
    DOCUMENTS.with(|m| {
        m.borrow_mut().entry(browser).or_default().capture = active;
    });
}
pub fn edited(browser: i32) {
    DOCUMENTS.with(|m| {
        m.borrow_mut().entry(browser).or_default().edited = true;
    });
}
/// An explicit user route change is a normal reload into another profile,
/// not an automatic memory eviction. Sticky editing/POST/document-observation
/// signals must not turn that user action into a permanently unavailable one.
/// Actual native beforeunload still gets a graceful, cancelable close in CEF.
/// Keep current native capture protected independently of renderer availability.
pub fn route_reason(browser: i32) -> Option<&'static str> {
    DOCUMENTS.with(|m| {
        m.borrow().get(&browser).filter(|p| p.capture)
            .map(|_| "Вкладка использует камеру, микрофон или захват экрана")
    })
}
pub fn reason(browser: i32) -> Option<&'static str> {
    DOCUMENTS.with(|m| {
        let m = m.borrow();
        let Some(p) = m.get(&browser).filter(|p| p.token.is_some()) else {
            return Some("Состояние документа ещё неизвестно");
        };
        if p.capture {
            Some("Вкладка использует камеру, микрофон или захват экрана")
        } else if p.edited {
            Some("Во вкладке был ввод; перезагрузите страницу после сохранения данных")
        } else if p.non_get {
            Some("Страница получена отправкой формы и не выгружается")
        } else {
            None
        }
    })
}
pub fn closed(browser: i32) {
    DOCUMENTS.with(|m| {
        m.borrow_mut().remove(&browser);
    });
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn explicit_route_reload_is_not_automatic_document_eviction() {
        let b = 6001;
        closed(b);
        assert!(reason(b).is_some(), "Unknown documents remain protected from automatic eviction");
        assert!(route_reason(b).is_none(), "User navigation does not require an early observer");
        navigation(b, true);
        document(b, "explicit-get".into());
        edited(b);
        assert!(reason(b).is_some(), "Native editing must still protect automatic memory policy");
        assert!(route_reason(b).is_none(), "A page-directed key is not permission to veto explicit reload forever");
        navigation(b, false);
        document(b, "explicit-post".into());
        assert!(reason(b).is_some(), "Automatic eviction still preserves POST state");
        assert!(route_reason(b).is_none());
        capture(b, true);
        assert!(reason(b).is_some());
        assert!(route_reason(b).is_some(), "Native live capture is protected for both policies");
        capture(b, false);
        assert!(route_reason(b).is_none());
        assert!(reason(b).is_some(), "Route policy must not clear automatic protection");
        closed(b);
    }

    #[test]
    fn canceled_navigation_never_clears_dirty_document() {
        navigation(100, true);
        document(100, "first".into());
        assert!(reason(100).is_none());
        edited(100);
        navigation(100, true);
        assert!(reason(100).is_some());
        document(100, "first".into());
        assert!(reason(100).is_some());
        document(100, "second".into());
        assert!(reason(100).is_none());
        navigation(100, false);
        document(100, "post".into());
        assert!(reason(100).is_some());
        capture(100, true);
        navigation(100, true);
        document(100, "third".into());
        assert!(reason(100).is_some());
        capture(100, false);
        assert!(reason(100).is_none());
        closed(100);
        assert!(reason(100).is_some());
    }
    #[test]
    fn renderer_cannot_forge_error_or_reuse_a_stale_navigation() {
        let b = 901;
        navigation_to(b, true, "https://one.test/");
        assert!(!error_document(
            b,
            "https://one.test/",
            "chrome-error://chromewebdata/",
            "forged".into()
        ));
        assert!(!native_load_error(b, "https://other.test/"));
        assert!(native_load_error(b, "https://one.test/"));
        navigation_to(b, true, "https://two.test/");
        assert!(!native_load_error(b, "https://one.test/"));
        assert!(!error_document(
            b,
            "https://one.test/",
            "chrome-error://chromewebdata/",
            "old".into()
        ));
        assert!(!confirmed_error(b, "https://one.test/"));
        closed(b);
    }
    #[test]
    fn native_error_requires_matching_internal_document_and_get() {
        let b = 902;
        let url = "https://unreachable.test/";
        navigation_to(b, true, url);
        assert!(native_load_error(b, url));
        assert!(!error_document(b, url, url, "normal".into()));
        assert!(!error_document(
            b,
            "https://other.test/",
            "chrome-error://chromewebdata/",
            "wrong".into()
        ));
        assert!(error_document(
            b,
            url,
            "chrome-error://chromewebdata/",
            "error".into()
        ));
        assert!(confirmed_error(b, url));
        assert!(error_reason(b, url).is_none());
        edited(b);
        assert!(error_reason(b, url).is_some());
        navigation_to(b, false, url);
        assert!(native_load_error(b, url));
        assert!(error_document(
            b,
            url,
            "chrome-error://chromewebdata/",
            "post".into()
        ));
        assert!(error_reason(b, url).is_some());
        closed(b);
    }
    #[test]
    fn error_capture_success_and_normal_document_never_allow_stale_bypass() {
        let b = 903;
        let url = "https://unreachable.test/";
        navigation_to(b, true, url);
        assert!(native_load_error(b, url));
        assert!(error_document(
            b,
            url,
            "chrome-error://chromewebdata/",
            "error".into()
        ));
        capture(b, true);
        assert!(error_reason(b, url).is_some());
        capture(b, false);
        assert!(error_reason(b, url).is_none());
        load_succeeded(b);
        assert!(!confirmed_error(b, url));
        assert!(!native_load_error(b, url));
        navigation_to(b, true, url);
        assert!(native_load_error(b, url));
        document(b, "normal".into());
        assert!(!confirmed_error(b, url));
        assert!(!native_load_error(b, url));
        closed(b);
        assert!(!confirmed_error(b, url));
    }
    #[test]
    fn logical_blank_and_unknown_normal_documents_get_no_error_exception() {
        let b = 904;
        navigation_to(b, true, "about:blank");
        assert!(!native_load_error(b, "about:blank"));
        assert!(!error_document(
            b,
            "about:blank",
            "chrome-error://chromewebdata/",
            "blank".into()
        ));
        assert!(reason(b).is_some());
        document(b, "observed-blank".into());
        assert!(reason(b).is_none());
        edited(b);
        assert!(reason(b).is_some());
        closed(b);
    }

    #[test]
    fn reverse_callback_order_requires_native_error_before_permission() {
        let b = 905;
        let url = "https://unreachable.test/";
        navigation_to(b, true, url);
        assert!(!error_document(
            b,
            url,
            "chrome-error://chromewebdata/",
            "early".into()
        ));
        assert!(!confirmed_error(b, url));
        assert!(native_load_error(b, url));
        assert!(confirmed_error(b, url));
        assert!(error_reason(b, url).is_none());
        navigation_to(b, true, "https://different.test/");
        assert!(!native_load_error(b, url));
        assert!(!confirmed_error(b, url));
        closed(b);
    }
    #[test]
    fn two_blank_document_tokens_require_two_native_get_epochs() {
        let b = 906;
        navigation_to(b, true, "about:blank");
        document(b, "first-initial-document".into());
        assert!(reason(b).is_none());
        // A duplicate notification of the SAME document is idempotent.
        document(b, "first-initial-document".into());
        assert!(reason(b).is_none());
        // A different document cannot infer GET from the previous blank token.
        document(b, "unsolicited-second-document".into());
        assert!(reason(b).is_some());
        // The actual fresh navigation supplies its own native GET epoch.
        navigation_to(b, true, "about:blank");
        document(b, "fresh-owned-document".into());
        assert!(reason(b).is_none());
        edited(b);
        assert!(reason(b).is_some());
        navigation_to(b, false, "about:blank");
        document(b, "explicit-post-document".into());
        assert!(reason(b).is_some());
        closed(b);
    }
    #[test]
    fn terminal_error_epoch_rejects_stale_same_url_retry_success_and_close() {
        let b = 907;
        let url = "https://failed.test/";
        navigation_to(b, true, url);
        assert!(native_load_error(b, url));
        let first = native_error_epoch(b, url).unwrap();
        assert!(native_error_epoch(b, "https://other.test/").is_none());
        navigation_to(b, true, url);
        assert!(native_error_epoch(b, url).is_none());
        assert!(native_load_error(b, url));
        let second = native_error_epoch(b, url).unwrap();
        assert_ne!(first, second);
        load_succeeded(b);
        assert!(native_error_epoch(b, url).is_none());
        assert!(!native_load_error(b, url));
        navigation_to(b, true, url);
        assert!(native_load_error(b, url));
        closed(b);
        assert!(native_error_epoch(b, url).is_none());
    }
    #[test]
    fn diagnostic_queue_epoch_does_not_approve_unload_and_rejects_retry_success_close() {
        let b = 908;
        let url = "https://diagnostic.test/";
        navigation_to(b, false, url);
        edited(b);
        let old = diagnostic_epoch(b, url).unwrap();
        assert!(reason(b).is_some());
        assert!(!confirmed_error(b, url));
        navigation_to(b, false, url);
        assert_ne!(diagnostic_epoch(b, url), Some(old));
        assert!(diagnostic_epoch(b, "https://other.test/").is_none());
        load_succeeded(b);
        assert!(diagnostic_epoch(b, url).is_none());
        assert!(reason(b).is_some());
        navigation_to(b, true, url);
        closed(b);
        assert!(diagnostic_epoch(b, url).is_none());
    }
}
