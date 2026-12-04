//! Bounded correlation/state for paused out-of-process iframe targets.
//! No CEF handles, page values, URLs or JavaScript are stored here.
use std::collections::HashMap;
pub const MAX_TARGETS:usize=256;
#[derive(Clone,Copy,Debug,PartialEq,Eq)]
pub enum Step{Timezone,Attach,Resume,Live}
impl Step{pub fn name(self)->&'static str{match self{Self::Timezone=>"timezone",Self::Attach=>"autoattach",Self::Resume=>"resume",Self::Live=>"live"}}}
#[derive(Clone,Debug,PartialEq,Eq)]
pub struct Command{pub session:String,pub message:i32,pub step:Step}
struct Target{parent:Option<String>,base:i32,step:Step}
#[derive(Default)]
pub struct Targets{sessions:HashMap<String,Target>,failed:bool}
fn token(value:&str)->bool{!value.is_empty()&&value.len()<=128&&value.bytes().all(|c|c.is_ascii_alphanumeric()||matches!(c,b'-'|b'_'))}
impl Targets{
 pub fn failed(&self)->bool{self.failed}
 pub fn clear(&mut self){self.sessions.clear();}
 pub fn fail(&mut self)->bool{let first=!self.failed;self.failed=true;first}
 pub fn owns_parent(&self,parent:Option<&str>)->bool{parent.map(|p|self.sessions.contains_key(p)).unwrap_or(true)}
 pub fn attached(&mut self,parent:Option<&str>,session:&str,waiting:bool,base:i32)->Result<Option<Command>,&'static str>{
  if !self.owns_parent(parent)||self.sessions.contains_key(session){return Ok(None);}
  if self.failed{return Err("guard_already_failed");}
  if !token(session)||base<=0||base.checked_add(2).is_none(){return Err("invalid_target_binding");}
  if !waiting{return Err("target_not_paused");}
  if self.sessions.len()>=MAX_TARGETS{return Err("target_capacity");}
  self.sessions.insert(session.into(),Target{parent:parent.map(str::to_owned),base,step:Step::Timezone});
  Ok(Some(Command{session:session.into(),message:base,step:Step::Timezone}))
 }
 pub fn result(&mut self,session:&str,message:i32,success:bool)->Result<Option<Command>,&'static str>{
  if self.failed{return Ok(None);}
  let Some(target)=self.sessions.get_mut(session)else{return Ok(None);};
  let expected=match target.step{Step::Timezone=>target.base,Step::Attach=>target.base+1,Step::Resume=>target.base+2,Step::Live=>return Ok(None)};
  if message!=expected{return Ok(None);}
  if !success{return Err(match target.step{Step::Timezone=>"target_timezone_rejected",Step::Attach=>"target_autoattach_rejected",_=>"target_resume_rejected"});}
  target.step=match target.step{Step::Timezone=>Step::Attach,Step::Attach=>Step::Resume,_=>Step::Live};
  Ok(match target.step{Step::Attach=>Some(Command{session:session.into(),message:target.base+1,step:Step::Attach}),Step::Resume=>Some(Command{session:session.into(),message:target.base+2,step:Step::Resume}),_=>None})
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
}
