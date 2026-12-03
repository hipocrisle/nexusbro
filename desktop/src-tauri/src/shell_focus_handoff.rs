//! Bounded, identity-scoped acknowledgements for CEF -> shell focus transfer.
use std::collections::HashMap;
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Identity {
    pub super_id: String,
    pub engine: u64,
    pub label: String,
    pub tab: u64,
    pub browser: i32,
}
pub(crate) struct Pending<T> { rows: HashMap<u64, (Identity, T)> }
impl<T> Default for Pending<T> { fn default() -> Self { Self { rows: HashMap::new() } } }
impl<T> Pending<T> {
    pub fn insert(&mut self, request:u64, owner:Identity, value:T)->Result<(),T> {
        if request==0 || self.rows.len()>=16 || self.rows.contains_key(&request) { return Err(value); }
        self.rows.insert(request,(owner,value));Ok(())
    }
    pub fn take(&mut self, request:u64, owner:&Identity)->Option<T> {
        if !self.rows.get(&request).is_some_and(|(expected,_)|expected==owner) { return None; }
        self.rows.remove(&request).map(|(_,value)|value)
    }
    pub fn cancel(&mut self, request:u64) { self.rows.remove(&request); }
}
#[cfg(test)]
mod tests {
    use super::*;
    fn owner()->Identity { Identity{super_id:"s".into(),engine:7,label:"browser-1".into(),tab:9,browser:22} }
    #[test] fn stale_or_cross_window_ack_cannot_consume_live_request() {
        let mut p=Pending::default();p.insert(1,owner(),"live").unwrap();
        for field in 0..5 { let mut wrong=owner();match field {0=>wrong.engine+=1,1=>wrong.label="main".into(),2=>wrong.tab+=1,3=>wrong.browser+=1,_=>wrong.super_id="other".into()};assert_eq!(p.take(1,&wrong),None); }
        assert_eq!(p.take(1,&owner()),Some("live"));assert_eq!(p.take(1,&owner()),None);
    }
    #[test] fn timeout_cancellation_and_capacity_never_replace_live_waiter() {
        let mut p=Pending::default();for n in 1..=16 { p.insert(n,owner(),n).unwrap(); }
        assert_eq!(p.insert(17,owner(),17),Err(17));assert_eq!(p.insert(1,owner(),99),Err(99));
        p.cancel(1);assert_eq!(p.take(1,&owner()),None);p.insert(17,owner(),17).unwrap();assert_eq!(p.take(2,&owner()),Some(2));
    }
}
