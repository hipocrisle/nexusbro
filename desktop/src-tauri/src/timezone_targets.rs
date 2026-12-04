//! Bounded correlation/state for paused out-of-process frames and workers.
//! No CEF handles, page values, URLs or JavaScript are stored here.
use std::collections::HashMap;
pub const MAX_TARGETS:usize=256;
#[derive(Clone,Copy,Debug,PartialEq,Eq)]
pub enum Step{WaitCreator,Timezone,Attach,Resume,WorkerAttach,WorkerResume,Live}
impl Step{pub fn name(self)->&'static str{match self{Self::WaitCreator=>"wait_creator",Self::Timezone=>"timezone",Self::Attach=>"autoattach",Self::Resume=>"resume",Self::WorkerAttach=>"worker_autoattach",Self::WorkerResume=>"worker_resume",Self::Live=>"live"}}}
#[derive(Clone,Debug,PartialEq,Eq)]
pub struct Command{pub session:String,pub message:i32,pub step:Step}
struct Target{parent:Option<String>,base:i32,step:Step,recursive_worker:bool,paused:bool}
#[derive(Default)]
pub struct Targets{sessions:HashMap<String,Target>,failed:bool,root_ready:bool}
fn token(value:&str)->bool{!value.is_empty()&&value.len()<=128&&value.bytes().all(|c|c.is_ascii_alphanumeric()||matches!(c,b'-'|b'_'))}
impl Targets{
 pub fn failed(&self)->bool{self.failed}
 pub fn clear(&mut self){self.sessions.clear();self.root_ready=false;}
 pub fn fail(&mut self)->bool{let first=!self.failed;self.failed=true;first}
 pub fn owns_parent(&self,parent:Option<&str>)->bool{parent.map(|p|self.sessions.contains_key(p)).unwrap_or(true)}
 fn creator_ready(&self,parent:Option<&str>)->bool{self.root_ready&&parent.map(|p|self.sessions.get(p).is_some_and(|t|t.step==Step::Live)).unwrap_or(true)}
 pub fn approve_root(&mut self)->Vec<Command>{self.root_ready=true;self.ready_workers()}
 pub fn ready_workers(&mut self)->Vec<Command>{
  if self.failed||!self.root_ready{return vec![];}
  // Already-running parents produce no CDP ACK. Settle their creator chains
  // to a bounded fixed point BEFORE choosing paused children to release.
  for _ in 0..MAX_TARGETS{
   let running=self.sessions.iter().filter(|(_,t)|t.step==Step::WaitCreator&&!t.paused&&self.creator_ready(t.parent.as_deref())).map(|(s,_)|s.clone()).collect::<Vec<_>>();
   if running.is_empty(){break;}
   for session in running{self.sessions.get_mut(&session).unwrap().step=Step::Live;}
  }
  let eligible=self.sessions.iter().filter(|(_,t)|t.step==Step::WaitCreator&&t.paused&&self.creator_ready(t.parent.as_deref())).map(|(s,_)|s.clone()).collect::<Vec<_>>();
  eligible.into_iter().map(|session|{let target=self.sessions.get_mut(&session).unwrap();
   target.step=if target.recursive_worker{Step::WorkerAttach}else{Step::WorkerResume};Command{session,message:target.base+if target.recursive_worker{1}else{2},step:target.step}}).collect()
 }
 pub fn attached(&mut self,parent:Option<&str>,session:&str,waiting:bool,base:i32)->Result<Option<Command>,&'static str>{self.register(parent,session,waiting,base,false,false)}
 pub fn worker(&mut self,parent:Option<&str>,session:&str,waiting:bool,base:i32)->Result<Option<Command>,&'static str>{self.register(parent,session,waiting,base,true,true)}
 pub fn leaf_worker(&mut self,parent:Option<&str>,session:&str,waiting:bool,base:i32)->Result<Option<Command>,&'static str>{self.register(parent,session,waiting,base,true,false)}
 fn register(&mut self,parent:Option<&str>,session:&str,waiting:bool,base:i32,worker:bool,recursive_worker:bool)->Result<Option<Command>,&'static str>{
  if !self.owns_parent(parent)||self.sessions.contains_key(session){return Ok(None);}
  if self.failed{return Err("guard_already_failed");}
  if !token(session)||base<=0||base.checked_add(2).is_none(){return Err("invalid_target_binding");}
  if !waiting&&!worker{return Err("target_not_paused");}
  if self.sessions.len()>=MAX_TARGETS{return Err("target_capacity");}
  // Already-running known workers belong to this immutable-zone Super too.
  // Queue their bookkeeping until creator approval, but never send Resume to
  // a running target, including an early attach before the root ACK.
  let step=if worker{if !self.creator_ready(parent){Step::WaitCreator}else if !waiting{Step::Live}else if recursive_worker{Step::WorkerAttach}else{Step::WorkerResume}}else{Step::Timezone};
  self.sessions.insert(session.into(),Target{parent:parent.map(str::to_owned),base,step,recursive_worker,paused:waiting});
  Ok(if matches!(step,Step::WaitCreator|Step::Live){None}else{Some(Command{session:session.into(),message:base+if worker{if recursive_worker{1}else{2}}else{0},step})})
 }
 pub fn result(&mut self,session:&str,message:i32,success:bool)->Result<Option<Command>,&'static str>{
  if self.failed{return Ok(None);}
  let Some(target)=self.sessions.get_mut(session)else{return Ok(None);};
  let expected=match target.step{Step::Timezone=>target.base,Step::Attach|Step::WorkerAttach=>target.base+1,Step::Resume|Step::WorkerResume=>target.base+2,Step::WaitCreator|Step::Live=>return Ok(None)};
  if message!=expected{return Ok(None);}
  if !success{return Err(match target.step{Step::Timezone=>"target_timezone_rejected",Step::Attach|Step::WorkerAttach=>"target_autoattach_rejected",_=>"target_resume_rejected"});}
  target.step=match target.step{Step::Timezone=>Step::Attach,Step::Attach=>Step::Resume,Step::WorkerAttach=>Step::WorkerResume,_=>Step::Live};
  Ok(match target.step{Step::Attach=>Some(Command{session:session.into(),message:target.base+1,step:Step::Attach}),Step::Resume=>Some(Command{session:session.into(),message:target.base+2,step:Step::Resume}),Step::WorkerResume=>Some(Command{session:session.into(),message:target.base+2,step:Step::WorkerResume}),_=>None})
 }
 pub fn pending(&self,session:&str,base:i32)->bool{!self.failed&&self.sessions.get(session).is_some_and(|t|t.base==base&&t.step!=Step::Live)}
 pub fn detached(&mut self,parent:Option<&str>,session:&str){
  if !self.sessions.get(session).is_some_and(|t|t.parent.as_deref()==parent){return;}
  let mut remove=vec![session.to_owned()];let mut at=0;
  while at<remove.len(){let id=remove[at].clone();let children=self.sessions.iter().filter(|(_,t)|t.parent.as_ref()==Some(&id)).map(|(s,_)|s.clone()).collect::<Vec<_>>();remove.extend(children);at+=1;}
  for id in remove{self.sessions.remove(&id);}
 }
}
#[cfg(test)]
mod tests{
 use super::*;
 #[test]fn no_resume_before_both_timezone_and_recursive_attach_ack(){
  let mut s=Targets::default();assert_eq!(s.attached(None,"child1",true,100).unwrap().unwrap().step,Step::Timezone);
  assert!(s.result("child1",102,true).unwrap().is_none());
  assert_eq!(s.result("child1",100,true).unwrap().unwrap().step,Step::Attach);
  assert!(s.result("child1",102,true).unwrap().is_none());
  assert_eq!(s.result("child1",101,true).unwrap().unwrap().step,Step::Resume);
  assert!(s.pending("child1",100));s.result("child1",102,true).unwrap();assert!(!s.pending("child1",100));
 }
 #[test]fn foreign_session_and_other_client_ids_never_advance_our_target(){
  let mut s=Targets::default();s.attached(None,"ours",true,10).unwrap();
  assert!(s.result("foreign",10,true).unwrap().is_none());assert!(s.result("ours",99,true).unwrap().is_none());
  assert!(s.attached(Some("foreign"),"unrelated",true,20).unwrap().is_none());assert!(s.pending("ours",10));
 }
 #[test]fn recursive_children_and_detach_remove_only_owned_branch(){
  let mut s=Targets::default();s.attached(None,"one",true,10).unwrap();s.attached(Some("one"),"two",true,20).unwrap();s.attached(None,"sibling",true,30).unwrap();
  s.detached(Some("foreign"),"one");assert!(s.pending("two",20));
  s.detached(None,"one");assert!(!s.pending("one",10));assert!(!s.pending("two",20));assert!(s.pending("sibling",30));
 }
 #[test]fn invalid_late_target_and_each_negative_ack_cannot_resume(){
  let mut s=Targets::default();assert!(s.attached(None,"late",false,1).is_err());assert!(s.attached(None,"bad session",true,1).is_err());
  for fail_at in 0..3{let mut s=Targets::default();s.attached(None,"child",true,10).unwrap();for i in 0..fail_at{s.result("child",10+i,true).unwrap();}assert!(s.result("child",10+fail_at,false).is_err());s.fail();assert!(s.result("child",10+fail_at,true).unwrap().is_none());}
 }
 #[test]fn bounded_capacity_and_duplicate_events(){
  let mut s=Targets::default();for i in 0..MAX_TARGETS{s.attached(None,&format!("s{i}"),true,1+(i as i32)*3).unwrap();}
  assert!(s.attached(None,"s0",true,999).unwrap().is_none());assert!(s.attached(None,"overflow",true,1000).is_err());
 }
 #[test]fn worker_waits_for_confirmed_root_before_any_resume(){
  let mut s=Targets::default();assert!(s.worker(None,"worker",true,10).unwrap().is_none());
  assert!(s.result("worker",12,true).unwrap().is_none());assert!(s.ready_workers().is_empty());
  let commands=s.approve_root();assert_eq!(commands.len(),1);assert_eq!(commands[0].step,Step::WorkerAttach);assert_eq!(commands[0].message,11);
  assert!(s.ready_workers().is_empty());assert!(s.result("worker",12,true).unwrap().is_none());assert_eq!(s.result("worker",11,true).unwrap().unwrap().step,Step::WorkerResume);s.result("worker",12,true).unwrap();assert!(!s.pending("worker",10));
 }
 #[test]fn worker_of_iframe_waits_until_its_creator_is_live(){
  let mut s=Targets::default();s.approve_root();s.attached(None,"frame",true,10).unwrap();
  assert!(s.worker(Some("frame"),"worker",true,20).unwrap().is_none());
  assert!(s.ready_workers().is_empty());s.result("frame",10,true).unwrap();assert!(s.ready_workers().is_empty());
  s.result("frame",11,true).unwrap();assert!(s.ready_workers().is_empty());s.result("frame",12,true).unwrap();
  let commands=s.ready_workers();assert_eq!(commands.len(),1);assert_eq!(commands[0].session,"worker");assert_eq!(commands[0].step,Step::WorkerAttach);
 }
 #[test]fn worker_replies_parent_failure_and_detach_cannot_release_an_unapproved_target(){
  let mut s=Targets::default();s.attached(None,"frame",true,10).unwrap();s.worker(Some("frame"),"worker",true,20).unwrap();
  assert!(s.result("foreign",22,true).unwrap().is_none());assert!(s.result("worker",20,true).unwrap().is_none());
  s.fail();assert!(s.approve_root().is_empty());assert!(s.ready_workers().is_empty());
  let mut s=Targets::default();s.attached(None,"frame",true,10).unwrap();s.worker(Some("frame"),"worker",true,20).unwrap();s.detached(None,"frame");assert!(s.approve_root().is_empty());
 }

 #[test]fn nested_worker_waits_until_creator_worker_has_acknowledged_both_commands(){
  let mut s=Targets::default();s.approve_root();assert_eq!(s.worker(None,"parent",true,10).unwrap().unwrap().step,Step::WorkerAttach);
  assert!(s.worker(Some("parent"),"nested",true,20).unwrap().is_none());assert!(s.ready_workers().is_empty());
  assert_eq!(s.result("parent",11,true).unwrap().unwrap().step,Step::WorkerResume);assert!(s.ready_workers().is_empty());
  s.result("parent",12,true).unwrap();let commands=s.ready_workers();assert_eq!(commands.len(),1);assert_eq!(commands[0].session,"nested");assert_eq!(commands[0].step,Step::WorkerAttach);
 }
 #[test]fn already_running_known_worker_is_not_resumed_and_requires_ready_creator(){
  let mut s=Targets::default();assert!(s.worker(None,"existing",false,10).unwrap().is_none());assert!(s.pending("existing",10));
  assert!(s.result("existing",12,true).unwrap().is_none());assert!(s.ready_workers().is_empty());
  assert!(s.approve_root().is_empty());assert!(!s.pending("existing",10));assert!(s.ready_workers().is_empty());
  assert!(s.attached(None,"unpausedFrame",false,20).is_err());
 }
 #[test]fn worklet_leaf_does_not_receive_unsupported_target_domain_command(){
  let mut s=Targets::default();assert!(s.leaf_worker(None,"worklet",true,10).unwrap().is_none());
  let commands=s.approve_root();assert_eq!(commands[0].step,Step::WorkerResume);assert_eq!(commands[0].message,12);
 }

 #[test]fn root_approval_immediately_drains_nested_child_of_already_running_parent(){
  let mut s=Targets::default();assert!(s.worker(None,"runningParent",false,10).unwrap().is_none());
  assert!(s.worker(Some("runningParent"),"pausedChild",true,20).unwrap().is_none());
  let commands=s.approve_root();assert_eq!(commands.len(),1);assert_eq!(commands[0].session,"pausedChild");assert_eq!(commands[0].step,Step::WorkerAttach);assert_eq!(commands[0].message,21);
  assert!(!s.pending("runningParent",10));assert!(s.pending("pausedChild",20));assert!(s.ready_workers().is_empty());
 }
 #[test]fn creator_fixed_point_handles_multiple_running_ancestors_without_a_future_ack(){
  let mut s=Targets::default();s.worker(None,"one",false,10).unwrap();s.worker(Some("one"),"two",false,20).unwrap();s.worker(Some("two"),"three",false,30).unwrap();s.worker(Some("three"),"paused",true,40).unwrap();
  let commands=s.approve_root();assert_eq!(commands.len(),1);assert_eq!(commands[0].session,"paused");assert_eq!(commands[0].step,Step::WorkerAttach);
  for(session,base)in[("one",10),("two",20),("three",30)]{assert!(!s.pending(session,base));}
 }

}
