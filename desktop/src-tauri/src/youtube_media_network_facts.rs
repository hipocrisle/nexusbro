//! Bounded per-player media network facts: fixed numeric statuses, MIME
//! classes and a refusal counter for the three playback tracks. std-only by
//! contract - no CEF types, no URLs, no header values, no serde, no global
//! state and no strings retained anywhere. The owner places one `Facts`
//! inside the existing per-player grant mutex and feeds it from the resource
//! response/redirect/refusal handlers; this store never changes request
//! authority, URL policy, headers, timers or processes.

/// Playback track a network observation belongs to.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Track {
    Vp9,
    Av1,
    Audio,
}

/// MIME classes are a fixed numeric enum; the raw string is never kept.
/// 0 unknown, 1 webm, 2 mp4, 3 text/*, 4 any other well-formed type.
fn mime_class(mime: &str) -> u8 {
    let base = mime.split(';').next().unwrap_or("").trim();
    if base.is_empty() {
        return 0;
    }
    let lower = base.to_ascii_lowercase();
    match lower.as_str() {
        "video/webm" | "audio/webm" => 1,
        "video/mp4" | "audio/mp4" => 2,
        _ => {
            if lower.starts_with("text/") {
                3
            } else if lower.contains('/') {
                4
            } else {
                0
            }
        }
    }
}

const REFUSED_CAP: u32 = 10000;

/// Fixed-size numeric store: three HTTP statuses, three MIME classes, a
/// saturating refusal counter and the last refusal reason enum. `Copy`-sized,
/// allocation-free.
#[derive(Default, Clone, Debug)]
pub struct Facts {
    vp9_status: u16,
    av1_status: u16,
    audio_status: u16,
    vp9_mime: u8,
    av1_mime: u8,
    audio_mime: u8,
    refused: u32,
    last_refusal: u8,
}

/// Immutable numeric view for the fixed media_network snapshot field.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Snapshot {
    pub vp9_status: u16,
    pub av1_status: u16,
    pub audio_status: u16,
    pub vp9_mime: u8,
    pub av1_mime: u8,
    pub audio_mime: u8,
    pub refused: u32,
    pub last_refusal: u8,
}

impl Facts {
    /// Record one actual response or redirect status for a track. Only real
    /// HTTP status codes (100..=599) are accepted; anything else returns
    /// false and leaves the previous facts untouched.
    pub fn record_response(&mut self, track: Track, status: i32, mime: &str) -> bool {
        if !(100..=599).contains(&status) {
            return false;
        }
        let code = status as u16;
        let class = mime_class(mime);
        match track {
            Track::Vp9 => {
                self.vp9_status = code;
                self.vp9_mime = class;
            }
            Track::Av1 => {
                self.av1_status = code;
                self.av1_mime = class;
            }
            Track::Audio => {
                self.audio_status = code;
                self.audio_mime = class;
            }
        }
        true
    }

    /// Count one refused/cancelled media request with its fixed stage enum
    /// (1..=16, defined by the caller's privacy gate). An invalid reason
    /// (0 or >16) returns false and mutates nothing. The count saturates at
    /// the cap so a retry storm can never grow or wrap it; the last valid
    /// reason is kept even at the cap.
    pub fn record_refusal(&mut self, reason: u8) -> bool {
        if !(1..=16).contains(&reason) {
            return false;
        }
        self.refused = self.refused.saturating_add(1).min(REFUSED_CAP);
        self.last_refusal = reason;
        true
    }

    pub fn snapshot(&self) -> Snapshot {
        Snapshot {
            vp9_status: self.vp9_status,
            av1_status: self.av1_status,
            audio_status: self.audio_status,
            vp9_mime: self.vp9_mime,
            av1_mime: self.av1_mime,
            audio_mime: self.audio_mime,
            refused: self.refused,
            last_refusal: self.last_refusal,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn status_bounds_are_exact_and_rejects_never_mutate() {
        let mut facts = Facts::default();
        assert!(!facts.record_response(Track::Vp9, 99, "video/webm"));
        assert!(!facts.record_response(Track::Vp9, 600, "video/webm"));
        assert!(!facts.record_response(Track::Vp9, -1, "video/webm"));
        assert!(!facts.record_response(Track::Vp9, i32::MAX, "video/webm"));
        assert_eq!(facts.snapshot(), Snapshot::default());
        assert!(facts.record_response(Track::Vp9, 100, "video/webm"));
        assert!(facts.record_response(Track::Vp9, 599, "video/webm"));
        assert_eq!(facts.snapshot().vp9_status, 599);
        // A later out-of-range observation keeps the stored facts intact.
        assert!(!facts.record_response(Track::Vp9, 0, "text/html"));
        let snap = facts.snapshot();
        assert_eq!(snap.vp9_status, 599);
        assert_eq!(snap.vp9_mime, 1);
    }

    #[test]
    fn tracks_are_isolated() {
        let mut facts = Facts::default();
        assert!(facts.record_response(Track::Av1, 403, "video/mp4; codecs=av01"));
        let snap = facts.snapshot();
        assert_eq!((snap.av1_status, snap.av1_mime), (403, 2));
        assert_eq!((snap.vp9_status, snap.vp9_mime), (0, 0));
        assert_eq!((snap.audio_status, snap.audio_mime), (0, 0));
        assert!(facts.record_response(Track::Audio, 206, "audio/webm"));
        let snap = facts.snapshot();
        assert_eq!((snap.audio_status, snap.audio_mime), (206, 1));
        assert_eq!(snap.av1_status, 403);
    }

    #[test]
    fn redirect_status_is_kept_and_latest_response_wins() {
        let mut facts = Facts::default();
        assert!(facts.record_response(Track::Vp9, 302, ""));
        assert_eq!(facts.snapshot().vp9_status, 302);
        assert!(facts.record_response(Track::Vp9, 206, "video/webm"));
        let snap = facts.snapshot();
        assert_eq!(snap.vp9_status, 206);
        assert_eq!(snap.vp9_mime, 1);
    }

    #[test]
    fn refusal_counter_saturates_at_the_cap() {
        let mut facts = Facts::default();
        for _ in 0..(REFUSED_CAP + 25) {
            assert!(facts.record_refusal(5));
        }
        let snap = facts.snapshot();
        assert_eq!(snap.refused, REFUSED_CAP);
        assert_eq!(snap.last_refusal, 5);
        // Even at the cap a new valid reason is still recorded.
        assert!(facts.record_refusal(14));
        let snap = facts.snapshot();
        assert_eq!(snap.refused, REFUSED_CAP);
        assert_eq!(snap.last_refusal, 14);
    }

    #[test]
    fn invalid_refusal_reason_never_mutates() {
        let mut facts = Facts::default();
        assert!(facts.record_refusal(3));
        assert!(!facts.record_refusal(0));
        assert!(!facts.record_refusal(17));
        assert!(!facts.record_refusal(u8::MAX));
        let snap = facts.snapshot();
        assert_eq!(snap.refused, 1);
        assert_eq!(snap.last_refusal, 3);
        assert!(facts.record_refusal(16));
        assert_eq!(facts.snapshot().last_refusal, 16);
        assert_eq!(facts.snapshot().refused, 2);
    }

    #[test]
    fn mime_classes_are_fixed_and_case_insensitive() {
        let mut facts = Facts::default();
        let cases = [
            ("video/webm;codecs=vp9", 1u8),
            ("VIDEO/WEBM", 1),
            ("audio/webm", 1),
            ("Video/MP4 ; charset=binary", 2),
            ("text/html", 3),
            ("TEXT/PLAIN", 3),
            ("application/octet-stream", 4),
            ("", 0),
            ("   ", 0),
            ("not-a-mime", 0),
        ];
        for (index, (mime, expected)) in cases.iter().enumerate() {
            let track = [Track::Vp9, Track::Av1, Track::Audio][index % 3];
            assert!(facts.record_response(track, 200, mime));
            let snap = facts.snapshot();
            let stored = match track {
                Track::Vp9 => snap.vp9_mime,
                Track::Av1 => snap.av1_mime,
                Track::Audio => snap.audio_mime,
            };
            assert_eq!(stored, *expected, "mime case {index}");
        }
    }

    #[test]
    fn store_is_fixed_size_with_no_room_for_raw_data() {
        assert!(std::mem::size_of::<Facts>() <= 24);
        assert!(std::mem::size_of::<Snapshot>() <= 24);
        let facts = Facts::default();
        let _copy = facts.clone();
        let snap: Snapshot = facts.snapshot();
        let Snapshot { vp9_status, av1_status, audio_status, vp9_mime,
                       av1_mime, audio_mime, refused, last_refusal } = snap;
        let total: u64 = u64::from(vp9_status) + u64::from(av1_status)
            + u64::from(audio_status) + u64::from(vp9_mime)
            + u64::from(av1_mime) + u64::from(audio_mime) + u64::from(refused)
            + u64::from(last_refusal);
        assert_eq!(total, 0);
    }
}
