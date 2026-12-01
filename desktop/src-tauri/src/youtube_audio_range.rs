//! Bounded audio range translation for the light player's admitted media.
//!
//! Native facts (Root, live-opus-*-01dec): the same admitted audio URL stalls
//! (readyState 2) under Chromium's open HTTP Range paging, stays stall-prone
//! with an open-ended `range=0-` query, and plays smoothly when the CDN
//! receives a FINITE bounded query range. This pure module plans bounded
//! (<=2 MiB) query-range variants of an ALREADY admitted signed URL and
//! canonically matches such variants back to the admitted grant entry.
//!
//! Contracts: no new authority (plan() requires the candidate to be the
//! admitted string byte-for-byte; a planned URL only ever appends one exact
//! trailing `&range=<decimal>-<decimal>` of at most MAX_CHUNK bytes), no
//! query reserialization (the admitted string is preserved byte-for-byte),
//! strict Range-header parsing (no multipart/suffix/non-canonical/overflow/
//! inverted forms), fail-closed errors for the caller (any Err means the
//! caller cancels; a mutated URL must never bypass the bounds), and no
//! secret leakage (planned URL zeroized on drop, no Debug on Plan, typed
//! secret-free errors).

use zeroize::Zeroizing;

/// One planned request never spans more than 2 MiB of media bytes.
pub const MAX_CHUNK: u64 = 2 * 1024 * 1024;
/// Absolute bound for a seek offset; far beyond any real media length.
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
    /// u64 parse or arithmetic overflow, or start beyond MAX_START.
    Overflow,
    /// start > end.
    InvertedBounds,
    /// The admitted URL already carries a (possibly encoded) range parameter.
    UrlAlreadyRanged,
    /// The admitted URL string fails the strict signed-URL shape checks.
    UrlUnsafe,
}

/// Backwards-compatible alias used by earlier tests/review notes.
pub type RangePlanError = Error;

/// A planned bounded request. Sensitive: the URL is zeroized on drop and the
/// struct intentionally has NO Debug/Serialize; read the fields directly.
pub struct Plan {
    pub url: Zeroizing<String>,
    pub range_header: String,
}

/// Inclusive byte span of one planned request (kept for tests/review).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PlannedRange {
    pub start: u64,
    pub end: u64,
}

impl PlannedRange {
    pub fn len(self) -> u64 {
        self.end - self.start + 1
    }
    pub fn is_empty(self) -> bool {
        false // construction forbids inverted bounds
    }
    /// Exact value the caller must set as the request Range header.
    pub fn header_value(self) -> String {
        format!("bytes={}-{}", self.start, self.end)
    }
}

/// Sensitive planned URL wrapper kept for the earlier API alias.
pub struct PlannedUrl(Zeroizing<String>);

impl PlannedUrl {
    pub fn as_str(&self) -> &str {
        self.0.as_str()
    }
}

impl std::fmt::Debug for PlannedUrl {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("PlannedUrl([redacted])")
    }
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
/// simply fails the "range" comparison and keeps unknown names allowed.
fn name_is_range(name: &str) -> bool {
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
    decoded.eq_ignore_ascii_case(b"range")
}

/// Does the query carry a `range` parameter in any percent-encoded spelling?
fn query_has_range_param(url: &str) -> bool {
    let Some(query) = url.split_once('?').map(|(_, q)| q) else { return false };
    query
        .split('&')
        .any(|pair| name_is_range(pair.split('=').next().unwrap_or("")))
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
    if query_has_range_param(admitted) {
        return Err(Error::UrlAlreadyRanged);
    }
    Ok(())
}

/// Fixed integration API: plan one bounded (<=MAX_CHUNK) query-range variant
/// of an ALREADY admitted audio URL. `candidate` must be the admitted string
/// byte-for-byte OR its previously planned bounded variant (a repeated
/// on_before_resource_load sees the mutated URL); anything else fails
/// closed. The NEW bounded range is always appended to the ORIGINAL admitted
/// string, never to the candidate, so re-entry cannot stack range params.
pub fn plan(admitted: &str, candidate: &str, range: Option<&str>) -> Result<Plan, Error> {
    validate_admitted(admitted)?;
    if match_admitted_or_range(admitted, candidate).is_none() {
        return Err(Error::NotAdmitted);
    }
    let (start, requested_end) = parse_range_header(range)?;
    let cap_end = start
        .checked_add(MAX_CHUNK - 1)
        .ok_or(Error::Overflow)?;
    let end = requested_end.map_or(cap_end, |e| e.min(cap_end));
    let mut url = String::with_capacity(admitted.len() + 32);
    url.push_str(admitted);
    url.push_str("&range=");
    url.push_str(&start.to_string());
    url.push('-');
    url.push_str(&end.to_string());
    if url.len() > 16384 {
        return Err(Error::UrlUnsafe);
    }
    Ok(Plan {
        url: Zeroizing::new(url),
        range_header: format!("bytes={start}-{end}"),
    })
}

/// Result of canonicalizing a request URL against the admitted grant entry.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CanonicalMatch {
    /// Byte-identical to the admitted URL.
    Exact,
    /// The admitted URL plus exactly one valid bounded trailing range.
    Ranged(PlannedRange),
}

/// Grant-facing canonical match: the candidate is authorized only when it is
/// the immutable admitted string itself (lookup-only; plan() still validates
/// the admitted URL strictly), or that string plus one exact trailing
/// `&range=<canonical>-<canonical>` of at most MAX_CHUNK bytes. Variants are
/// matched only against a strictly valid admitted URL. Origin-only or
/// otherwise-arbitrary candidates are never matched.
pub fn match_admitted_or_range(admitted: &str, candidate: &str) -> Option<CanonicalMatch> {
    if candidate == admitted {
        return Some(CanonicalMatch::Exact);
    }
    validate_admitted(admitted).ok()?;
    if candidate.len() > 16384 {
        return None;
    }
    let rest = candidate.strip_prefix(admitted)?;
    let spec = rest.strip_prefix("&range=")?;
    let (start_text, end_text) = spec.split_once('-')?;
    let start = canonical_u64(start_text).ok()?;
    let end = canonical_u64(end_text).ok()?;
    let span = end.checked_sub(start)?.checked_add(1)?;
    if start >= MAX_START || span > MAX_CHUNK {
        return None;
    }
    Some(CanonicalMatch::Ranged(PlannedRange { start, end }))
}

/// Fixed integration API: boolean form of the canonical grant match.
pub fn admitted_matches(admitted: &str, candidate: &str) -> bool {
    match_admitted_or_range(admitted, candidate).is_some()
}

/// Backwards-compatible alias of [`plan`] returning the earlier tuple shape.
pub fn plan_audio_range(
    original_admitted_url: &str,
    range_header: Option<&str>,
) -> Result<(PlannedUrl, PlannedRange), Error> {
    let planned = plan(original_admitted_url, original_admitted_url, range_header)?;
    let range = planned.range_header
        .strip_prefix("bytes=")
        .and_then(|spec| spec.split_once('-'))
        .and_then(|(s, e)| Some((canonical_u64(s).ok()?, canonical_u64(e).ok()?)))
        .map(|(start, end)| PlannedRange { start, end })
        .ok_or(Error::MalformedHeader)?;
    Ok((PlannedUrl(planned.url), range))
}

#[cfg(test)]
mod tests {
    use super::*;

    const URL: &str = "https://rr1---sn-example.googlevideo.com/videoplayback?expire=1&sig=AbC%2F-x";

    fn planned(header: Option<&str>) -> Result<(String, String), Error> {
        plan(URL, URL, header).map(|p| (p.url.as_str().to_string(), p.range_header))
    }

    fn plan_old(header: Option<&str>) -> Result<(String, PlannedRange), RangePlanError> {
        plan_audio_range(URL, header).map(|(u, r)| (u.as_str().to_string(), r))
    }

    #[test]
    fn fixed_api_plans_bounded_chunks_and_fails_closed() {
        let (u, h) = planned(None).unwrap();
        assert_eq!(u, format!("{URL}&range=0-2097151"));
        assert_eq!(h, "bytes=0-2097151");
        let (u, h) = planned(Some("bytes=100-")).unwrap();
        assert_eq!(u, format!("{URL}&range=100-2097251"));
        assert_eq!(h, "bytes=100-2097251");
        // A validated bounded variant is re-planned from the admitted URL;
        // anything else is fail-closed.
        let replanned = plan(URL, &format!("{URL}&range=0-1"), None).unwrap();
        assert_eq!(replanned.url.as_str(), format!("{URL}&range=0-2097151").as_str());
        assert_eq!(planned_err(URL, "https://evil.example/x?a=1", None), Error::NotAdmitted);
        assert_eq!(planned_err(URL, &format!("{URL}&x=1"), None), Error::NotAdmitted);
        // No Debug on Plan by construction; URL accessible only via fields.
        let p = plan(URL, URL, None).unwrap();
        assert!(p.url.as_str().starts_with(URL));
    }

    fn planned_err(a: &str, c: &str, r: Option<&str>) -> Error {
        plan(a, c, r).err().expect("must fail")
    }

    #[test]
    fn initial_and_open_ranges_become_bounded_chunks() {
        let (u, r) = plan_old(None).unwrap();
        assert_eq!(r, PlannedRange { start: 0, end: MAX_CHUNK - 1 });
        assert_eq!(u, format!("{URL}&range=0-2097151"));
        let (_, r) = plan_old(Some("bytes=0-")).unwrap();
        assert_eq!(r.end, MAX_CHUNK - 1);
        let (u, r) = plan_old(Some("bytes=100-")).unwrap();
        assert_eq!(r, PlannedRange { start: 100, end: 100 + MAX_CHUNK - 1 });
        assert!(u.starts_with(URL) && u.ends_with("&range=100-2097251"));
    }

    #[test]
    fn explicit_and_oversized_ends_are_capped_at_two_mib() {
        let (_, r) = plan_old(Some("bytes=0-2097151")).unwrap();
        assert_eq!(r.len(), MAX_CHUNK);
        let (_, r) = plan_old(Some("bytes=0-99999999")).unwrap();
        assert_eq!(r, PlannedRange { start: 0, end: MAX_CHUNK - 1 });
        let (_, r) = plan_old(Some("bytes=5-2097156")).unwrap();
        assert_eq!(r.len(), MAX_CHUNK);
        let (_, r) = plan_old(Some("bytes=5-2097157")).unwrap();
        assert_eq!(r.end, 5 + MAX_CHUNK - 1);
    }

    #[test]
    fn sequential_offsets_and_seeks_keep_their_start() {
        let (_, r) = plan_old(Some("bytes=2097152-")).unwrap();
        assert_eq!(r, PlannedRange { start: 2097152, end: 2097152 + MAX_CHUNK - 1 });
        let (_, r) = plan_old(Some("bytes=500000000-500000100")).unwrap();
        assert_eq!(r, PlannedRange { start: 500000000, end: 500000100 });
        assert_eq!(r.header_value(), "bytes=500000000-500000100");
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
            assert_eq!(plan_old(Some(header)).unwrap_err(), expected, "{header}");
        }
        assert_eq!(plan_old(Some("bytes=1099511627777-")).unwrap_err(), Overflow);
        assert_eq!(plan_old(Some("bytes=1099511627776-")).unwrap_err(), Overflow);
    }

    #[test]
    fn unsafe_or_already_ranged_admitted_urls_fail_closed() {
        use super::Error::*;
        let f = |a: &str| plan(a, a, None).err().expect("must fail");
        let v = "https://h.googlevideo.com/videoplayback";
        assert_eq!(f(&format!("{v}?a=1&range=0-1")), UrlAlreadyRanged);
        assert_eq!(f(&format!("{v}?range=0-1")), UrlAlreadyRanged);
        // Percent-encoded parameter NAME spellings are still a range param.
        assert_eq!(f(&format!("{v}?a=1&%72ange=0-1")), UrlAlreadyRanged);
        assert_eq!(f(&format!("{v}?a=1&r%61nge=0-1")), UrlAlreadyRanged);
        assert_eq!(f(&format!("{v}?a=1&RANGE=0-1")), UrlAlreadyRanged);
        // Encoded inside a VALUE is not a parameter.
        let ok = plan(&format!("{v}?sig=a%26range%3D1"),
                      &format!("{v}?sig=a%26range%3D1"), None).unwrap();
        assert!(ok.url.as_str().ends_with("&range=0-2097151"));
        // Strict authority/shape checks.
        assert_eq!(f(v), UrlUnsafe); // no query
        assert_eq!(f("http://h.googlevideo.com/videoplayback?a=1"), UrlUnsafe);
        assert_eq!(f("https://googlevideo.com/videoplayback?a=1"), UrlUnsafe); // bare domain
        assert_eq!(f("https://evilgooglevideo.com/videoplayback?a=1"), UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com.evil.example/videoplayback?a=1"), UrlUnsafe);
        assert_eq!(f("https://user@h.googlevideo.com/videoplayback?a=1"), UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com:8443/videoplayback?a=1"), UrlUnsafe);
        assert_eq!(f(&format!("{v}?a=1#frag")), UrlUnsafe);
        assert_eq!(f(&format!("{v}?a=1 x")), UrlUnsafe);
        assert_eq!(f(&format!("{v}?a=1\u{7f}")), UrlUnsafe);
    }

    #[test]
    fn planned_url_is_exactly_one_trailing_param_and_redacted() {
        let (u, _) = planned(Some("bytes=0-")).unwrap();
        assert_eq!(u.len(), URL.len() + "&range=0-2097151".len());
        assert!(u.starts_with(URL));
        let (legacy, _) = plan_audio_range(URL, None).unwrap();
        assert_eq!(format!("{legacy:?}"), "PlannedUrl([redacted])");
        assert!(!format!("{legacy:?}").contains("googlevideo"));
    }

    #[test]
    fn repeated_on_before_with_previous_variant_replans_from_the_admitted_url() {
        // First request: original URL, open range.
        let first = plan(URL, URL, Some("bytes=0-")).unwrap();
        assert_eq!(first.url.as_str(), format!("{URL}&range=0-2097151").as_str());
        // Re-entry with the already-mutated URL and the SAME header is
        // idempotent (double on_before_resource_load invocation).
        let again = plan(URL, first.url.as_str(), Some("bytes=0-")).unwrap();
        assert_eq!(again.url.as_str(), first.url.as_str());
        // Next sequential request carries the previous mutated URL but a new
        // header: the NEW range is appended to the ORIGINAL admitted string,
        // never stacked onto the candidate.
        let next = plan(URL, first.url.as_str(), Some("bytes=2097152-")).unwrap();
        assert_eq!(next.url.as_str(), format!("{URL}&range=2097152-4194303").as_str());
        assert_eq!(next.range_header, "bytes=2097152-4194303");
        assert_eq!(next.url.as_str().matches("&range=").count(), 1);
        // A candidate variant beyond the chunk bound is not admitted at all.
        assert_eq!(plan(URL, &format!("{URL}&range=0-9999999"), None).err(),
                   Some(Error::NotAdmitted));
    }

    #[test]
    fn match_rejects_overflowing_spans_and_invalid_admitted() {
        // end-start+1 would overflow u64 for 0..=u64::MAX: must reject, not wrap.
        assert_eq!(match_admitted_or_range(URL, &format!("{URL}&range=0-18446744073709551615")), None);
        assert_eq!(match_admitted_or_range(URL, &format!("{URL}&range=1-18446744073709551615")), None);
        // Variants are matched only against a strictly valid admitted URL.
        let bad_admitted = "https://h.googlevideo.com/other?a=1";
        assert_eq!(match_admitted_or_range(bad_admitted, &format!("{bad_admitted}&range=0-1")), None);
        // Exact lookup still matches (plan() is the strict gate).
        assert_eq!(match_admitted_or_range(bad_admitted, bad_admitted), Some(CanonicalMatch::Exact));
        // Overlong candidate (admitted near the bound + suffix) is rejected.
        let base = "https://h.googlevideo.com/videoplayback?sig=";
        let long_admitted = format!("{base}{}", "a".repeat(16384 - base.len()));
        assert_eq!(long_admitted.len(), 16384);
        let long_candidate = format!("{long_admitted}&range=0-1");
        assert!(long_candidate.len() > 16384);
        assert_eq!(match_admitted_or_range(&long_admitted, &long_candidate), None);
    }

    #[test]
    fn strict_path_and_authority_shapes_are_enforced() {
        let f = |a: &str| plan(a, a, None).err().expect("must fail");
        assert_eq!(f("https://h.googlevideo.com/other?a=1"), Error::UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com/videoplayback/extra?a=1"), Error::UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com/videoplayback?a=1\\x"), Error::UrlUnsafe);
        assert_eq!(f("https://-bad.googlevideo.com/videoplayback?a=1"), Error::UrlUnsafe);
        assert_eq!(f("https://h..googlevideo.com/videoplayback?a=1"), Error::UrlUnsafe);
        assert_eq!(f("https://h_.googlevideo.com/videoplayback?a=1"), Error::UrlUnsafe);
        assert_eq!(f("https://h.googlevideo.com./videoplayback?a=1"), Error::UrlUnsafe);
        // Valid shape still plans.
        assert!(plan("https://h.googlevideo.com/videoplayback?a=1",
                     "https://h.googlevideo.com/videoplayback?a=1", None).is_ok());
    }

    #[test]
    fn canonical_match_admits_only_exact_or_one_bounded_trailing_range() {
        use CanonicalMatch::*;
        assert_eq!(match_admitted_or_range(URL, URL), Some(Exact));
        assert!(admitted_matches(URL, URL));
        assert_eq!(match_admitted_or_range(URL, &format!("{URL}&range=0-2097151")),
                   Some(Ranged(PlannedRange { start: 0, end: 2097151 })));
        assert!(admitted_matches(URL, &format!("{URL}&range=2097152-4194303")));
        for bad in [
            "https://evil.example/videoplayback?expire=1&sig=AbC%2F-x".to_string(),
            "https://rr1---sn-example.googlevideo.com/videoplayback".to_string(),
            format!("{URL}&range=0-2097152"),
            format!("{URL}&range=0-1&x=2"),
            format!("{URL}&x=2&range=0-1"),
            format!("{URL}&Range=0-1"),
            format!("{URL}&range=01-1"),
            format!("{URL}&range=5-4"),
            format!("{URL}&range=0-"),
            format!("{URL}&range=-1"),
            format!("{URL}&range=0-1&range=2-3"),
            format!("{URL}x"),
            String::new(),
        ] {
            assert_eq!(match_admitted_or_range(URL, &bad), None, "{bad}");
            assert!(!admitted_matches(URL, &bad), "{bad}");
        }
        assert_eq!(match_admitted_or_range(URL, &format!("{URL}&range=1099511627777-1099511627778")), None);
    }
}
