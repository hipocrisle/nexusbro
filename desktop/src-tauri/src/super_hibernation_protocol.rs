//! Private parent/CEF hibernation frames. Never persisted as ordinary session/UI.
use crate::super_cookie_escrow::{Scope, Sealed};
use serde::{Deserialize, Serialize};
use zeroize::Zeroize;

#[derive(Clone, Serialize, Deserialize)]
#[serde(transparent)]
pub struct WireKey(String);
impl std::fmt::Debug for WireKey {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("WireKey([redacted])")
    }
}
impl Drop for WireKey {
    fn drop(&mut self) {
        self.0.zeroize();
    }
}
impl WireKey {
    pub fn new(value: String) -> Self {
        Self(value)
    }
    pub fn expose(&self) -> &str {
        &self.0
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Prepare {
    pub scope: Scope,
    pub revision: u64,
    pub key: WireKey,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Token {
    pub generation: u64,
    pub attempt: u64,
    pub revision: u64,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scroll {
    pub id: u64,
    pub route_generation: u64,
    pub x: f64,
    pub y: f64,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Snapshot {
    pub token: Token,
    pub scope: Scope,
    pub sealed: Sealed,
    pub session: crate::sessiya::Sessiya,
    pub scroll: Vec<Scroll>,
}
impl std::fmt::Debug for Snapshot {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Snapshot([redacted])")
    }
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Restore {
    pub key: WireKey,
    pub snapshot: Snapshot,
}
impl std::fmt::Debug for Restore {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Restore([redacted])")
    }
}
#[derive(Serialize, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum Frame {
    Prepared { snapshot: Snapshot },
    FinalSnapshot { snapshot: Snapshot },
    Refused { token: Token, reason: String },
    AbortAck { token: Token },
    ShutdownAck { token: Token },
    Restored { generation: u64 },
    RestoreRefused { generation: u64 },
}

// An authenticated, non-JSON tag. Never treat a profile that was not opened
// as an empty list of cookies to import into an existing on-disk profile.
const UNOPENED: &[u8] = b"NexusBro:unopened-profile:v1";

pub(crate) enum Payload {
    Unopened,
    Cookies(crate::super_cookie_escrow::CookieSnapshot),
}

pub(crate) fn fully_deferred(session: &crate::sessiya::Sessiya) -> bool {
    let rows = &session.vkladki;
    !rows.is_empty()
        && rows.len() <= 4096
        && rows.iter().any(|t| t.id == session.aktivnaya)
        && session.zakrytye.iter().all(|t| !t.privatnaya)
        && rows.iter().all(|t| {
            t.otlozhena
                && t.browser_id == 0
                && !t.privatnaya
                && !t.zakreplena
                && !t.zagruzka
                && !t.memory_pending
                && !t.route_pending
                && t.route_error.is_none()
                && matches!(t.route, crate::tab_routes::RouteChoice::Inherit)
                && !t.nazad
                && !t.vpered
                && !t.zvuk
        })
}

impl Snapshot {
    pub(crate) fn unopened(
        request: &Prepare,
        key: &crate::super_cookie_escrow::EphemeralKey,
        session: &crate::sessiya::Sessiya,
    ) -> Result<Self, String> {
        if !fully_deferred(session) {
            return Err("Not a deferred session".into());
        }
        Ok(Self {
            token: Token {
                generation: request.scope.generation,
                attempt: request.scope.attempt,
                revision: request.revision,
            },
            scope: request.scope.clone(),
            sealed: crate::super_cookie_escrow::seal(&request.scope, key, UNOPENED)?,
            session: session.clone(),
            scroll: Vec::new(),
        })
    }

    pub(crate) fn payload(
        &self,
        key: &crate::super_cookie_escrow::EphemeralKey,
    ) -> Result<Payload, String> {
        let clear = crate::super_cookie_escrow::open(&self.scope, key, &self.sealed)?;
        if clear.as_slice() == UNOPENED {
            if !self.scroll.is_empty() || !fully_deferred(&self.session) {
                return Err("Unexpected state in deferred session".into());
            }
            return Ok(Payload::Unopened);
        }
        crate::super_cookie_escrow::CookieSnapshot::from_cdp_result(&clear).map(Payload::Cookies)
    }
}
