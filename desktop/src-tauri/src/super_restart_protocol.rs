//! Private, memory-only cookie custody during a single Super engine restart.
use crate::{
    app_shutdown_protocol::Request,
    super_cookie_escrow::{Scope, Sealed},
    super_hibernation_protocol::WireKey,
};
use serde::{Deserialize, Serialize};
pub const MAX_CONTEXTS: usize = 256;
pub const MAX_TOTAL_BYTES: usize = 8 * 1024 * 1024;
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Prepare {
    pub request: Request,
    pub key: WireKey,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ContextSnapshot {
    pub scope: Scope,
    pub sealed: Sealed,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Snapshot {
    pub request: Request,
    pub contexts: Vec<ContextSnapshot>,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Restore {
    pub generation: u64,
    pub key: WireKey,
    pub snapshot: Snapshot,
}
impl Snapshot {
    pub fn valid_for(&self, request: &Request, profile: &str) -> bool {
        if !request.valid() || self.request != *request || self.contexts.len() > MAX_CONTEXTS {
            return false;
        }
        let mut seen = std::collections::HashSet::new();
        self.contexts.iter().all(|c| {
            c.scope.profile_key == profile
                && c.scope.generation == request.engine
                && c.scope.attempt == 1
                && c.scope.context_key.len() == 64
                && c.scope
                    .context_key
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
                && seen.insert(&c.scope.context_key)
        })
    }
}
macro_rules! redacted{($($t:ty),*)=>{$(impl std::fmt::Debug for $t{fn fmt(&self,f:&mut std::fmt::Formatter<'_>)->std::fmt::Result{f.write_str("RestartCookieFrame([redacted])")}})*};}
redacted!(Prepare, ContextSnapshot, Snapshot, Restore);
#[cfg(test)]
mod tests {
    use super::*;
    fn req() -> Request {
        Request {
            nonce: "ab".repeat(16),
            engine: 7,
        }
    }
    #[test]
    fn empty_private_export_is_bound_to_exact_engine() {
        let mut s = Snapshot {
            request: req(),
            contexts: vec![],
        };
        assert!(s.valid_for(&req(), &"cd".repeat(32)));
        s.request.engine = 8;
        assert!(!s.valid_for(&req(), &"cd".repeat(32)));
    }
    #[test]
    fn reject_cross_profile_duplicate_and_unknown_fields() {
        let profile = "cd".repeat(32);
        let context = || ContextSnapshot {
            scope: Scope {
                profile_key: profile.clone(),
                context_key: "ef".repeat(32),
                generation: 7,
                attempt: 1,
            },
            sealed: Sealed {
                version: 1,
                nonce: "redacted".into(),
                ciphertext: "redacted".into(),
            },
        };
        let mut s = Snapshot {
            request: req(),
            contexts: vec![context()],
        };
        assert!(s.valid_for(&req(), &profile));
        assert!(!s.valid_for(&req(), &"aa".repeat(32)));
        s.contexts.push(context());
        assert!(!s.valid_for(&req(), &profile));
        assert!(!format!("{s:?}").contains("redacted\""));
        assert!(serde_json::from_str::<Prepare>(r#"{"request":{"nonce":"abababababababababababababababab","engine":7},"key":"x","extra":1}"#).is_err());
    }
}
