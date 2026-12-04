//! Bounded, read-only site information. No network request or trust override.
pub const MAX_URL_BYTES: usize = 16 * 1024;
pub const MAX_CERT_BYTES: usize = 256 * 1024;
pub fn valid_request(request: &str, browser: i32, url: &str) -> bool {
    (1..=64).contains(&request.len()) && request.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
        && browser > 0 && !url.is_empty() && url.len() <= MAX_URL_BYTES
}
pub fn binding_matches(expected_browser: i32, actual_browser: i32, expected_url: &str, actual_url: &str,
    entry_url: &str, before_epoch: u64, after_epoch: u64, loading: bool) -> bool {
    expected_browser > 0 && expected_browser == actual_browser && expected_url == actual_url
        && actual_url == entry_url && before_epoch == after_epoch && !loading
}
pub fn unix_ms(chromium_microseconds: i64) -> Option<i64> {
    if chromium_microseconds == 0 { return None; }
    chromium_microseconds.checked_sub(11_644_473_600_000_000).map(|v| v / 1000)
}
pub fn tls_name(version: i64) -> &'static str {
    match version { 1 => "SSL 2", 2 => "SSL 3", 3 => "TLS 1.0", 4 => "TLS 1.1", 5 => "TLS 1.2", 6 => "TLS 1.3", 7 => "QUIC", _ => "Не определён" }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn exact_browser_document_and_epoch_required() {
        let check=|browser,url,entry,before,after,loading| binding_matches(4,browser,"https://example.test/",url,entry,before,after,loading);
        assert!(check(4,"https://example.test/","https://example.test/",2,2,false));
        assert!(!check(5,"https://example.test/","https://example.test/",2,2,false));
        assert!(!check(4,"https://example.test/other","https://example.test/other",2,2,false));
        assert!(!check(4,"https://example.test/","https://other.test/",2,2,false));
        assert!(!check(4,"https://example.test/","https://example.test/",2,3,false));
        assert!(!check(4,"https://example.test/","https://example.test/",2,2,true));
    }
    #[test] fn request_is_bounded_and_not_a_transport_for_arbitrary_payload() {
        assert!(valid_request("site-123",3,"https://example.test/"));
        for token in ["", "token with space", "line\nfeed", &"x".repeat(65)] { assert!(!valid_request(token,3,"https://example.test/")); }
        assert!(!valid_request("ok",0,"https://example.test/"));
        assert!(!valid_request("ok",3,&"a".repeat(MAX_URL_BYTES+1)));
    }
    #[test] fn chromium_epoch_and_absent_dates() {
        assert_eq!(unix_ms(11_644_473_600_000_000),Some(0));
        assert_eq!(unix_ms(11_644_473_600_123_000),Some(123));
        assert_eq!(unix_ms(0),None);
        assert_eq!(unix_ms(i64::MIN),None);
    }
    #[test] fn unknown_tls_is_never_promoted_to_a_secure_version() {
        assert_eq!(tls_name(6),"TLS 1.3");
        assert_eq!(tls_name(999),"Не определён");
        assert_eq!(tls_name(-1),"Не определён");
    }
}
