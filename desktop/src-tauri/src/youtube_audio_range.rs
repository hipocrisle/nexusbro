//! Finite audio range planning for admitted signed URLs (measured contract).
//!
//! Measured CDN geometry (Root, fresh 251-3, clen 36680387):
//! - query `range=0-2097151` + HTTP `Range: bytes=0-2097151` ->
//!   `Content-Range: bytes 0-2097151/2097152`: the CDN defines the QUERY
//!   SLICE as the WHOLE ENTITY, so the element saw a 2 MiB "file" and
//!   treated the first chunk boundary (104.5s) as end-of-stream;
//! - query `range=0-(clen-1)` + matching header ->
//!   `bytes 0-36680386/36680387`: correct stable entity;
//! - query `range=2097152-(clen-1)` + header `bytes=2097152-...` applied the
//!   offset TWICE (`bytes 2097152-.../34583235`): wrong resource.
//!
//! Contract derived from those facts: the URI query is ALWAYS the fixed
//! whole-resource `range=0-(clen-1)` (the server entity keeps the natural
//! clen length), while the HTTP Range header carries the requested start
//! with a finite cap of MAX_CHUNK bytes (<= clen-1). The seek offset is
//! applied exactly once (in the header), bodies stay <=2 MiB, and the
//! element sees a stable entity with normal 206 paging.
//!
//! Safety contracts: no new authority (plan() accepts only the admitted
//! string byte-for-byte or its one exact fixed-query variant; the planned
//! URL only ever appends that one deterministic suffix), no query
//! reserialization (the admitted string is preserved byte-for-byte), strict
//! parsing, fail-closed typed errors, and no secret leakage (planned URL
//! zeroized on drop, no Debug on Plan). `clen` comes from the validated
//! signed URL only and is NOT server-authority proof: originals without a
//! usable clen are the caller's no-op fallback, mutated URLs without one
//! fail strictly. This helper never caches, copies or downloads bodies.

use zeroize::Zeroizing;

/// Maximum bytes one planned HTTP Range body may span.
pub const MAX_CHUNK: u64 = 2 * 1024 * 1024;
/// Natural upper bound for one audio file (1 GiB); far beyond real Opus
/// tracks and far below any arithmetic danger.
pub const MAX_TOTAL: u64 = 1 << 30;
/// Absolute bound for a seek offset; subsumed by total <= MAX_TOTAL.
pub const MAX_START: u64 = 1 << 40;

/// Typed, secret-free failures. The caller fails closed on every Err.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    /// Candidate is neither the admitted URL nor its one fixed-query variant.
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

/// Backwards-compatible alias used by earlier tests/review notes.
pub type RangePlanError = Error;

/// A planned bounded request. Sensitive: the URL is zeroized on drop and the
/// struct intentionally has NO Debug/Serialize; read the fields directly.
pub struct Plan {
    pub url: Zeroizing<String>,
    pub range_header: String,
}

/// Inclusive byte span of one planned HTTP Range (kept for tests/review).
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
/// Typed None for: absent, duplicate (including percent-encoded name
/// spellings), non-canonical/encoded values, 0, or above MAX_TOTAL. This is
/// an eligibility probe for the caller's no-op fallback, not server proof.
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

/// The one deterministic fixed-query suffix: the whole immutable resource.
fn fixed_query_suffix(total: u64) -> String {
    format!("&range=0-{}", total - 1)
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

/// Fixed integration API: plan one request against an ALREADY admitted audio
/// URL. The planned URI always carries the ONE fixed whole-resource query
/// `&range=0-(clen-1)` (stable entity of natural clen length); the returned
/// `range_header` carries the requested start with a finite cap:
/// `start..=min(requestedEnd, start+MAX_CHUNK-1, clen-1)`, so every body is
/// at most MAX_CHUNK bytes and the seek offset is applied exactly once.
/// `candidate` must be the admitted string byte-for-byte or exactly its one
/// fixed-query variant (a repeated on_before_resource_load sees the mutated
/// URL); anything else fails closed. Absent header plans from byte 0.
pub fn plan(admitted: &str, candidate: &str, range: Option<&str>) -> Result<Plan, Error> {
    validate_admitted(admitted)?;
    let total = content_length(admitted).ok_or(Error::MissingContentLength)?;
    let suffix = fixed_query_suffix(total);
    let candidate_ok = candidate == admitted
        || candidate
            .strip_prefix(admitted)
            .is_some_and(|rest| rest == suffix.as_str());
    if !candidate_ok {
        return Err(Error::NotAdmitted);
    }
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
    let mut url = String::with_capacity(admitted.len() + suffix.len());
    url.push_str(admitted);
    url.push_str(&suffix);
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
    /// Byte-identical to the admitted URL (lookup-only).
    Exact,
    /// The admitted URL plus exactly the one fixed whole-resource query.
    Ranged(PlannedRange),
}

/// Grant-facing canonical match: the candidate is authorized only when it is
/// the immutable admitted string itself (lookup-only; plan() still validates
/// the admitted URL strictly), or that string plus exactly the one fixed
/// `&range=0-(clen-1)` suffix derived from its clen. Arbitrary range
/// variants are never matched; the seek offset lives only in the header.
pub fn match_admitted_or_range(admitted: &str, candidate: &str) -> Option<CanonicalMatch> {
    if candidate == admitted {
        return Some(CanonicalMatch::Exact);
    }
    validate_admitted(admitted).ok()?;
    if candidate.len() > 16384 {
        return None;
    }
    let total = content_length(admitted)?;
    let rest = candidate.strip_prefix(admitted)?;
    if rest != fixed_query_suffix(total).as_str() {
        return None;
    }
    Some(CanonicalMatch::Ranged(PlannedRange { start: 0, end: total - 1 }))
}

/// Fixed integration API: boolean form of the canonical grant match.
pub fn admitted_matches(admitted: &str, candidate: &str) -> bool {
    match_admitted_or_range(admitted, candidate).is_some()
}

/// Backwards-compatible alias of [`plan`] returning the earlier tuple shape
/// (the PlannedRange now describes the planned HEADER span).
pub fn plan_audio_range(
    original_admitted_url: &str,
    range_header: Option<&str>,
) -> Result<(PlannedUrl, PlannedRange), Error> {
    let planned = plan(original_admitted_url, original_admitted_url, range_header)?;
    let range = planned
        .range_header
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

    // Measured-shape fixture: 32 MiB natural content, old failing chunk 2 MiB.
    const TOTAL: u64 = 33_554_432;
    const URL: &str = "https://rr1---sn-example.googlevideo.com/videoplayback?expire=1&clen=33554432&sig=AbC%2F-x";
    const FIXED: &str = "https://rr1---sn-example.googlevideo.com/videoplayback?expire=1&clen=33554432&sig=AbC%2F-x&range=0-33554431";

    fn planned(header: Option<&str>) -> Result<(String, String), Error> {
        plan(URL, URL, header).map(|p| (p.url.as_str().to_string(), p.range_header))
    }

    fn plan_old(header: Option<&str>) -> Result<(String, PlannedRange), RangePlanError> {
        plan_audio_range(URL, header).map(|(u, r)| (u.as_str().to_string(), r))
    }

    fn planned_err(a: &str, c: &str, r: Option<&str>) -> Error {
        plan(a, c, r).err().expect("must fail")
    }

    #[test]
    fn uri_is_the_stable_fixed_entity_for_every_header_offset() {
        // The query NEVER carries the seek offset: same URI for all headers.
        for header in [None, Some("bytes=0-"), Some("bytes=100-"),
                       Some("bytes=2097152-"), Some("bytes=33554431-"),
                       Some("bytes=0-999")] {
            let (u, _) = planned(header).unwrap();
            assert_eq!(u, FIXED, "header {header:?}");
        }
    }

    #[test]
    fn header_carries_start_once_with_a_two_mib_cap() {
        // First body: initial request.
        let (_, h) = planned(None).unwrap();
        assert_eq!(h, "bytes=0-2097151");
        let (_, h) = planned(Some("bytes=0-")).unwrap();
        assert_eq!(h, "bytes=0-2097151");
        // Next body after the first 2 MiB chunk.
        let (_, h) = planned(Some("bytes=2097152-")).unwrap();
        assert_eq!(h, "bytes=2097152-4194303");
        // Late seek.
        let (_, h) = planned(Some("bytes=30000000-")).unwrap();
        assert_eq!(h, "bytes=30000000-32097151");
        // Final short body / EOF edge.
        let (_, h) = planned(Some("bytes=33554431-")).unwrap();
        assert_eq!(h, "bytes=33554431-33554431");
        // Explicit ends are preserved but still capped at 2 MiB and clen-1.
        let (_, h) = planned(Some("bytes=100-150")).unwrap();
        assert_eq!(h, "bytes=100-150");
        let (_, h) = planned(Some("bytes=0-99999999999")).unwrap();
        assert_eq!(h, "bytes=0-2097151");
        let (_, h) = planned(Some("bytes=33500000-99999999999")).unwrap();
        assert_eq!(h, "bytes=33500000-33554431");
        // start at/beyond the content end is a typed refusal.
        assert_eq!(planned_err(URL, URL, Some("bytes=33554432-")), Error::Overflow);
        assert_eq!(planned_err(URL, URL, Some("bytes=99999999999-")), Error::Overflow);
    }

    #[test]
    fn server_entity_geometry_model_stays_clen_and_offset_applies_once() {
        // Model of the measured CDN behavior: the query slice defines the
        // entity; Content-Range echoes the header slice within that entity.
        let entity_len = |url: &str| -> u64 {
            let q = url.split("range=").nth(1).unwrap();
            let (s, e) = q.split_once('-').unwrap();
            let (s, e): (u64, u64) = (s.parse().unwrap(), e.parse().unwrap());
            e - s + 1
        };
        for header in [None, Some("bytes=2097152-"), Some("bytes=30000000-")] {
            let p = plan(URL, URL, header).unwrap();
            assert_eq!(entity_len(p.url.as_str()), TOTAL); // stable entity
            let spec = p.range_header.strip_prefix("bytes=").unwrap();
            let (s, e) = spec.split_once('-').unwrap();
            let (s, e): (u64, u64) = (s.parse().unwrap(), e.parse().unwrap());
            assert!(e < TOTAL && s <= e && e - s < MAX_CHUNK);
            // The requested start appears exactly once (header only).
            if let Some(h) = header {
                let requested: u64 = h
                    .strip_prefix("bytes=")
                    .unwrap()
                    .split('-')
                    .next()
                    .unwrap()
                    .parse()
                    .unwrap();
                assert_eq!(s, requested);
            }
        }
        // The measured wrong shapes are unrepresentable: query start is
        // always 0 and the entity never shrinks to a chunk.
        assert!(!FIXED.contains("range=2097152"));
        assert_ne!(entity_len(FIXED), MAX_CHUNK);
    }

    #[test]
    fn repeated_on_before_with_fixed_variant_replans_idempotently() {
        let first = plan(URL, URL, Some("bytes=0-")).unwrap();
        assert_eq!(first.url.as_str(), FIXED);
        // Re-entry sees the fixed-query URL; same header -> identical plan.
        let again = plan(URL, FIXED, Some("bytes=0-")).unwrap();
        assert_eq!(again.url.as_str(), FIXED);
        assert_eq!(again.range_header, first.range_header);
        // Next sequential chunk: same fixed URI, advanced header.
        let next = plan(URL, FIXED, Some("bytes=2097152-")).unwrap();
        assert_eq!(next.url.as_str(), FIXED);
        assert_eq!(next.range_header, "bytes=2097152-4194303");
        assert_eq!(next.url.as_str().matches("&range=").count(), 1);
        // Arbitrary range variants are NOT admitted candidates anymore.
        assert_eq!(planned_err(URL, &format!("{URL}&range=2097152-4194303"), None),
                   Error::NotAdmitted);
        assert_eq!(planned_err(URL, &format!("{URL}&range=0-2097151"), None),
                   Error::NotAdmitted);
        assert_eq!(planned_err(URL, "https://evil.example/x?a=1", None), Error::NotAdmitted);
        assert_eq!(planned_err(URL, &format!("{URL}&x=1"), None), Error::NotAdmitted);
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
            assert_eq!(plan_old(Some(header)).unwrap_err(), expected, "{header}");
        }
        assert_eq!(plan_old(Some("bytes=1099511627776-")).unwrap_err(), Overflow);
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
        assert_eq!(ok.url.as_str(), format!("{v}?clen=5&sig=a%26range%3D1&range=0-4"));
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

    #[test]
    fn planned_url_is_exactly_one_trailing_param_and_redacted() {
        let (u, _) = planned(Some("bytes=0-")).unwrap();
        assert_eq!(u.len(), URL.len() + "&range=0-33554431".len());
        assert!(u.starts_with(URL));
        let (legacy, r) = plan_audio_range(URL, None).unwrap();
        assert_eq!(format!("{legacy:?}"), "PlannedUrl([redacted])");
        assert!(!format!("{legacy:?}").contains("googlevideo"));
        assert_eq!(r.header_value(), "bytes=0-2097151");
    }

    #[test]
    fn canonical_match_admits_only_exact_or_the_one_fixed_suffix() {
        use super::CanonicalMatch::*;
        assert_eq!(match_admitted_or_range(URL, URL), Some(Exact));
        assert!(admitted_matches(URL, URL));
        assert_eq!(match_admitted_or_range(URL, FIXED),
                   Some(Ranged(PlannedRange { start: 0, end: TOTAL - 1 })));
        assert!(admitted_matches(URL, FIXED));
        for bad in [
            "https://evil.example/videoplayback?clen=33554432".to_string(),
            format!("{URL}&range=0-2097151"),           // chunk-shaped query
            format!("{URL}&range=2097152-33554431"),    // seek-in-query
            format!("{URL}&range=0-33554430"),          // off-by-one end
            format!("{URL}&range=0-33554431&x=2"),      // extra param
            format!("{URL}&x=2&range=0-33554431"),      // suffix not trailing
            format!("{URL}&Range=0-33554431"),          // case
            format!("{URL}&range=00-33554431"),         // non-canonical
            format!("{URL}&range=0-33554431&range=0-33554431"), // duplicate
            format!("{URL}x"),
            String::new(),
        ] {
            assert_eq!(match_admitted_or_range(URL, &bad), None, "{bad}");
            assert!(!admitted_matches(URL, &bad), "{bad}");
        }
        // Original resources already sliced by metadata remain a no-op:
        // the eligibility probe must not turn them into a cancelled request.
        assert_eq!(content_length(&format!("{URL}&range=0-9")), None);
        assert_eq!(content_length("https://evil.example/videoplayback?clen=10"), None);
        // Variants require a strictly valid admitted WITH clen.
        let no_clen = "https://h.googlevideo.com/videoplayback?a=1";
        assert_eq!(match_admitted_or_range(no_clen, &format!("{no_clen}&range=0-1")), None);
        assert_eq!(match_admitted_or_range(no_clen, no_clen), Some(Exact)); // lookup-only
        // Overlong candidate (admitted at the bound + suffix) is rejected.
        let base = "https://h.googlevideo.com/videoplayback?clen=5&sig=";
        let long_admitted = format!("{base}{}", "a".repeat(16384 - base.len()));
        assert_eq!(long_admitted.len(), 16384);
        let long_candidate = format!("{long_admitted}&range=0-4");
        assert!(long_candidate.len() > 16384);
        assert_eq!(match_admitted_or_range(&long_admitted, &long_candidate), None);
        // ...and plan() refuses to build past the bound as well.
        assert_eq!(plan(&long_admitted, &long_admitted, None).err(), Some(Error::UrlUnsafe));
    }
}
