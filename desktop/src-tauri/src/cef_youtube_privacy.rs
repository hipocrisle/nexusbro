//! IO-thread request privacy for native committed internal-player media only.
//! No signed URLs retained in scopes, serialized, logged or granted by pages.
use cef::*;
use zeroize::Zeroizing;
#[derive(Clone)]
pub struct Scope(Kind);
#[derive(Clone)]
enum Kind {
    Normal,
    Blocked,
    Player {
        browser: i32,
        frame: String,
        operation: u64,
    },
}
fn native_identity(
    browser: Option<&Browser>,
    frame: Option<&Frame>,
) -> Option<(i32, String, String)> {
    let (browser, frame) = (browser?, frame?);
    if browser.is_valid() == 0 || frame.is_main() == 0 {
        return None;
    }
    let id = CefString::from(&frame.identifier()).to_string();
    if id.is_empty() || id.len() > 256 {
        return None;
    }
    Some((
        browser.identifier(),
        id,
        CefString::from(&frame.url()).to_string(),
    ))
}
impl Scope {
    pub fn capture(browser: Option<&Browser>, frame: Option<&Frame>, initiator: &str) -> Self {
        let mut internal_document = false;
        if let Some((browser, frame, document)) = native_identity(browser, frame) {
            internal_document = document.starts_with("nb-lite://player/");
            if let Some(operation) = crate::cef_youtube::privacy_binding(browser, &frame, &document)
            {
                return Self(Kind::Player {
                    browser,
                    frame,
                    operation,
                });
            }
        }
        Self(if initiator == "nb-lite://player" || internal_document {
            Kind::Blocked
        } else {
            Kind::Normal
        })
    }
}
fn anonymous_flags(old: i32) -> i32 {
    use cef::sys::cef_urlrequest_flags_t as F;
    (old & !(F::UR_FLAG_ALLOW_STORED_CREDENTIALS.0 as i32 | F::UR_FLAG_ONLY_FROM_CACHE.0 as i32))
        | F::UR_FLAG_DISABLE_CACHE.0 as i32
}
fn secret_header(name: &str) -> bool {
    matches!(
        name.to_ascii_lowercase().as_str(),
        "cookie" | "authorization" | "proxy-authorization"
    )
}
// Preserve the extractor's public transport identity, while Origin and fetch
// metadata continue to describe the actual internal player document.
fn transport_header(name: &str) -> bool {
    ["user-agent", "accept", "accept-language"].iter().any(|n| name.eq_ignore_ascii_case(n))
}
/// Invoke BEFORE route/ad-block admission. CONTINUE only means this privacy
/// guard permits proceeding; it never overrides the existing route gate.
fn before_resource_impl(
    scope: &Scope,
    browser: Option<&Browser>,
    frame: Option<&Frame>,
    request: Option<&Request>,
    reason: &mut u8,
) -> ReturnValue {
    let mut refused = |code| { *reason = code; ReturnValue::CANCEL };
    if matches!(&scope.0, Kind::Normal) {
        return ReturnValue::CONTINUE;
    }
    let Some(request) = request else {
        return refused(2);
    };
    let url = Zeroizing::new(CefString::from(&request.url()).to_string());
    // These public resources have their own nonce/browser/main-frame factory.
    if url.starts_with("nb-lite://player/") {
        return ReturnValue::CONTINUE;
    }
    let Kind::Player {
        browser: expected,
        frame: expected_frame,
        operation,
    } = &scope.0
    else {
        return refused(1);
    };
    let Some((browser, frame, document)) = native_identity(browser, frame) else {
        return refused(3);
    };
    if browser != *expected
        || frame != *expected_frame
        || crate::cef_youtube::privacy_binding(browser, &frame, &document) != Some(*operation)
    {
        return refused(4);
    }
    if request.is_read_only() != 0 { return refused(15); }
    let Some(media_headers) = crate::cef_youtube::privacy_media_headers(browser, &frame, *operation, &url) else {
        return refused(5);
    };
    let range = Zeroizing::new(CefString::from(&request.header_by_name(Some(&CefString::from("Range")))).to_string());
    let audio_plan = match crate::cef_youtube::privacy_audio_range_plan(browser, &frame, *operation, &url,
        if range.is_empty(){None}else{Some(range.as_str())}) {
        Some(Ok(plan)) => Some(plan),
        Some(Err(_)) => return refused(16),
        None => None,
    };
    let flags = anonymous_flags(request.flags());
    request.set_flags(flags);
    if request.flags() != flags {
        return refused(6);
    }
    let mut original = CefStringMultimap::new();
    request.header_map(Some(&mut original));
    let mut clean = CefStringMultimap::new();
    let mut count = 0;
    let mut bytes = 0;
    for (name, values) in original {
        for value in values {
            let value = Zeroizing::new(value);
            count += 1;
            bytes += name.len() + value.len();
            if count > 128 || bytes > 65536 {
                return refused(7);
            }
            if (audio_plan.is_some() && name.eq_ignore_ascii_case("Range"))
                || (transport_header(&name) && media_headers.iter().any(|(key, _)| key.eq_ignore_ascii_case(&name)))
                || secret_header(&name)
                || name.eq_ignore_ascii_case("cache-control")
                || name.eq_ignore_ascii_case("pragma")
            {
                continue;
            }
            if !clean.append(&name, &value) {
                return refused(8);
            }
        }
    }
    for (name, value) in media_headers.iter().filter(|(name, _)| transport_header(name)) {
        if !clean.append(name, value) { return refused(8); }
    }
    if !clean.append("Cache-Control", "no-store") || !clean.append("Pragma", "no-cache") {
        return refused(8);
    }
    if let Some(plan) = audio_plan.as_ref() {
        if !clean.append("Range", &plan.range_header) { return refused(8); }
    }
    request.set_header_map(Some(&mut clean));
    if let Some(plan) = audio_plan.as_ref() {
        if url.as_str()!=plan.url.as_str() { request.set_url(Some(&CefString::from(plan.url.as_str()))); }
        let actual = Zeroizing::new(CefString::from(&request.url()).to_string());
        if actual.as_str()!=plan.url.as_str() || CefString::from(&request.header_by_name(Some(&CefString::from("Range")))).to_string()!=plan.range_header {
            return refused(16);
        }
    }
    // CEF removes Referer from HeaderMap; it has a separate, validated API.
    // https://cef-builds.spotifycdn.com/docs/156.0/classCefRequest.html
    if let Some((_, referrer)) = media_headers.iter().find(|(name, _)| *name == "referer") {
        request.set_referrer(Some(&CefString::from(referrer)), ReferrerPolicy::CLEAR_REFERRER_ON_TRANSITION_FROM_SECURE_TO_INSECURE);
        let actual = Zeroizing::new(CefString::from(&request.referrer_url()).to_string());
        if actual.as_str() != referrer { return refused(9); }
    }
    for (name, value) in media_headers.iter().filter(|(name, _)| transport_header(name)) {
        let actual = Zeroizing::new(CefString::from(&request.header_by_name(Some(&CefString::from(name)))).to_string());
        if actual.as_str() != value { return refused(10); }
    }
    for name in ["Cookie", "Authorization", "Proxy-Authorization"] {
        let value = Zeroizing::new(
            CefString::from(&request.header_by_name(Some(&CefString::from(name)))).to_string(),
        );
        if !value.is_empty() {
            return refused(11);
        }
    }
    if CefString::from(&request.header_by_name(Some(&CefString::from("Cache-Control")))).to_string()
        != "no-store"
        || CefString::from(&request.header_by_name(Some(&CefString::from("Pragma")))).to_string()
            != "no-cache"
    {
        return refused(12);
    }
    if crate::cef_youtube::privacy_binding(browser, &frame, &document) != Some(*operation) {
        return refused(13);
    }
    ReturnValue::CONTINUE
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_public_transport_headers_can_override_engine_defaults() {
        for name in ["User-Agent", "accept", "ACCEPT-LANGUAGE"] { assert!(transport_header(name)); }
        for name in ["Cookie", "Authorization", "Proxy-Authorization", "Referer", "Origin", "Sec-Fetch-Mode", "Host", "Range"] { assert!(!transport_header(name)); }
    }
    #[test]
    fn flags_disable_storage_not_just_validation_and_remove_credentials() {
        use cef::sys::cef_urlrequest_flags_t as F;
        let input = F::UR_FLAG_ONLY_FROM_CACHE.0 as i32
            | F::UR_FLAG_ALLOW_STORED_CREDENTIALS.0 as i32
            | F::UR_FLAG_REPORT_UPLOAD_PROGRESS.0 as i32;
        let output = anonymous_flags(input);
        assert_ne!(output & F::UR_FLAG_DISABLE_CACHE.0 as i32, 0);
        assert_eq!(output & F::UR_FLAG_ONLY_FROM_CACHE.0 as i32, 0);
        assert_eq!(output & F::UR_FLAG_ALLOW_STORED_CREDENTIALS.0 as i32, 0);
        assert_ne!(output & F::UR_FLAG_REPORT_UPLOAD_PROGRESS.0 as i32, 0);
    }
    #[test]
    fn stale_player_fails_closed_normal_request_unchanged() {
        let stale = Scope::capture(None, None, "nb-lite://player");
        assert_eq!(
            before_resource(&stale, None, None, None),
            ReturnValue::CANCEL
        );
        let normal = Scope::capture(None, None, "https://www.youtube.com");
        assert_eq!(
            before_resource(&normal, None, None, None),
            ReturnValue::CONTINUE
        );
        assert!(secret_header("cOoKiE"));
        assert!(secret_header("AUTHORIZATION"));
        assert!(secret_header("Proxy-Authorization"));
        assert!(!secret_header("Range"));
    }
}

static UNBOUND_REFUSALS: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
pub fn unbound_refusals()->u32 { UNBOUND_REFUSALS.load(std::sync::atomic::Ordering::Relaxed) }
/// A diagnostic only: never authorizes, redirects or changes a request.
pub fn note_refusal(scope:&Scope,browser:Option<&Browser>,frame:Option<&Frame>,reason:u8) {
    match &scope.0 {
        Kind::Normal=>{},
        Kind::Player{browser,frame,operation}=>crate::cef_youtube::record_media_refusal(*browser,frame,*operation,reason),
        Kind::Blocked=>{
            if let Some((browser,frame,document))=native_identity(browser,frame) {
                if let Some(operation)=crate::cef_youtube::privacy_binding(browser,&frame,&document) {
                    crate::cef_youtube::record_media_refusal(browser,&frame,operation,reason);
                    return;
                }
            }
            let _=UNBOUND_REFUSALS.fetch_update(std::sync::atomic::Ordering::Relaxed,std::sync::atomic::Ordering::Relaxed,|value|Some(value.saturating_add(1).min(10000)));
        }
    }
}
pub fn before_resource(scope:&Scope,browser:Option<&Browser>,frame:Option<&Frame>,request:Option<&Request>)->ReturnValue {
    let mut reason=0;
    let result=before_resource_impl(scope,browser,frame,request,&mut reason);
    if result==ReturnValue::CANCEL {note_refusal(scope,browser,frame,reason);}
    result
}
/// Called for ordinary responses AND redirects; no response/request mutation.
pub fn observe_response(scope:&Scope,browser:Option<&Browser>,frame:Option<&Frame>,request:Option<&Request>,response:Option<&Response>) {
    let Kind::Player{browser:expected,frame:expected_frame,operation}=&scope.0 else{return;};
    let (Some(request),Some(response),Some((browser,frame,document)))=(request,response,native_identity(browser,frame)) else{return;};
    if browser!=*expected||frame!=*expected_frame||crate::cef_youtube::privacy_binding(browser,&frame,&document)!=Some(*operation) {return;}
    let url=Zeroizing::new(CefString::from(&request.url()).to_string());
    let mime=CefString::from(&response.mime_type()).to_string();
    let origin=Zeroizing::new(CefString::from(&request.header_by_name(Some(&CefString::from("Origin")))).to_string());
    let referrer=Zeroizing::new(CefString::from(&request.referrer_url()).to_string());
    let user_agent=Zeroizing::new(CefString::from(&request.header_by_name(Some(&CefString::from("User-Agent")))).to_string());
    crate::cef_youtube::record_media_response(browser,&frame,*operation,&url,response.status(),&mime,&origin,&referrer,&user_agent);
}
