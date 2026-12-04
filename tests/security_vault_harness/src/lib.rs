//! Run on GitHub runners, never compile Rust on the DE-1 transit machine.
//! cargo test --manifest-path tests/security_vault_harness/Cargo.toml
#[path = "../../../desktop/src-tauri/src/secure_vault.rs"]
mod secure_vault;

#[path = "../../../desktop/src-tauri/src/cef_events.rs"]
mod cef_events;

#[path = "../../../desktop/src-tauri/src/memory_guard.rs"]
mod memory_guard;

#[path = "../../../desktop/src-tauri/src/sync_receipts.rs"]
mod sync_receipts;

#[path = "../../../desktop/src-tauri/src/site_info_protocol.rs"]
mod site_info_protocol;

#[path = "../../../desktop/src-tauri/src/timezone_protocol.rs"]
mod timezone_protocol;

#[path = "../../../desktop/src-tauri/src/timezone_targets.rs"]
mod timezone_targets;

#[path = "../../../desktop/src-tauri/src/app_shutdown_protocol.rs"]
mod app_shutdown_protocol;
#[path = "../../../desktop/src-tauri/src/super_cookie_escrow.rs"]
mod super_cookie_escrow;
#[path = "../../../desktop/src-tauri/src/super_hibernation_protocol.rs"]
mod super_hibernation_protocol;
#[path = "../../../desktop/src-tauri/src/super_restart_protocol.rs"]
mod super_restart_protocol;
#[path = "../../../desktop/src-tauri/src/tab_routes.rs"]
mod tab_routes;
#[path = "../../../desktop/src-tauri/src/sessiya.rs"]
mod sessiya;
mod password_cef {#[derive(Clone,Debug,serde::Serialize,serde::Deserialize)]pub struct Secret(String);}
mod privatnost {pub fn eto_id(id:&str)->bool{id.starts_with("pvt-")}}
