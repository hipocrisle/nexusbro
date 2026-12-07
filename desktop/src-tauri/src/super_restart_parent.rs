//! Parent-only sealed cookie custody for a targeted Super restart.
//! This registry never owns, kills, or releases a ProcessOwner/profile lease.
//! Its status proves the cookie snapshot + shutdown ACK only; callers MUST
//! independently prove complete native tree exit before replacing the engine.
use crate::{
    app_shutdown_protocol::Request,
    super_cookie_escrow::{self, CookieSnapshot, EphemeralKey},
    super_hibernation_protocol::WireKey,
    super_restart_protocol::{Prepare, Snapshot, MAX_CONTEXTS, MAX_TOTAL_BYTES},
};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    sync::{Mutex, OnceLock},
};
use tauri::Manager;
use zeroize::Zeroizing;

const MAX_ENTRIES: usize = 1024;
const MAX_CUSTODY_BYTES: usize = 64 * 1024 * 1024;
// Leave room for the Restore wrapper/key/generation without admitting a frame
// which cannot subsequently fit the same bounded native command pipe.
const RESTORE_OVERHEAD: usize = 1024;
type Key = (String, u64);
struct Entry {
    request: Request,
    key: EphemeralKey,
    snapshot: Option<Snapshot>,
    bytes: usize,
    snapshot_hash: Option<[u8; 32]>,
    acked: bool,
    failure: Option<&'static str>,
    restoring_generation: Option<u64>,
    restored: bool,
}
#[derive(Default)]
struct Registry {
    entries: BTreeMap<Key, Entry>,
}
fn registry() -> &'static Mutex<Registry> {
    static REGISTRY: OnceLock<Mutex<Registry>> = OnceLock::new();
    REGISTRY.get_or_init(|| Mutex::new(Registry::default()))
}
fn profile(id: &str) -> String {
    format!("{:x}", Sha256::digest(id.as_bytes()))
}

/// Private Supers can restart too, but their snapshots must contain no contexts.
pub(crate) fn begin(id: &str, engine: u64) -> Result<Prepare, &'static str> {
    if id.is_empty() || id.len() > 256 {
        return Err("restart_profile_invalid");
    }
    let mut state = registry()
        .lock()
        .map_err(|_| "restart_registry_unavailable")?;
    if crate::app_shutdown_parent::is_draining() {
        return Err("restart_app_draining");
    }
    // A restore receipt may arrive after its UI waiter timed out. A later
    // edit of that now-current generation starts a fresh transaction rather
    // than being blocked forever by obsolete secret custody.
    let completed = state.entries.iter().find_map(|(key, entry)| {
        (key.0 == id && entry.restored && entry.restoring_generation == Some(engine))
            .then(|| key.clone())
    });
    if let Some(key) = completed {
        state.entries.remove(&key);
    }
    if let Some(entry) = state.entries.get_mut(&(id.into(), engine)) {
        // An explicit retry resumes the exact transaction, retaining its key,
        // accepted snapshot and ACK. Never send a conflicting fresh nonce.
        entry.failure = None;
        return Ok(Prepare {
            request: entry.request.clone(),
            key: WireKey::new(entry.key.wire_base64().to_string()),
        });
    }
    if state.entries.keys().any(|(owner, _)| owner == id) {
        return Err("restart_already_pending");
    }
    if state.entries.len() >= MAX_ENTRIES {
        return Err("restart_registry_full");
    }
    let request = Request::fresh(engine)?;
    let key = EphemeralKey::generate().map_err(|_| "restart_key_unavailable")?;
    let prepare = Prepare {
        request: request.clone(),
        key: WireKey::new(key.wire_base64().to_string()),
    };
    state.entries.insert(
        (id.into(), engine),
        Entry {
            request,
            key,
            snapshot: None,
            bytes: 0,
            snapshot_hash: None,
            acked: false,
            failure: None,
            restoring_generation: None,
            restored: false,
        },
    );
    Ok(prepare)
}
/// Only the caller's FIRST failed try_send can prove this transaction was never
/// delivered. Never call for a retry: an unacknowledged child may already hold it.
pub(crate) fn cancel_unsent(id: &str, engine: u64) -> bool {
    let Ok(mut state) = registry().lock() else {
        return false;
    };
    let key = (id.into(), engine);
    if state.entries.get(&key).is_some_and(|entry| {
        entry.snapshot.is_none() && !entry.acked && entry.restoring_generation.is_none()
    }) {
        state.entries.remove(&key);
        true
    } else {
        false
    }
}
/// Only an exact authenticated child receipt after live-page recovery can
/// release the settings busy gate; custody-bearing transactions stay pinned.
pub(crate) fn finish_aborted(id: &str, engine: u64) -> bool {
    let Ok(mut state)=registry().lock() else{return false;};
    let key=(id.into(),engine);
    if state.entries.get(&key).is_some_and(|e|e.failure==Some("restart_cookie_export_aborted")&&e.snapshot.is_none()&&!e.acked&&e.restoring_generation.is_none()) {
        state.entries.remove(&key);true
    }else{false}
}
pub(crate) fn request(id: &str, engine: u64) -> Option<Request> {
    registry()
        .lock()
        .ok()?
        .entries
        .get(&(id.into(), engine))
        .map(|entry| entry.request.clone())
}
pub(crate) fn acknowledged(id: &str, engine: u64) -> bool {
    registry()
        .lock()
        .ok()
        .and_then(|state| {
            state
                .entries
                .get(&(id.into(), engine))
                .map(|entry| entry.acked)
        })
        .unwrap_or(false)
}
/// Never interpret this as native process-group exit evidence.
pub(crate) fn status(id: &str, engine: u64) -> Result<bool, &'static str> {
    let state = registry()
        .lock()
        .map_err(|_| "restart_registry_unavailable")?;
    let entry = state
        .entries
        .get(&(id.into(), engine))
        .ok_or("restart_request_missing")?;
    if let Some(reason) = entry.failure {
        return Err(reason);
    }
    Ok(entry.snapshot.is_some() && entry.acked)
}
fn profile_privacy(app: &tauri::AppHandle, id: &str, engine: u64) -> Option<bool> {
    let state = app.state::<crate::Sostoyanie>();
    let map = state.vkladki.lock().ok()?;
    let current = map.get(id).filter(|v| v.zapusk_id == engine)?;
    Some(current.nastrojki.privatnaya || crate::privatnost::eto_id(id))
}
fn privacy_valid(snapshot: &Snapshot, private: bool) -> bool {
    !private || snapshot.contexts.is_empty()
}
fn bounded_request(value: &serde_json::Value) -> Option<Request> {
    let object = value.as_object()?;
    if object.len() != 2 {
        return None;
    }
    let nonce = object.get("nonce")?.as_str()?;
    if nonce.len() != 32 || !nonce.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return None;
    }
    let request = Request {
        nonce: nonce.into(),
        engine: object.get("engine")?.as_u64()?,
    };
    request.valid().then_some(request)
}
fn authenticated(snapshot: &Snapshot, key: &EphemeralKey) -> bool {
    snapshot.contexts.iter().all(|context| {
        let Ok(clear) = super_cookie_escrow::open(&context.scope, key, &context.sealed) else {
            return false;
        };
        CookieSnapshot::from_cdp_result(&clear).is_ok()
    })
}
fn bounded_snapshot(data: &serde_json::Value) -> Option<(Snapshot, usize, [u8; 32])> {
    let outer = data.as_object()?;
    if outer.len() != 2 {
        return None;
    }
    let snapshot = outer.get("snapshot")?;
    if snapshot.as_object()?.len() != 2 {
        return None;
    }
    bounded_request(snapshot.get("request")?)?;
    let contexts = snapshot.get("contexts")?.as_array()?;
    if contexts.len() > MAX_CONTEXTS {
        return None;
    }
    let mut total = 0usize;
    for context in contexts {
        if context.as_object()?.len() != 2 {
            return None;
        }
        let scope = context.get("scope")?.as_object()?;
        if scope.len() != 4 {
            return None;
        }
        for field in ["profile_key", "context_key"] {
            let text = scope.get(field)?.as_str()?;
            if text.len() != 64
                || !text
                    .bytes()
                    .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
            {
                return None;
            }
        }
        scope.get("generation")?.as_u64()?;
        scope.get("attempt")?.as_u64()?;
        let sealed = context.get("sealed")?;
        if sealed.as_object()?.len() != 3 || sealed.get("version")?.as_u64()? != 1 {
            return None;
        }
        let nonce = sealed.get("nonce")?.as_str()?;
        let ciphertext = sealed.get("ciphertext")?.as_str()?;
        if nonce.len() != 32 || ciphertext.len() > MAX_TOTAL_BYTES {
            return None;
        }
        total = total.checked_add(ciphertext.len())?;
        if total > MAX_TOTAL_BYTES - RESTORE_OVERHEAD {
            return None;
        }
    }
    let bytes = serde_json::to_vec(snapshot).ok()?;
    if bytes.len() > MAX_TOTAL_BYTES - RESTORE_OVERHEAD {
        return None;
    }
    let size = bytes.len();
    serde_json::from_slice(&bytes)
        .ok()
        .map(|snapshot| (snapshot, size, Sha256::digest(&bytes).into()))
}
fn snapshot_ack(app: &tauri::AppHandle, id: &str, engine: u64, request: Request) {
    let state = app.state::<crate::Sostoyanie>();
    let channel = state.vkladki.lock().ok().and_then(|map| {
        map.get(id)
            .filter(|v| v.zapusk_id == engine)
            .and_then(|v| v.kanal.clone())
    });
    if let Some(channel) = channel {
        let _ = channel.try_send(crate::sessiya::Komanda::SuperRestartAck { request });
    }
}
/// Handle private pipe markers BEFORE forwarding native data to any webview.
/// Shutdown ACKs deliberately remain visible to the whole-app coordinator too.
pub(crate) fn receive(
    app: &tauri::AppHandle,
    id: &str,
    engine: u64,
    data: &serde_json::Value,
) -> bool {
    let marker = data
        .get("tip")
        .and_then(|value| value.as_str())
        .unwrap_or("");
    if marker == crate::app_shutdown_protocol::ACK_TIP {
        if profile_privacy(app, id, engine).is_some() {
            if let Some(ack) = crate::app_shutdown_parent::parse_ack(data) {
                if let Ok(mut state) = registry().lock() {
                    if let Some(entry) = state.entries.get_mut(&(id.into(), engine)) {
                        if ack.matches(&entry.request) {
                            entry.acked = true;
                        }
                    }
                }
            }
        }
        return false;
    }
    if !matches!(
        marker,
        "super-restart-snapshot" | "super-restart-refused" | "super-restart-restored"
    ) {
        return false;
    }
    let Some(private) = profile_privacy(app, id, engine) else {
        return true;
    };
    if marker == "super-restart-restored" {
        if data.as_object().is_some_and(|object| object.len() == 2)
            && data.get("engine").and_then(|value| value.as_u64()) == Some(engine)
        {
            if let Ok(mut state) = registry().lock() {
                if let Some(entry) = state.entries.iter_mut().find_map(|((owner, _), entry)| {
                    (owner == id && entry.restoring_generation == Some(engine)).then_some(entry)
                }) {
                    entry.restored = true;
                }
            }
        }
        return true;
    }
    if marker == "super-restart-refused" {
        let valid_shape = data.as_object().is_some_and(|object| object.len() == 3)
            && data
                .get("reason")
                .and_then(|value| value.as_str())
                .is_some_and(|reason| reason.len() <= 128);
        if valid_shape {
            let request = data
                .get("request")
                .and_then(|request| bounded_request(request));
            if let Ok(mut state) = registry().lock() {
                if let Some(entry) = state.entries.get_mut(&(id.into(), engine)) {
                    if request.as_ref() == Some(&entry.request) {
                        let aborted = data.get("reason").and_then(|v|v.as_str())==Some("cookie_capture_aborted")
                            && entry.snapshot.is_none() && !entry.acked && entry.restoring_generation.is_none();
                        entry.failure = Some(if aborted {"restart_cookie_export_aborted"} else {"restart_cookie_export_refused"});
                    }
                }
            }
        }
        return true;
    }
    let Some((snapshot, bytes, digest)) = bounded_snapshot(data) else {
        return true;
    };
    if !privacy_valid(&snapshot, private) {
        return true;
    }
    let accepted = {
        let Ok(mut state) = registry().lock() else {
            return true;
        };
        let used = state
            .entries
            .values()
            .map(|entry| entry.bytes)
            .sum::<usize>();
        let Some(entry) = state.entries.get_mut(&(id.into(), engine)) else {
            return true;
        };
        if entry.failure.is_some() || !snapshot.valid_for(&entry.request, &profile(id)) {
            return true;
        }
        if entry.snapshot.is_none() {
            if used
                .checked_add(bytes)
                .is_none_or(|total| total > MAX_CUSTODY_BYTES)
            {
                entry.failure = Some("restart_cookie_custody_full");
                return true;
            }
            // Authenticate each context before acknowledging custody. Clear
            // bytes are temporary Zeroizing allocations, never saved or logged.
            if !authenticated(&snapshot, &entry.key) {
                return true;
            }
            entry.bytes = bytes;
            entry.snapshot_hash = Some(digest);
            entry.snapshot = Some(snapshot);
        } else if entry.snapshot_hash != Some(digest) {
            // A retry can only acknowledge the snapshot actually in custody.
            return true;
        }
        entry.request.clone()
    };
    // Duplicate valid snapshots retry the same ACK; no fresh nonce or key.
    snapshot_ack(app, id, engine, accepted);
    true
}

/// Caller must already hold positive native-tree exit evidence for the old
/// generation. Cookie AAD remains bound to that OLD generation inside Snapshot.
pub(crate) fn restore_wire(
    id: &str,
    generation: u64,
) -> Result<Option<Zeroizing<Vec<u8>>>, &'static str> {
    let mut state = registry()
        .lock()
        .map_err(|_| "restart_registry_unavailable")?;
    let Some(key) = state.entries.keys().find(|(owner, _)| owner == id).cloned() else {
        return Ok(None);
    };
    if state.entries.get(&key).is_some_and(|entry| entry.restored) {
        // Cookies may have changed in the restored live runtime already.
        // Never replay its older snapshot merely because finish() was missed.
        state.entries.remove(&key);
        return Ok(None);
    }
    let entry = state
        .entries
        .get_mut(&key)
        .ok_or("restart_request_missing")?;
    if generation == 0 || generation == entry.request.engine {
        return Err("restart_restore_generation_invalid");
    }
    if entry.failure.is_some() || !entry.acked {
        return Err("restart_snapshot_not_ready");
    }
    let snapshot = entry
        .snapshot
        .as_ref()
        .ok_or("restart_snapshot_not_ready")?;
    #[derive(Serialize)]
    struct RestoreWire<'a> {
        generation: u64,
        key: WireKey,
        snapshot: &'a Snapshot,
    }
    let mut wire = Zeroizing::new(
        serde_json::to_vec(&RestoreWire {
            generation,
            key: WireKey::new(entry.key.wire_base64().to_string()),
            snapshot,
        })
        .map_err(|_| "restart_restore_encoding_failed")?,
    );
    wire.push(b'\n');
    if wire.len() > MAX_TOTAL_BYTES {
        return Err("restart_restore_too_large");
    }
    entry.restoring_generation = Some(generation);
    entry.restored = false;
    Ok(Some(wire))
}
pub(crate) fn is_restored(id: &str, generation: u64) -> bool {
    registry().lock().ok().is_some_and(|state| {
        state.entries.iter().any(|((owner, _), entry)| {
            owner == id && entry.restoring_generation == Some(generation) && entry.restored
        })
    })
}
/// Never retire cookie custody on a timer, EOF, window appearance, or failed
/// startup. A new generation must explicitly confirm its restore completed.
pub(crate) fn finish(id: &str, engine: u64) -> bool {
    let Ok(mut state) = registry().lock() else {
        return false;
    };
    let key = (id.into(), engine);
    if state
        .entries
        .get(&key)
        .is_some_and(|entry| entry.restored && entry.restoring_generation.is_some())
    {
        state.entries.remove(&key);
        true
    } else {
        false
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{super_cookie_escrow::Scope, super_restart_protocol::ContextSnapshot};
    fn context(key: &EphemeralKey, id: &str, engine: u64, clear: &[u8]) -> ContextSnapshot {
        let scope = Scope {
            profile_key: profile(id),
            context_key: "ab".repeat(32),
            generation: engine,
            attempt: 1,
        };
        let sealed = super_cookie_escrow::seal(&scope, key, clear).unwrap();
        ContextSnapshot { scope, sealed }
    }
    #[test]
    fn authentication_requires_both_aead_and_canonical_cookie_schema() {
        let key = EphemeralKey::generate().unwrap();
        let request = Request::fresh(7).unwrap();
        let good = Snapshot {
            request: request.clone(),
            contexts: vec![context(&key, "fixture", 7, br#"{"cookies":[]}"#)],
        };
        assert!(good.valid_for(&request, &profile("fixture")));
        assert!(authenticated(&good, &key));
        assert!(!privacy_valid(&good, true));
        assert!(privacy_valid(&good, false));
        assert!(privacy_valid(
            &Snapshot {
                request: request.clone(),
                contexts: vec![]
            },
            true
        ));
        assert!(!authenticated(&good, &EphemeralKey::generate().unwrap()));
        assert!(!good.valid_for(&Request::fresh(8).unwrap(), &profile("fixture")));
        assert!(!good.valid_for(&request, &profile("another-fixture")));
        let bad = Snapshot {
            request,
            contexts: vec![context(
                &key,
                "fixture",
                7,
                br#"{"cookies":[],"unknown":true}"#,
            )],
        };
        assert!(!authenticated(&bad, &key));
    }
    #[test]
    fn oversized_nonce_unknown_fields_and_context_count_are_rejected_before_clone() {
        let request = Request::fresh(7).unwrap();
        let mut frame = serde_json::json!({"tip":"super-restart-snapshot","snapshot":{"request":request,"contexts":[]}});
        assert!(bounded_snapshot(&frame).is_some());
        frame["snapshot"]["request"]["nonce"] = "a".repeat(65536).into();
        assert!(bounded_snapshot(&frame).is_none());
        frame["snapshot"]["request"] = serde_json::to_value(Request::fresh(7).unwrap()).unwrap();
        frame["snapshot"]["contexts"] =
            serde_json::json!(vec![serde_json::Value::Null; MAX_CONTEXTS + 1]);
        assert!(bounded_snapshot(&frame).is_none());
        frame["snapshot"]["contexts"] = serde_json::json!([]);
        frame["unexpected"] = true.into();
        assert!(bounded_snapshot(&frame).is_none());
    }
    #[test]
    fn only_a_first_unsent_transaction_can_be_cancelled() {
        let id = "restart-parent-unsent-fixture";
        let engine = 7002;
        begin(id, engine).unwrap();
        assert!(cancel_unsent(id, engine));
        assert!(request(id, engine).is_none());
        begin(id, engine).unwrap();
        registry()
            .lock()
            .unwrap()
            .entries
            .get_mut(&(id.into(), engine))
            .unwrap()
            .acked = true;
        assert!(!cancel_unsent(id, engine));
        registry()
            .lock()
            .unwrap()
            .entries
            .remove(&(id.into(), engine));
        begin(id, engine).unwrap();
        registry()
            .lock()
            .unwrap()
            .entries
            .get_mut(&(id.into(), engine))
            .unwrap()
            .restoring_generation = Some(engine + 1);
        assert!(!cancel_unsent(id, engine));
        registry()
            .lock()
            .unwrap()
            .entries
            .remove(&(id.into(), engine));
    }
    #[test]
    fn late_restored_receipt_never_replays_old_cookies_or_blocks_the_next_edit() {
        fn completed_fixture(id: &str, old: u64) -> Request {
            let prepare = begin(id, old).unwrap();
            {
                let mut state = registry().lock().unwrap();
                let entry = state.entries.get_mut(&(id.into(), old)).unwrap();
                entry.snapshot = Some(Snapshot {
                    request: entry.request.clone(),
                    contexts: vec![context(&entry.key, id, old, br#"{"cookies":[]}"#)],
                });
                entry.acked = true;
            }
            assert!(restore_wire(id, old + 1).unwrap().is_some());
            registry()
                .lock()
                .unwrap()
                .entries
                .get_mut(&(id.into(), old))
                .unwrap()
                .restored = true;
            assert!(is_restored(id, old + 1));
            prepare.request
        }
        let id = "restart-parent-late-wire-fixture";
        completed_fixture(id, 7100);
        assert!(
            restore_wire(id, 7102).unwrap().is_none(),
            "A late restore receipt forbids replay into any newer engine"
        );
        assert!(request(id, 7100).is_none());
        assert!(begin(id, 7102).is_ok());
        assert!(cancel_unsent(id, 7102));
        let id = "restart-parent-late-edit-fixture";
        let old = completed_fixture(id, 7200);
        let next = begin(id, 7201).unwrap();
        assert_eq!(next.request.engine, 7201);
        assert!(next.request != old);
        assert!(request(id, 7200).is_none());
        assert!(cancel_unsent(id, 7201));
    }
    #[test]
    fn explicit_retry_reuses_nonce_and_key_and_custody_requires_restored_receipt() {
        let id = "restart-parent-registry-fixture";
        let engine = 7001;
        let first = begin(id, engine).unwrap();
        {
            let mut state = registry().lock().unwrap();
            let entry = state.entries.get_mut(&(id.into(), engine)).unwrap();
            let snapshot = Snapshot {
                request: entry.request.clone(),
                contexts: vec![context(&entry.key, id, engine, br#"{"cookies":[]}"#)],
            };
            assert!(authenticated(&snapshot, &entry.key));
            entry.bytes = serde_json::to_vec(&snapshot).unwrap().len();
            entry.snapshot = Some(snapshot);
            entry.acked = true;
            entry.failure = Some("restart_cookie_export_refused");
        }
        assert!(
            !cancel_unsent(id, engine),
            "Accepted cookie custody must survive cancellation"
        );
        assert!(status(id, engine).is_err());
        let retry = begin(id, engine).unwrap();
        assert!(retry.request == first.request);
        assert!(retry.key.expose() == first.key.expose());
        assert!(status(id, engine).unwrap());
        assert!(begin(id, engine + 1).is_err());
        assert!(!finish(id, engine));
        let wire = restore_wire(id, engine + 1).unwrap().unwrap();
        assert!(wire.ends_with(b"\n"));
        let decoded: crate::super_restart_protocol::Restore =
            serde_json::from_slice(&wire).unwrap();
        assert_eq!(decoded.generation, engine + 1);
        assert!(decoded.snapshot.request == first.request);
        assert!(decoded.key.expose() == first.key.expose());
        assert!(!is_restored(id, engine + 1));
        assert!(!finish(id, engine));
        registry()
            .lock()
            .unwrap()
            .entries
            .get_mut(&(id.into(), engine))
            .unwrap()
            .restored = true;
        assert!(is_restored(id, engine + 1));
        assert!(finish(id, engine));
        assert!(request(id, engine).is_none());
    }
    #[test]
    fn live_recovery_receipt_releases_only_pre_custody_transaction() {
        let id="settings-abort-recovery";let engine=88001;
        begin(id,engine).unwrap();
        assert!(!finish_aborted(id,engine));
        {let mut r=registry().lock().unwrap();r.entries.get_mut(&(id.into(),engine)).unwrap().failure=Some("restart_cookie_export_aborted");}
        assert!(finish_aborted(id,engine));assert!(request(id,engine).is_none());
        begin(id,engine).unwrap();
        {let mut r=registry().lock().unwrap();let e=r.entries.get_mut(&(id.into(),engine)).unwrap();e.failure=Some("restart_cookie_export_aborted");e.acked=true;}
        assert!(!finish_aborted(id,engine));
        registry().lock().unwrap().entries.remove(&(id.into(),engine));
    }

}
