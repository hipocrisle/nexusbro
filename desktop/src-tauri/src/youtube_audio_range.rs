//! Header-only finite range planning for admitted signed URLs.
//!
//! Isolated native facts (Root): an ordinary-CEF 144p prototype on the
//! ORIGINAL signed URI (no query mutation) with finite HTTP Range headers
//! (0-2MiB, 2-4MiB) seeks and plays cleanly (seek 150 -> 175.49, 1139
//! frames, readyState 4, no errors), and audio on the original URI with a
//! finite header answers 206 with the natural clen Content-Range total.
//! The earlier query rewrite is therefore unnecessary - and every measured
//! query mutation of high video URLs answered 403. This module plans ONLY a
//! finite HTTP Range header; the request URI is never rewritten.
//!
//! Contracts: no new authority (plan() requires the candidate to be the
//! admitted string byte-for-byte; the planned URL IS the admitted string,
//! byte-for-byte), no query/URI mutation of any kind, strict Range-header
//! parsing, fail-closed typed errors, and no secret leakage (planned URL
//! zeroized on drop; Plan intentionally has no Debug/Serialize). `clen`
//! comes from the validated signed URL only and is NOT server-authority
//! proof: originals without a usable clen are the caller's no-op fallback.
//! This helper never caches, copies or downloads bodies.

use zeroize::Zeroizing;

/// Maximum bytes one planned HTTP Range body may span.
pub const MAX_CHUNK: u64 = 2 * 1024 * 1024;
/// Natural upper bound for one audio/video file (1 GiB).
pub const MAX_TOTAL: u64 = 1 << 30;
/// Absolute bound for a seek offset; subsumed by total <= MAX_TOTAL.
pub const MAX_START: u64 = 1 << 40;

/// Typed, secret-free failures. The caller fails closed on every Err.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    /// Candidate is not the admitted URL byte-for-byte.
    NotAdmitted,
    /// Header is not exactly one `bytes=` range spec.
    MalformedHeader,
    /// `bytes=a-b,c-d` multipart form.
    MultipartRange,
    /// `bytes=-N` suffix form.
    SuffixRange,
    /// Empty, signed, padded or otherwise non-canonical decimal.
    NonCanonicalNumber,
    /// u64 parse/arithmetic overflow, or start at/beyond the content end.
    Overflow,
    /// start > end.
    InvertedBounds,
    /// The admitted URL already carries a (possibly encoded) range parameter.
    UrlAlreadyRanged,
    /// The admitted URL string fails the strict signed-URL shape checks.
    UrlUnsafe,
    /// No single canonical `clen` query parameter within (0, MAX_TOTAL].
    MissingContentLength,
}

fn canonical_u64(text: &str) -> Result<u64, Error> {
    if text.is_empty() || !text.bytes().all(|b| b.is_ascii_digit()) {
        return Err(Error::NonCanonicalNumber);
    }
    if text.len() > 1 && text.starts_with('0') {
        return Err(Error::NonCanonicalNumber);
    }
    text.parse::<u64>().map_err(|_| Error::Overflow)
}

/// Strict `Range` request-header parse: `bytes=start-end` or `bytes=start-`.
/// `None` (header absent) means the initial request: `bytes=0-` semantics.
fn parse_range_header(header: Option<&str>) -> Result<(u64, Option<u64>), Error> {
    let Some(header) = header else { return Ok((0, None)) };
    if header.is_empty()
        || header.len() > 64
        || !header.is_ascii()
        || header.bytes().any(|b| b <= b' ' || b == 127)
    {
        return Err(Error::MalformedHeader);
    }
    let Some(spec) = header.strip_prefix("bytes=") else {
        return Err(Error::MalformedHeader);
    };
    if spec.contains(',') {
        return Err(Error::MultipartRange);
    }
    let Some((start_text, end_text)) = spec.split_once('-') else {
        return Err(Error::MalformedHeader);
    };
    if start_text.is_empty() {
        return Err(Error::SuffixRange);
    }
    let start = canonical_u64(start_text)?;
    if start >= MAX_START {
        return Err(Error::Overflow);
    }
    let end = if end_text.is_empty() {
        None
    } else {
        let end = canonical_u64(end_text)?;
        if end < start {
            return Err(Error::InvertedBounds);
        }
        Some(end)
    };
    Ok((start, end))
}

/// Percent-decode one query parameter name for VALIDATION ONLY (the URL
/// string itself is never rebuilt). Invalid escapes stay literal, which
/// simply fails the comparison and keeps unknown names allowed.
fn name_is(name: &str, want: &[u8]) -> bool {
    fn hex(b: u8) -> Option<u8> {
        match b {
            b'0'..=b'9' => Some(b - b'0'),
            b'a'..=b'f' => Some(b - b'a' + 10),
            b'A'..=b'F' => Some(b - b'A' + 10),
            _ => None,
        }
    }
    let bytes = name.as_bytes();
    let mut decoded = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' {
            if let (Some(&h), Some(&l)) = (bytes.get(i + 1), bytes.get(i + 2)) {
                if let (Some(h), Some(l)) = (hex(h), hex(l)) {
                    decoded.push(h * 16 + l);
                    i += 3;
                    continue;
                }
            }
        }
        decoded.push(bytes[i]);
        i += 1;
    }
    decoded.eq_ignore_ascii_case(want)
}

fn query_pairs(url: &str) -> impl Iterator<Item = &str> {
    url.split_once('?')
        .map(|(_, q)| q)
        .unwrap_or("")
        .split('&')
}

/// Does the query carry a parameter with this (decoded) name?
fn query_has_param(url: &str, want: &[u8]) -> bool {
    query_pairs(url).any(|pair| name_is(pair.split('=').next().unwrap_or(""), want))
}

/// Total content length from the admitted URL's own `clen` query parameter.
/// Typed None for: a strictly invalid admitted URL, absent clen, duplicate
/// (including percent-encoded name spellings), non-canonical/encoded
/// values, 0, or above MAX_TOTAL. Eligibility probe for the caller's no-op
/// fallback, not server proof.
pub fn content_length(admitted: &str) -> Option<u64> {
    validate_admitted(admitted).ok()?;
    let mut found: Option<u64> = None;
    for pair in query_pairs(admitted) {
        let (name, value) = pair.split_once('=').unwrap_or((pair, ""));
        if !name_is(name, b"clen") {
            continue;
        }
        if found.is_some() {
            return None; // duplicate in any spelling
        }
        let value = canonical_u64(value).ok()?;
        if value == 0 || value > MAX_TOTAL {
            return None;
        }
        found = Some(value);
    }
    found
}

/// Strict host check mirroring the extractor's SignedUrl rules: exactly a
/// subdomain of googlevideo.com with well-formed DNS labels.
fn valid_host(host: &str) -> bool {
    host.ends_with(".googlevideo.com")
        && host.len() > ".googlevideo.com".len()
        && host.len() <= 253
        && host.split('.').all(|label| {
            !label.is_empty()
                && label.len() <= 63
                && label.as_bytes()[0].is_ascii_alphanumeric()
                && label.as_bytes()[label.len() - 1].is_ascii_alphanumeric()
                && label.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
        })
}

/// Strict shape check for the admitted signed URL string: exact https
/// googlevideo authority (no userinfo, no port, well-formed labels), exact
/// `/videoplayback` path, no fragment/backslash, bounded ASCII, a query, and
/// no pre-existing range parameter in any encoding.
fn validate_admitted(admitted: &str) -> Result<(), Error> {
    if admitted.is_empty()
        || admitted.len() > 16384
        || !admitted.is_ascii()
        || admitted.bytes().any(|b| b <= b' ' || b == 127 || b == b'\\')
        || admitted.contains('#')
        || !admitted.starts_with("https://")
        || !admitted.contains('?')
    {
        return Err(Error::UrlUnsafe);
    }
    let rest = &admitted["https://".len()..];
    let authority_end = rest.find('/').unwrap_or(rest.len());
    let authority = &rest[..authority_end];
    if authority.is_empty() || authority.contains('@') || authority.contains(':') {
        return Err(Error::UrlUnsafe);
    }
    if !valid_host(authority) {
        return Err(Error::UrlUnsafe);
    }
    let after = &rest[authority_end..];
    let path_end = after.find('?').unwrap_or(after.len());
    if &after[..path_end] != "/videoplayback" {
        return Err(Error::UrlUnsafe);
    }
    if query_has_param(admitted, b"range") {
        return Err(Error::UrlAlreadyRanged);
    }
    Ok(())
}

/// A planned bounded request. The URL is the admitted string byte-for-byte
/// (never rewritten); only the Range header value is planned. Sensitive:
/// zeroized on drop; intentionally NO Debug/Serialize.
pub struct Plan {
    pub url: Zeroizing<String>,
    pub range_header: String,
}

/// Fixed integration API: plan one bounded HTTP Range header for an ALREADY
/// admitted media URL. The request URI is NEVER mutated: `Plan.url` is the
/// admitted string byte-for-byte, and `candidate` must equal it exactly -
/// there are no aliases and no query variants. The header carries the
/// requested start with a finite cap: `start..=min(requestedEnd,
/// start+MAX_CHUNK-1, clen-1)`; an absent header plans from byte 0. A
/// repeated on_before_resource_load with an already capped header replans
/// idempotently (min is stable).
pub fn plan(admitted: &str, candidate: &str, range: Option<&str>) -> Result<Plan, Error> {
    validate_admitted(admitted)?;
    if candidate != admitted {
        return Err(Error::NotAdmitted);
    }
    let total = content_length(admitted).ok_or(Error::MissingContentLength)?;
    let (start, requested_end) = parse_range_header(range)?;
    if start >= total {
        return Err(Error::Overflow);
    }
    let cap_end = start
        .checked_add(MAX_CHUNK - 1)
        .ok_or(Error::Overflow)?;
    let mut end = cap_end.min(total - 1);
    if let Some(requested) = requested_end {
        end = end.min(requested);
    }
    Ok(Plan {
        url: Zeroizing::new(admitted.to_string()),
        range_header: format!("bytes={start}-{end}"),
    })
}

/// Fixed integration API: the candidate is authorized only when it is the
/// immutable admitted string byte-for-byte. Every query/URI variant -
/// including any former range-suffix shape - is refused.
pub fn admitted_matches(admitted: &str, candidate: &str) -> bool {
    candidate == admitted
}

#[cfg(test)]
mod tests {
    use super::*;

    const TOTAL: u64 = 33_554_432;
    const URL: &str = "https://rr1---sn-example.googlevideo.com/videoplayback?expire=1&clen=33554432&sig=AbC%2F-x";

    fn planned(header: Option<&str>) -> Result<(String, String), Error> {
        plan(URL, URL, header).map(|p| (p.url.as_str().to_string(), p.range_header))
    }

    fn planned_err(a: &str, c: &str, r: Option<&str>) -> Error {
        plan(a, c, r).err().expect("must fail")
    }

    #[test]
    fn uri_is_immutable_for_every_header_and_seek_position() {
        for header in [None, Some("bytes=0-"), Some("bytes=100-"),
                       Some("bytes=2097152-"), Some("bytes=30000000-"),
                       Some("bytes=33554431-"), Some("bytes=0-999")] {
            let (u, _) = planned(header).unwrap();
            assert_eq!(u, URL, "header {header:?}");
        }
    }

    #[test]
    fn header_carries_start_once_with_a_two_mib_cap_and_clen_eof() {
        let (_, h) = planned(None).unwrap();
        assert_eq!(h, "bytes=0-2097151");
        let (_, h) = planned(Some("bytes=0-")).unwrap();
        assert_eq!(h, "bytes=0-2097151");
        let (_, h) = planned(Some("bytes=2097152-")).unwrap();
        assert_eq!(h, "bytes=2097152-4194303");
        let (_, h) = planned(Some("bytes=30000000-")).unwrap();
        assert_eq!(h, "bytes=30000000-32097151");
        let (_, h) = planned(Some("bytes=33554431-")).unwrap();
        assert_eq!(h, "bytes=33554431-33554431");
        let (_, h) = planned(Some("bytes=100-150")).unwrap();
        assert_eq!(h, "bytes=100-150");
        let (_, h) = planned(Some("bytes=0-99999999999")).unwrap();
        assert_eq!(h, "bytes=0-2097151");
        let (_, h) = planned(Some("bytes=33500000-99999999999")).unwrap();
        assert_eq!(h, "bytes=33500000-33554431");
        assert_eq!(planned_err(URL, URL, Some("bytes=33554432-")), Error::Overflow);
        assert_eq!(planned_err(URL, URL, Some("bytes=99999999999-")), Error::Overflow);
    }

    #[test]
    fn repeated_on_before_with_capped_header_is_idempotent() {
        let first = plan(URL, URL, Some("bytes=0-")).unwrap();
        let again = plan(URL, URL, Some(&first.range_header)).unwrap();
        assert_eq!(again.range_header, first.range_header);
        assert_eq!(again.url.as_str(), URL);
        let next = plan(URL, URL, Some("bytes=2097152-")).unwrap();
        assert_eq!(next.range_header, "bytes=2097152-4194303");
    }

    #[test]
    fn every_uri_variant_is_denied_and_never_planned() {
        for bad in [
            format!("{URL}&range=0-33554431"),   // former full-suffix shape
            format!("{URL}&range=0-2097151"),    // chunk shape
            format!("{URL}&range=2097152-4194303"),
            format!("{URL}&x=1"),
            format!("{URL}#f"),
            "https://evil.example/videoplayback?clen=33554432".to_string(),
            String::new(),
        ] {
            assert!(!admitted_matches(URL, &bad), "{bad}");
            assert_eq!(planned_err(URL, &bad, None), Error::NotAdmitted, "{bad}");
        }
        assert!(admitted_matches(URL, URL));
    }

    #[test]
    fn content_length_is_a_strict_typed_probe() {
        assert_eq!(content_length(URL), Some(TOTAL));
        let v = "https://h.googlevideo.com/videoplayback";
        assert_eq!(content_length(&format!("{v}?clen=1073741824")), Some(MAX_TOTAL));
        assert_eq!(content_length(&format!("{v}?a=1")), None);
        assert_eq!(content_length(&format!("{v}?clen=0")), None);
        assert_eq!(content_length(&format!("{v}?clen=01")), None);
        assert_eq!(content_length(&format!("{v}?clen=abc")), None);
        assert_eq!(content_length(&format!("{v}?clen=%31%32")), None);
        assert_eq!(content_length(&format!("{v}?clen=1073741825")), None);
        assert_eq!(content_length(&format!("{v}?clen=18446744073709551616")), None);
        assert_eq!(content_length(&format!("{v}?clen=5&clen=6")), None);
        assert_eq!(content_length(&format!("{v}?clen=5&%63len=6")), None);
        assert_eq!(content_length(&format!("{v}?sig=a%26clen%3D1")), None);
        // Strictly invalid originals are not eligible either.
        assert_eq!(content_length(&format!("{URL}&range=0-9")), None);
        assert_eq!(content_length("https://evil.example/videoplayback?clen=10"), None);
        // plan() fails closed without a usable clen; the caller no-ops the
        // ORIGINAL request instead (unsupported clip fallback).
        assert_eq!(planned_err(&format!("{v}?a=1"), &format!("{v}?a=1"), None),
                   Error::MissingContentLength);
    }

    #[test]
    fn malformed_or_dangerous_headers_are_typed_refusals() {
        use super::Error::*;
        for (header, expected) in [
            ("bytes=0-1,5-9", MultipartRange),
            ("bytes=-500", SuffixRange),
            ("bytes=01-2", NonCanonicalNumber),
            ("bytes=00-2", NonCanonicalNumber),
            ("bytes=+1-2", NonCanonicalNumber),
            ("bytes= 0-1", MalformedHeader),
            ("bytes=0-1\t", MalformedHeader),
            ("bytes=0-1-2", NonCanonicalNumber),
            ("bytes=5-4", InvertedBounds),
            ("bytes=18446744073709551616-", Overflow),
            ("bytes=18446744073709551615-", Overflow),
            ("items=0-1", MalformedHeader),
            ("", MalformedHeader),
            ("bytes=", MalformedHeader),
        ] {
            assert_eq!(planned_err(URL, URL, Some(header)), expected, "{header}");
        }
        assert_eq!(planned_err(URL, URL, Some("bytes=1099511627776-")), Overflow);
    }

    #[test]
    fn unsafe_or_already_ranged_admitted_urls_fail_closed() {
        use super::Error::*;
        let f = |a: &str| plan(a, a, None).err().expect("must fail");
        let v = "https://h.googlevideo.com/videoplayback";
        assert_eq!(f(&format!("{v}?clen=5&range=0-1")), UrlAlreadyRanged);
        assert_eq!(f(&format!("{v}?clen=5&%72ange=0-1")), UrlAlreadyRanged);
        assert_eq!(f(&format!("{v}?clen=5&RANGE=0-1")), UrlAlreadyRanged);
        let ok = plan(&format!("{v}?clen=5&sig=a%26range%3D1"),
                      &format!("{v}?clen=5&sig=a%26range%3D1"), None).unwrap();
        assert_eq!(ok.url.as_str(), format!("{v}?clen=5&sig=a%26range%3D1"));
        assert_eq!(ok.range_header, "bytes=0-4");
        assert_eq!(f(v), UrlUnsafe);
        assert_eq!(f("http://h.googlevideo.com/videoplayback?clen=5"), UrlUnsafe);
        assert_eq!(f("https://googlevideo.com/videoplayback?clen=5"), UrlUnsafe);
        assert_eq!(f("https://evilgooglevideo.com/videoplayback?clen=5"), UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com.evil.example/videoplayback?clen=5"), UrlUnsafe);
        assert_eq!(f("https://user@h.googlevideo.com/videoplayback?clen=5"), UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com:8443/videoplayback?clen=5"), UrlUnsafe);
        assert_eq!(f(&format!("{v}?clen=5#frag")), UrlUnsafe);
        assert_eq!(f(&format!("{v}?clen=5 x")), UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com/other?clen=5"), UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com/videoplayback/extra?clen=5"), UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com/videoplayback?clen=5\\x"), UrlUnsafe);
        assert_eq!(f("https://-bad.googlevideo.com/videoplayback?clen=5"), UrlUnsafe);
        assert_eq!(f("https://h..googlevideo.com/videoplayback?clen=5"), UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com./videoplayback?clen=5"), UrlUnsafe);
    }
}
