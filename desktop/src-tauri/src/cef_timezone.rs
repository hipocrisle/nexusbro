//! Immutable startup setting for one CEF child process, inherited by its tabs.
//! No OS/environment mutation and no independent timezone/network lookup.
use std::sync::OnceLock;
pub fn desired()->Result<&'static str,&'static str>{
    static DESIRED:OnceLock<Result<String,&'static str>>=OnceLock::new();
    match DESIRED.get_or_init(||crate::timezone_protocol::from_args(std::env::args())){
        Ok(id)=>Ok(id.as_str()),Err(error)=>Err(*error),
    }
}

use cef::*;
use crate::timezone_targets::{Command,Step,Targets};
use serde_json::{json,Value};
use std::sync::{Arc,Mutex};
pub type TargetState=Arc<Mutex<Targets>>;
const MAX_MESSAGE_BYTES:usize=128*1024;
/// Chromium pauses renderer child workers before applying the Target filter.
/// Excluding a worker can orphan it paused without an attach event. Observe all
/// related execution targets, except page/tab/browser (their own Bootstrap).
pub fn auto_attach_params()->Value{json!({"autoAttach":true,"waitForDebuggerOnStart":true,"flatten":true,"filter":[{"type":"page","exclude":true},{"type":"tab","exclude":true},{"type":"browser","exclude":true},{}]})}
fn fail_closed(browser:&Browser,state:&TargetState,reason:&str){
 let first=state.lock().map(|mut s|s.fail()).unwrap_or(true);
 if !first{return;}
 eprintln!("NEXUSBRO_TIMEZONE stage=target_blocked browser={} reason={reason}",browser.identifier());
 // A failed/late child must never run with the machine timezone. End only this
 // ordinary browser, not its profile, other tabs/Supers or the native system.
 if browser.is_valid()!=0{browser.stop_load();if let Some(host)=browser.host(){host.close_browser(1);}}
}
fn send(browser:&Browser,timezone:&str,command:Command)->bool{
 let(method,params)=match command.step{
  Step::Timezone=>("Emulation.setTimezoneOverride",json!({"timezoneId":timezone})),
  Step::Attach|Step::WorkerAttach=>("Target.setAutoAttach",auto_attach_params()),
  Step::Resume|Step::WorkerResume=>("Runtime.runIfWaitingForDebugger",json!({})),
  Step::WaitCreator|Step::Live=>return false,
 };
 let Some(host)=browser.host()else{return false;};
 let message=json!({"id":command.message,"sessionId":command.session,"method":method,"params":params}).to_string();
 eprintln!("NEXUSBRO_TIMEZONE stage=target_command browser={} command={}",browser.identifier(),command.step.name());
 host.send_dev_tools_message(Some(message.as_bytes()))!=0
}
/// Called after the root timezone and bootstrap method ACKs, before real URL
/// navigation. Workers never receive a speculative Emulation command: their
/// renderer inherits the confirmed creator zone, then this guard releases JS.
pub fn root_ready(browser:&Browser,timezone:&str,state:&TargetState)->bool{
 if timezone.is_empty(){return true;}
 let prepared=state.lock().map(|mut s|s.approve_root()).map_err(|_|());
 let commands=match prepared{Ok(commands)=>commands,Err(())=>{fail_closed(browser,state,"target_state_unavailable");return false;}};
 for command in commands{if !send(browser,timezone,command){fail_closed(browser,state,"target_command_rejected");return false;}}
 state.lock().map(|s|!s.failed()).unwrap_or(false)
}
wrap_task!{
 struct TargetDeadline{browser:Browser,state:TargetState,session:String,base:i32}
 impl Task{fn execute(&self){
  if self.browser.is_valid()==0{return;}
  let pending=self.state.lock().map(|s|s.pending(&self.session,self.base)).unwrap_or(true);
  if pending{fail_closed(&self.browser,&self.state,"target_ack_deadline");}
 }}
}
/// Observe the raw flattened CDP envelope, including sessionId. The caller must
/// ALWAYS return 0 so memory/password/media/DevTools observers retain messages.
pub fn observe(browser:&Browser,timezone:&str,state:&TargetState,message:&[u8]){
 if timezone.is_empty()||browser.is_valid()==0{return;}
 if message.len()>MAX_MESSAGE_BYTES{
  if message[..message.len().min(1024)].windows(b"\"method\":\"Target.attachedToTarget\"".len()).any(|w|w==b"\"method\":\"Target.attachedToTarget\""){fail_closed(browser,state,"target_event_too_large");}
  return;
 }
 let Ok(value)=serde_json::from_slice::<Value>(message)else{return;};
 let parent=value["sessionId"].as_str();
 let method=value["method"].as_str();
 if method==Some("Target.attachedToTarget"){
  let owned=state.lock().map(|s|s.owns_parent(parent)).unwrap_or(false);if !owned{return;}
  let params=&value["params"];
  // Bounded metadata only: establish what CEF actually auto-attaches before
  // deciding whether a non-iframe target needs a separate native contract.
  let kind=match params["targetInfo"]["type"].as_str(){Some("iframe")=>"iframe",Some("worker")=>"worker",Some("shared_worker")=>"shared_worker",Some("service_worker")=>"service_worker",Some("worklet")=>"worklet",Some("page")=>"page",_=>"other"};
  eprintln!("NEXUSBRO_TIMEZONE stage=target_seen browser={} kind={kind} waiting={}",browser.identifier(),params["waitingForDebugger"]==true);
  if !matches!(kind,"iframe"|"worker"|"shared_worker"|"service_worker"|"worklet"){
   if params["waitingForDebugger"]==true{fail_closed(browser,state,"unsupported_paused_target");}
   return;
  }
  let Some(session)=params["sessionId"].as_str()else{fail_closed(browser,state,"missing_target_session");return;};
  let Some(base)=crate::cdp::reserve(3)else{fail_closed(browser,state,"target_message_capacity");return;};
  let action=state.lock().map_err(|_|"target_state_unavailable").and_then(|mut s|if kind=="iframe"{s.attached(parent,session,params["waitingForDebugger"]==true,base)}else if kind=="worklet"{s.leaf_worker(parent,session,params["waitingForDebugger"]==true,base)}else{s.worker(parent,session,params["waitingForDebugger"]==true,base)});
  match action{Ok(Some(command))=>{if !send(browser,timezone,command){fail_closed(browser,state,"target_command_rejected");return;}},Ok(None)=>{},Err(reason)=>{fail_closed(browser,state,reason);return;}}
  // Also bound workers waiting for a creator ACK; never leave an orphan paused.
  if state.lock().map(|s|s.pending(session,base)).unwrap_or(false){
   if post_delayed_task(ThreadId::UI,Some(&mut TargetDeadline::new(browser.clone(),state.clone(),session.into(),base)),8000)!=1{fail_closed(browser,state,"target_timer_rejected");}
  }
 }else if method==Some("Target.detachedFromTarget"){
  if let Some(session)=value["params"]["sessionId"].as_str(){if let Ok(mut s)=state.lock(){s.detached(parent,session);}}
 }else if let(Some(session),Some(message))=(parent,value["id"].as_i64().and_then(|id|i32::try_from(id).ok())){
  let success=value.get("error").is_none()&&value.get("result").is_some();
  let action=state.lock().map_err(|_|"target_state_unavailable").and_then(|mut s|s.result(session,message,success));
  match action{Ok(Some(command))=>{if !send(browser,timezone,command){fail_closed(browser,state,"target_command_rejected");return;}},Ok(None)=>{},Err(reason)=>{fail_closed(browser,state,reason);return;}}
  let ready=state.lock().map(|mut s|s.ready_workers()).unwrap_or_default();
  for command in ready{if !send(browser,timezone,command){fail_closed(browser,state,"target_command_rejected");return;}}
 }
}
