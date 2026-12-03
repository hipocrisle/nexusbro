//! Linux CEF logical focus -> owned X11 child focus. Never raises a window.
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
static EPOCH:AtomicU64=AtomicU64::new(1);
static DIAGNOSTICS:AtomicUsize=AtomicUsize::new(0);
pub(crate) fn epoch()->u64 { EPOCH.load(Ordering::SeqCst) }
pub(crate) fn shell_release() { EPOCH.fetch_add(1,Ordering::SeqCst); }
#[derive(Clone,Copy,Debug,PartialEq,Eq)]
pub(crate) enum Outcome { Applied, AlreadyOwned, StaleEpoch, ForeignActive, ForeignInput, NotViewable, ParentMismatch, X11Error }
impl Outcome {
    fn name(self)->&'static str { match self { Self::Applied=>"applied",Self::AlreadyOwned=>"already_owned",Self::StaleEpoch=>"stale_epoch",Self::ForeignActive=>"foreign_active",Self::ForeignInput=>"foreign_input",Self::NotViewable=>"not_viewable",Self::ParentMismatch=>"parent_mismatch",Self::X11Error=>"x11_error" } }
}
pub(crate) fn diagnostic(outcome:Outcome) {
    if std::env::var("GITHUB_ACTIONS").as_deref()==Ok("true") && std::env::var_os("NEXUSBRO_TEST_DATA").is_some()
        && DIAGNOSTICS.fetch_add(1,Ordering::Relaxed)<128 {
        eprintln!("NEXUSBRO_NATIVE_FOCUS result={}",outcome.name());
    }
}
pub(crate) fn eligible(captured:u64,current:u64,tab:u64,selected:u64,browser:i32,live_browser:i32,locked:bool,closing:bool,pending:bool)->bool {
    captured==current && tab==selected && browser>0 && browser==live_browser && !locked && !closing && !pending
}

fn input_guard(current:u32,inside_host:bool,inside_parent:bool)->Option<Outcome> {
    if current<=1 {Some(Outcome::ForeignInput)}
    else if inside_host {Some(Outcome::AlreadyOwned)}
    else if !inside_parent {Some(Outcome::ForeignInput)}
    else {None}
}

// Native implementation is exercised by the existing owned-Xvfb CI fixture.
pub(crate) fn synchronize(connection:&x11rb::rust_connection::RustConnection,container:u32,host:u32,captured:u64)->Outcome {
    match synchronize_inner(connection,container,host,captured) { Ok(outcome)=>outcome,Err(_)=>Outcome::X11Error }
}
fn synchronize_inner(connection:&x11rb::rust_connection::RustConnection,container:u32,host:u32,captured:u64)->Result<Outcome,Box<dyn std::error::Error>> {
    use x11rb::{connection::Connection,protocol::xproto::{ConnectionExt,MapState,AtomEnum,InputFocus}};
    fn descendant(connection:&x11rb::rust_connection::RustConnection,mut child:u32,ancestor:u32)->Result<bool,Box<dyn std::error::Error>> {
        for _ in 0..16 { if child==ancestor{return Ok(true);} if child<=1{return Ok(false);} let node=connection.query_tree(child)?.reply()?;if node.parent==child||node.parent==node.root{return Ok(false);}child=node.parent; }Ok(false)
    }
    if captured!=epoch(){return Ok(Outcome::StaleEpoch);}
    if container<=1||host<=1||host==container{return Ok(Outcome::ParentMismatch);}
    let tree=connection.query_tree(container)?.reply()?;
    let parent=tree.parent;
    if parent<=1||parent==tree.root||!descendant(connection,host,container)? {return Ok(Outcome::ParentMismatch);}
    if connection.get_window_attributes(host)?.reply()?.map_state!=MapState::VIEWABLE
        || connection.get_window_attributes(container)?.reply()?.map_state!=MapState::VIEWABLE {return Ok(Outcome::NotViewable);}
    let atom=connection.intern_atom(true,b"_NET_ACTIVE_WINDOW")?.reply()?.atom;
    if atom==0{return Ok(Outcome::ForeignActive);}
    let active=connection.get_property(false,tree.root,atom,AtomEnum::WINDOW,0,1)?.reply()?.value32().and_then(|mut v|v.next());
    if active!=Some(parent){return Ok(Outcome::ForeignActive);}
    let current=connection.get_input_focus()?.reply()?.focus;
    if let Some(outcome)=input_guard(current,descendant(connection,current,host)?,descendant(connection,current,parent)?) {return Ok(outcome);}
    // Reparenting or a later shell handoff must invalidate the queued callback.
    if connection.query_tree(container)?.reply()?.parent!=parent || !descendant(connection,host,container)? {return Ok(Outcome::ParentMismatch);}
    let active=connection.get_property(false,tree.root,atom,AtomEnum::WINDOW,0,1)?.reply()?.value32().and_then(|mut v|v.next());
    if active!=Some(parent){return Ok(Outcome::ForeignActive);}
    let current=connection.get_input_focus()?.reply()?.focus;
    if let Some(outcome)=input_guard(current,descendant(connection,current,host)?,descendant(connection,current,parent)?) {return Ok(outcome);}
    if captured!=epoch(){return Ok(Outcome::StaleEpoch);}
    connection.set_input_focus(InputFocus::PARENT,host,x11rb::CURRENT_TIME)?.check()?;
    connection.flush()?;
    Ok(Outcome::Applied)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn stale_got_cannot_reclaim_focus_after_shell_release() {
        let captured=epoch();shell_release();assert!(!eligible(captured,epoch(),7,7,8,8,false,false,false));
        assert!(eligible(epoch(),epoch(),7,7,8,8,false,false,false));
    }
    #[test] fn stale_wm_active_does_not_authorize_foreign_or_unknown_keyboard_focus() {
        // Even when the WM active property names our parent, actual input
        // ownership is independently required; PointerRoot is never authority.
        assert_eq!(input_guard(44,false,false),Some(Outcome::ForeignInput));
        assert_eq!(input_guard(0,false,false),Some(Outcome::ForeignInput));
        assert_eq!(input_guard(1,false,false),Some(Outcome::ForeignInput));
        assert_eq!(input_guard(44,true,true),Some(Outcome::AlreadyOwned));
        assert_eq!(input_guard(44,false,true),None);
    }
    #[test] fn other_view_replaced_browser_and_lifecycle_are_rejected() {
        assert!(!eligible(1,1,7,9,8,8,false,false,false));
        assert!(!eligible(1,1,7,7,8,9,false,false,false));
        for (locked,closing,pending) in [(true,false,false),(false,true,false),(false,false,true)] {
            assert!(!eligible(1,1,7,7,8,8,locked,closing,pending));
        }
        assert!(!eligible(1,1,7,7,0,0,false,false,false));
    }
}
