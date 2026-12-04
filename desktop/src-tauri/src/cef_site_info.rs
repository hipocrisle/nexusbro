//! Snapshot from the exact visible CEF main-frame navigation, on its UI thread.
//! No separate TLS connection, certificate validation change, or disk cache.
use cef::*;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use crate::site_info_protocol as protocol;

fn text(value: String) -> String { value.chars().take(2048).collect() }
fn binary(value: Option<BinaryValue>, limit: usize) -> Option<Vec<u8>> {
    let value=value?;
    let size=value.size();
    if size==0 || size>limit { return None; }
    let mut bytes=vec![0;size];
    (value.data(Some(&mut bytes),0)==size).then_some(bytes)
}
fn hex(bytes: &[u8]) -> String { bytes.iter().map(|b|format!("{b:02X}")).collect::<Vec<_>>().join(":") }
fn certificate(cert: X509Certificate) -> Value {
    let subject=cert.subject();let issuer=cert.issuer();
    let mut names=CefStringList::new();
    if let Some(issuer)=issuer.as_ref(){issuer.organization_names(Some(&mut names));}
    let organizations=names.into_iter().take(16).map(|s|text(s.to_string())).collect::<Vec<_>>();
    json!({
        "subject_cn":subject.as_ref().map(|s|text(CefString::from(&s.common_name()).to_string())),
        "subject":subject.map(|s|text(CefString::from(&s.display_name()).to_string())),
        "issuer_cn":issuer.as_ref().map(|s|text(CefString::from(&s.common_name()).to_string())),
        "issuer":issuer.map(|s|text(CefString::from(&s.display_name()).to_string())),
        "issuer_org":organizations,
        "valid_from_unix_ms":protocol::unix_ms(cert.valid_start().val),
        "valid_to_unix_ms":protocol::unix_ms(cert.valid_expiry().val),
        "serial_hex":binary(cert.serial_number(),256).map(|v|hex(&v)),
        "sha256":binary(cert.derencoded(),protocol::MAX_CERT_BYTES).map(|v|hex(&Sha256::digest(v)))
    })
}
pub fn unavailable(id:u64,request:&str,reason:&str)->Value {
    json!({"tip":"site-info","id":id,"request":request,"state":"unavailable","reputation":"unknown","error":reason})
}
pub fn snapshot(browser:&Browser,id:u64,request:&str,expected_browser:i32,expected_url:&str,route_generation:u64)->Value {
    if !protocol::valid_request(request,expected_browser,expected_url)||currently_on(ThreadId::UI)==0||browser.is_valid()==0||browser.identifier()!=expected_browser{return unavailable(id,request,"page_changed");}
    let before=crate::memory_guard::site_info_epoch(browser.identifier());
    let Some(frame)=browser.main_frame().filter(|f|f.is_main()!=0)else{return unavailable(id,request,"unavailable");};
    let frame_id=CefString::from(&frame.identifier()).to_string();
    let actual=CefString::from(&frame.url()).to_string();
    let logical=crate::cef_youtube::logical_url(browser.identifier(),&actual).unwrap_or_else(||actual.clone());
    if logical!=expected_url||browser.is_loading()!=0{return unavailable(id,request,"page_changed");}
    let internal=!actual.starts_with("https://")&&!actual.starts_with("http://");
    let mut value=json!({"tip":"site-info","id":id,"request":request,"browser_id":browser.identifier(),"route_generation":route_generation,"frame_id":frame_id,"navigation_epoch":before,"expected_url":expected_url,"actual_url":if internal{""}else{actual.as_str()},"state":if internal{"internal"}else{"unavailable"},"reputation":"unknown"});
    if internal{
        if crate::memory_guard::site_info_epoch(browser.identifier())!=before||browser.is_loading()!=0||CefString::from(&frame.url()).to_string()!=actual{return unavailable(id,request,"page_changed");}
        return value;
    }
    let Some(entry)=browser.host().and_then(|h|h.visible_navigation_entry()).filter(|e|e.is_valid()!=0)else{return unavailable(id,request,"unavailable");};
    let entry_url=CefString::from(&entry.url()).to_string();
    if !protocol::binding_matches(expected_browser,browser.identifier(),expected_url,&actual,&entry_url,before,crate::memory_guard::site_info_epoch(browser.identifier()),browser.is_loading()!=0){return unavailable(id,request,"page_changed");}
    value["navigation_completed"]=json!(entry.completion_time().val.to_string());
    if actual.starts_with("http://"){value["state"]=json!("http");return value;}
    if let Some(ssl)=entry.sslstatus(){
        let secure=ssl.is_secure_connection()!=0;
        let status=ssl.cert_status();
        let cert_status=status.get_raw();
        let cert_error=is_cert_status_error(status)!=0;
        let content_status=ssl.content_status().get_raw();
        value["secure_connection"]=json!(secure);
        value["cert_status"]=json!(cert_status);
        value["cert_error"]=json!(cert_error);
        value["content_status"]=json!(content_status);
        // cef-rs exposes the C enum as i32 on Windows and u32 on Linux.
        value["tls_version"]=json!(protocol::tls_name(i64::from(ssl.sslversion().get_raw())));
        value["state"]=json!(if secure&&!cert_error&&content_status==0{"https"}else{"warning"});
        if let Some(cert)=ssl.x509_certificate(){value["certificate"]=certificate(cert);}
    }
    // Refuse the metadata if a navigation changed while it was being copied.
    if crate::memory_guard::site_info_epoch(browser.identifier())!=before||browser.is_loading()!=0||CefString::from(&frame.url()).to_string()!=actual{return unavailable(id,request,"page_changed");}
    value
}
