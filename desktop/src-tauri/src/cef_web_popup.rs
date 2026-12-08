//! Native renderer-created windows/tabs. Never replay a navigation or copy POST.
//! All CEF objects and this bounded registry remain on the CEF UI thread.
use super::{KlientVkladki, Sobytie};
use crate::{cef_route_context, memory_bootstrap::Bootstrap, okna::Mesto, tab_routes::RouteChoice};
use cef::*;
use std::{
    cell::RefCell,
    collections::{HashMap, VecDeque},
    rc::Rc,
    sync::{mpsc::Sender, Arc},
    time::{Duration, Instant},
};
const MAX_POPUPS: usize = 16;
const MAX_DEPTH: u8 = 4;
const PENDING_DEADLINE: Duration = Duration::from_secs(20);
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Surface {
    Tab,
    Window,
}
pub struct Adopted {
    pub tab_id: u64,
    pub browser: Browser,
    pub opener_tab: u64,
    pub route: RouteChoice,
    pub private: bool,
    pub background: bool,
    pub initial_url: String,
}
struct Host {
    rect: Mesto,
    routes: Rc<RefCell<cef_route_context::Registry>>,
    tx: Sender<Sobytie>,
    ids: VecDeque<u64>,
    high_reserved: u64,
    active: bool,
}
#[derive(Clone)]
struct Opener {
    window: u32,
    tab: u64,
    route: RouteChoice,
    key: String,
    private: bool,
    context: RequestContext,
    depth: u8,
}
struct Entry {
    key: (i32, i32),
    opener: Opener,
    tab: u64,
    surface: Surface,
    background: bool,
    url: String,
    created: Instant,
    browser: Option<Browser>,
    bootstrap: Arc<Bootstrap>,
    adopted: bool,
    taken: bool,
    ready: bool,
    resumed: bool,
    closing: bool,
    related: bool,
}
#[derive(Default)]
struct State {
    hosts: HashMap<u32, Host>,
    openers: HashMap<i32, Opener>,
    entries: HashMap<u64, Entry>,
    pending: HashMap<(i32, i32), u64>,
    next: u64,
    draining: bool,
    locked: bool,
    notices: HashMap<i32, Instant>,
}
thread_local! {static STATE:RefCell<State>=RefCell::new(State::default());}
fn ui() -> bool {
    currently_on(ThreadId::UI) != 0
}
fn push_ids(host: &mut Host, ids: Vec<u64>) {
    let mut incoming = ids.into_iter().take(128).collect::<Vec<_>>();
    incoming.sort_unstable();
    incoming.dedup();
    for id in incoming {
        if id > host.high_reserved && id < u64::MAX - 1024 && host.ids.len() < 128 {
            host.ids.push_back(id);
            host.high_reserved = id;
        }
    }
}
pub fn register_host(
    window: u32,
    rect: Mesto,
    routes: Rc<RefCell<cef_route_context::Registry>>,
    tx: Sender<Sobytie>,
    reserved_ids: Vec<u64>,
) {
    if !ui() || window == 0 {
        return;
    }
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        if s.hosts.len() >= 32 && !s.hosts.contains_key(&window) {
            return;
        }
        let h = s.hosts.entry(window).or_insert_with(|| Host {
            rect,
            routes: routes.clone(),
            tx: tx.clone(),
            ids: VecDeque::new(),
            high_reserved: 0,
            active: true,
        });
        h.rect = rect;
        h.active = true;
        h.routes = routes;
        h.tx = tx;
        push_ids(h, reserved_ids);
    });
}
pub fn unregister_host(window: u32) {
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        let retained = s.entries.values().any(|e| e.opener.window == window);
        if retained {
            if let Some(h) = s.hosts.get_mut(&window) {
                h.active = false;
                h.ids.clear();
            }
        } else {
            s.hosts.remove(&window);
        }
    });
}
pub fn update_host(window: u32, rect: Mesto, ids: Vec<u64>) {
    if !ui() {
        return;
    }
    STATE.with(|s| {
        if let Some(h) = s.borrow_mut().hosts.get_mut(&window) {
            h.rect = rect;
            push_ids(h, ids);
        }
    });
}
pub fn pool_len(window: u32) -> usize {
    STATE.with(|s| {
        s.borrow()
            .hosts
            .get(&window)
            .map(|h| h.ids.len())
            .unwrap_or(0)
    })
}
pub fn record_opener(
    window: u32,
    tab: u64,
    browser: &Browser,
    route: RouteChoice,
    route_key: String,
    private: bool,
) {
    if !ui() || browser.is_valid() == 0 {
        return;
    }
    let Some(context) = browser.host().and_then(|h| h.request_context()) else {
        return;
    };
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        if !s.hosts.contains_key(&window) {
            return;
        }
        let depth = s
            .entries
            .values()
            .find(|e| {
                e.browser
                    .as_ref()
                    .is_some_and(|b| b.identifier() == browser.identifier())
            })
            .map(|e| if e.related { e.opener.depth + 1 } else { 0 })
            .unwrap_or(0);
        s.openers.insert(
            browser.identifier(),
            Opener {
                window,
                tab,
                route,
                key: route_key,
                private,
                context,
                depth,
            },
        );
    });
}
fn counts_budget(surface: Surface, adopted: bool) -> bool {
    surface == Surface::Window || !adopted
}
fn blocks_sleep(surface: Surface, adopted: bool, related: bool) -> bool {
    counts_budget(surface, adopted) || related
}
fn surface(_disposition: WindowOpenDisposition, _features: Option<&PopupFeatures>) -> Surface {
    // Keep the original CEF popup and its opener/POST semantics, but present
    // every request as an ordinary adopted tab instead of a separate OS window.
    Surface::Tab
}
fn geometry(rect: Mesto, features: Option<&PopupFeatures>) -> Rect {
    let width = features
        .filter(|f| f.width_set != 0)
        .map(|f| f.width)
        .unwrap_or(640)
        .clamp(320, 1280);
    let height = features
        .filter(|f| f.height_set != 0)
        .map(|f| f.height)
        .unwrap_or(480)
        .clamp(240, 960);
    let x = features
        .filter(|f| f.x_set != 0)
        .map(|f| f.x)
        .unwrap_or(rect.x.saturating_add(48))
        .clamp(-32000, 32000);
    let y = features
        .filter(|f| f.y_set != 0)
        .map(|f| f.y)
        .unwrap_or(rect.y.saturating_add(48))
        .clamp(-32000, 32000);
    Rect {
        x,
        y,
        width,
        height,
    }
}
fn caption(opener: &Browser) -> String {
    let url = opener
        .main_frame()
        .map(|f| CefString::from(&f.url()).to_string())
        .unwrap_or_default();
    let origin = reqwest::Url::parse(&url)
        .ok()
        .filter(|u| matches!(u.scheme(), "http" | "https"))
        .and_then(|u| {
            u.host_str().map(|host| {
                format!(
                    "{}://{}{}",
                    u.scheme(),
                    host,
                    u.port().map(|p| format!(":{p}")).unwrap_or_default()
                )
            })
        });
    origin
        .map(|s| s.chars().take(160).collect())
        .unwrap_or_else(|| "NexusBro".into())
}
#[allow(clippy::too_many_arguments)]
pub fn before_popup(
    opener: &Browser,
    frame: Option<&Frame>,
    popup_id: i32,
    url: &str,
    _frame_name: &str,
    disp: WindowOpenDisposition,
    features: Option<&PopupFeatures>,
    info: &mut WindowInfo,
    client: &mut Option<Client>,
    extra: &mut Option<DictionaryValue>,
) -> bool {
    if !ui() || opener.is_valid() == 0 || popup_id < 0 || url.len() > 131072 {
        return true;
    }
    if frame.is_some_and(|f| {
        f.browser()
            .is_none_or(|b| b.identifier() != opener.identifier())
    }) {
        return true;
    }
    let timezone = match crate::cef_timezone::desired() {
        Ok(v) => v,
        Err(_) => return true,
    };
    if !timezone.is_empty() && !crate::cef_popup_gate::opener_ready(opener.identifier()) {
        return true;
    }
    // Reserve only plain Rust metadata under the registry borrow. CEF creation,
    // getters and bootstrap registration can synchronously re-enter callbacks.
    let plan = STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        let parent = s.openers.get(&opener.identifier())?.clone();
        if s.draining
            || s.locked
            || s.entries.len() >= 4096
            || s.entries
                .values()
                .filter(|e| counts_budget(e.surface, e.adopted))
                .count()
                >= MAX_POPUPS
            || parent.depth >= MAX_DEPTH
            || s.pending.contains_key(&(opener.identifier(), popup_id))
        {
            return None;
        }
        let ticket = s.next.checked_add(1)?;
        s.next = ticket;
        let host = s.hosts.get_mut(&parent.window)?;
        if !host.active {
            return None;
        }
        let tab = host.ids.pop_front()?;
        Some((ticket, parent, tab, host.rect, host.tx.clone()))
    });
    let Some((ticket, parent, tab, rect, tx)) = plan else {
        return true;
    };
    let kind = surface(disp, features);
    let bootstrap =
        match Bootstrap::new_native_popup(url, timezone, ticket, kind == Surface::Window) {
            Ok(b) => b,
            Err(_) => return true,
        };
    let bootstrap_extra = match bootstrap.extra() {
        Ok(e) => e,
        Err(_) => return true,
    };
    let mut configured = info.clone();
    if kind == Surface::Tab {
        // Match the native opener's style. Chrome child windows avoid CEF
        // #4308 when the timezone guard pauses a popup; default-zone browsers
        // retain Alloy. Keep the original contents/request/context in both.
        configured.runtime_style = if timezone.is_empty() {
            RuntimeStyle::ALLOY
        } else {
            RuntimeStyle::CHROME
        };
        #[cfg(target_os = "windows")]
        let parent_handle = sys::HWND(parent.window as usize as *mut sys::HWND__);
        #[cfg(not(target_os = "windows"))]
        let parent_handle = parent.window as sys::cef_window_handle_t;
        configured = configured.set_as_child(
            parent_handle,
            &Rect {
                x: 0,
                y: 0,
                width: rect.w.clamp(1, 16384) as i32,
                height: rect.h.clamp(1, 16384) as i32,
            },
        );
    } else {
        let bounds = geometry(rect, features);
        #[cfg(target_os = "windows")]
        {
            configured = configured.set_as_popup(
                sys::HWND(super::handle(opener) as usize as *mut sys::HWND__),
                &caption(opener),
            );
        }
        #[cfg(not(target_os = "windows"))]
        {
            configured.window_name = CefString::from(caption(opener).as_str());
        }
        configured.bounds = bounds;
    }
    let actual = opener.host().and_then(|h| h.request_context());
    let mut expected = parent.context.clone();
    if !actual.is_some_and(|c| c.is_same(Some(&mut expected)) != 0) {
        return true;
    }
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        s.pending.insert((opener.identifier(), popup_id), ticket);
        s.entries.insert(
            ticket,
            Entry {
                key: (opener.identifier(), popup_id),
                opener: parent.clone(),
                tab,
                surface: kind,
                background: disp == WindowOpenDisposition::NEW_BACKGROUND_TAB,
                url: url.into(),
                created: Instant::now(),
                browser: None,
                bootstrap: bootstrap.clone(),
                adopted: false,
                taken: false,
                ready: false,
                resumed: false,
                closing: false,
                related: true,
            },
        );
    });
    *info = configured;
    *client = Some(KlientVkladki::new(tab, tx, parent.private, bootstrap));
    *extra = Some(bootstrap_extra);
    false
}
fn resume_if_ready(ticket: u64) {
    let browser = STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        let e = s.entries.get_mut(&ticket)?;
        if !e.adopted || !e.ready || e.resumed || e.closing {
            return None;
        }
        let id = e.browser.as_ref()?.identifier();
        e.resumed = true;
        Some(id)
    });
    if let Some(id) = browser {
        crate::cef_popup_gate::resume_popup(id);
    }
}
pub fn after_created(ticket: u64, browser: &Browser) -> bool {
    if !ui() {
        return false;
    }
    let existing = STATE.with(|s| {
        s.borrow()
            .entries
            .get(&ticket)
            .and_then(|e| e.browser.as_ref().map(|b| b.identifier()))
    });
    if let Some(id) = existing {
        if id == browser.identifier() {
            return true;
        }
        close_unclaimed(browser);
        return false;
    }
    let plan = STATE.with(|s| {
        s.borrow()
            .entries
            .get(&ticket)
            .map(|e| (e.opener.clone(), e.tab))
    });
    let Some((parent, tab)) = plan else {
        close_unclaimed(browser);
        return false;
    };
    let mut expected = parent.context.clone();
    let same = browser
        .host()
        .and_then(|h| h.request_context())
        .is_some_and(|c| c.is_same(Some(&mut expected)) != 0);
    if !same {
        STATE.with(|slot| {
            if let Some(e) = slot.borrow_mut().entries.get_mut(&ticket) {
                e.browser = Some(browser.clone());
            }
        });
        bootstrap_ready(ticket, false);
        return false;
    }
    let host = STATE.with(|s| {
        s.borrow()
            .hosts
            .get(&parent.window)
            .map(|h| (h.routes.clone(), h.tx.clone()))
    });
    let Some((routes, tx)) = host else {
        STATE.with(|slot| {
            if let Some(e) = slot.borrow_mut().entries.get_mut(&ticket) {
                e.browser = Some(browser.clone());
            }
        });
        bootstrap_ready(ticket, false);
        return false;
    };
    routes
        .borrow_mut()
        .record_browser(browser.identifier(), parent.key.clone());
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        if let Some(e) = s.entries.get_mut(&ticket) {
            e.browser = Some(browser.clone());
        }
        s.openers.insert(
            browser.identifier(),
            Opener {
                tab,
                depth: parent.depth + 1,
                ..parent
            },
        );
    });
    if tx.send(Sobytie::WebPopupCreated(ticket)).is_err() {
        bootstrap_ready(ticket, false);
        return false;
    }
    resume_if_ready(ticket);
    true
}
pub fn take_tab(ticket: u64) -> Option<Adopted> {
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        let e = s.entries.get_mut(&ticket)?;
        if e.surface != Surface::Tab || e.taken || e.closing {
            return None;
        }
        let browser = e.browser.clone()?;
        e.taken = true;
        Some(Adopted {
            tab_id: e.tab,
            browser,
            opener_tab: e.opener.tab,
            route: e.opener.route.clone(),
            private: e.opener.private,
            background: e.background,
            initial_url: e.url.clone(),
        })
    })
}
/// Native Window captions are derived only from the actual current origin,
/// never page title/userinfo/path/query. Called on CEF's UI address callback.
wrap_task! {struct RefreshPopupCaption{ticket:u64,browser:Browser}impl Task{fn execute(&self){refresh_caption(self.ticket,&self.browser);}}}
pub fn refresh_caption_later(ticket: u64, browser: &Browser) {
    let _ = post_task(
        ThreadId::UI,
        Some(&mut RefreshPopupCaption::new(ticket, browser.clone())),
    );
}
pub fn allow_notice(browser_id: i32) -> bool {
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        if s.notices
            .get(&browser_id)
            .is_some_and(|t| t.elapsed() < Duration::from_secs(3))
        {
            return false;
        }
        if s.notices.len() >= 4096 && !s.notices.contains_key(&browser_id) {
            return false;
        }
        s.notices.insert(browser_id, Instant::now());
        true
    })
}
pub fn set_locked(locked: bool) {
    let plans = STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        s.locked = locked;
        if !locked {
            return Vec::new();
        }
        s.entries
            .iter_mut()
            .filter(|(_, e)| (e.surface == Surface::Window || !e.adopted) && !e.closing)
            .map(|(ticket, e)| {
                e.closing = true;
                (*ticket, e.browser.clone())
            })
            .collect::<Vec<_>>()
    });
    for (t, b) in plans {
        if let Some(b) = b {
            if let Some(h) = b.host() {
                h.close_browser(1);
            }
        } else {
            remove(t);
        }
    }
}
pub fn refresh_caption(ticket: u64, browser: &Browser) {
    if !ui() {
        return;
    }
    let ours = STATE.with(|s| {
        s.borrow().entries.get(&ticket).is_some_and(|e| {
            e.surface == Surface::Window
                && e.browser
                    .as_ref()
                    .is_some_and(|b| b.identifier() == browser.identifier())
        })
    });
    if !ours {
        return;
    }
    let title = caption(browser);
    #[cfg(target_os = "windows")]
    {
        use windows::Win32::{
            Foundation::HWND,
            System::Threading::{GetCurrentProcessId, GetCurrentThreadId},
            UI::WindowsAndMessaging::*,
        };
        let wide = title.encode_utf16().chain(Some(0)).collect::<Vec<_>>();
        unsafe {
            let h = HWND(super::handle(browser) as usize as _);
            let mut pid = 0;
            let tid = GetWindowThreadProcessId(h, Some(&mut pid));
            if pid == GetCurrentProcessId() && tid == GetCurrentThreadId() {
                let _ = SetWindowTextW(h, windows::core::PCWSTR(wide.as_ptr()));
            }
        }
    }
    #[cfg(target_os = "linux")]
    {
        use x11rb::{
            connection::Connection,
            protocol::xproto::{AtomEnum, PropMode},
            wrapper::ConnectionExt,
        };
        if let Ok((connection, _)) = x11rb::connect(None) {
            let _ = connection.change_property8(
                PropMode::REPLACE,
                super::handle(browser),
                AtomEnum::WM_NAME,
                AtomEnum::STRING,
                title.as_bytes(),
            );
            let _ = connection.flush();
        }
    }
}
pub fn browser(ticket: u64) -> Option<Browser> {
    STATE.with(|s| {
        s.borrow()
            .entries
            .get(&ticket)
            .and_then(|e| e.browser.clone())
    })
}
pub fn window_surface(ticket: u64) -> bool {
    STATE.with(|s| {
        s.borrow()
            .entries
            .get(&ticket)
            .is_some_and(|e| e.surface == Surface::Window)
    })
}
pub fn adopted(ticket: u64) {
    STATE.with(|s| {
        if let Some(e) = s.borrow_mut().entries.get_mut(&ticket) {
            e.adopted = true;
        }
    });
    resume_if_ready(ticket);
}
pub fn bootstrap_ready(ticket: u64, ok: bool) {
    let close = STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        let e = s.entries.get_mut(&ticket)?;
        if ok {
            e.ready = true;
            None
        } else {
            e.closing = true;
            e.browser.clone()
        }
    });
    if let Some(b) = close {
        if let Some(h) = b.host() {
            h.close_browser(1);
        }
    }
    if ok {
        resume_if_ready(ticket);
    }
}
/// Browser target opener metadata may prove implicit noopener. Only that
/// native fact releases the edge; an unrelated adopted tab is ordinary again.
pub fn set_related(ticket: u64, related: bool) {
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        let alive_parent = s
            .entries
            .get(&ticket)
            .is_some_and(|e| s.openers.contains_key(&e.key.0));
        let related = related && alive_parent;
        let id = if let Some(e) = s.entries.get_mut(&ticket) {
            e.related = related;
            e.browser.as_ref().map(|b| b.identifier())
        } else {
            None
        };
        if !related {
            if let Some(o) = id.and_then(|id| s.openers.get_mut(&id)) {
                o.depth = 0;
            }
        }
    });
}
pub fn window_count() -> usize {
    STATE.with(|s| {
        s.borrow()
            .entries
            .values()
            .filter(|e| counts_budget(e.surface, e.adopted))
            .count()
    })
}
pub fn browser_ids() -> Vec<(u64, i32)> {
    STATE.with(|s| {
        s.borrow()
            .entries
            .iter()
            .filter_map(|(t, e)| e.browser.as_ref().map(|b| (*t, b.identifier())))
            .collect()
    })
}
pub fn protects(browser_id: i32) -> bool {
    STATE.with(|s| {
        s.borrow().entries.values().any(|e| {
            (blocks_sleep(e.surface, e.adopted, e.related))
                && (e.key.0 == browser_id
                    || e.browser
                        .as_ref()
                        .is_some_and(|b| b.identifier() == browser_id))
        })
    })
}
pub fn has_private() -> bool {
    STATE.with(|s| s.borrow().entries.values().any(|e| e.opener.private))
}
pub fn has_live() -> bool {
    STATE.with(|s| {
        s.borrow()
            .entries
            .values()
            .any(|e| blocks_sleep(e.surface, e.adopted, e.related))
    })
}
pub fn drained() -> bool {
    STATE.with(|s| s.borrow().entries.is_empty())
}
fn remove(ticket: u64) {
    STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        if let Some(e) = s.entries.remove(&ticket) {
            s.pending.remove(&e.key);
            if s.hosts.get(&e.opener.window).is_some_and(|h| !h.active)
                && !s
                    .entries
                    .values()
                    .any(|other| other.opener.window == e.opener.window)
            {
                s.hosts.remove(&e.opener.window);
            }
            if let Some(b) = e.browser {
                s.openers.remove(&b.identifier());
            }
        }
    });
}
pub fn before_popup_aborted(opener: i32, popup_id: i32) {
    let ticket = STATE.with(|s| s.borrow().pending.get(&(opener, popup_id)).copied());
    if let Some(t) = ticket {
        let pending = STATE.with(|s| {
            s.borrow()
                .entries
                .get(&t)
                .is_some_and(|e| e.browser.is_none())
        });
        if pending {
            remove(t);
        }
    }
}
pub fn closed(ticket: u64, browser_id: i32) {
    let host = STATE.with(|s| {
        s.borrow()
            .entries
            .get(&ticket)
            .filter(|e| {
                e.browser
                    .as_ref()
                    .is_some_and(|b| b.identifier() == browser_id)
            })
            .map(|e| e.opener.window)
    });
    if let Some(window) = host {
        let routes = STATE.with(|s| s.borrow().hosts.get(&window).map(|h| h.routes.clone()));
        if let Some(r) = routes {
            r.borrow_mut().forget_browser(browser_id);
        }
        remove(ticket);
        opener_closed(browser_id);
    }
}
pub fn opener_closed(browser_id: i32) {
    let pending = STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        s.openers.remove(&browser_id);
        s.notices.remove(&browser_id);
        let mut pending = Vec::new();
        let mut independent = Vec::new();
        for (ticket, e) in s.entries.iter_mut().filter(|(_, e)| e.key.0 == browser_id) {
            if let Some(b) = &e.browser {
                e.related = false;
                independent.push(b.identifier());
            } else {
                pending.push(*ticket);
            }
        }
        for child in independent {
            if let Some(o) = s.openers.get_mut(&child) {
                o.depth = 0;
            }
        }
        pending
    });
    for t in pending {
        remove(t);
    }
}
pub fn poll() {
    let expired = STATE.with(|s| {
        s.borrow()
            .entries
            .iter()
            .filter(|(_, e)| !e.resumed && e.created.elapsed() > PENDING_DEADLINE)
            .map(|(t, e)| (*t, e.browser.clone()))
            .collect::<Vec<_>>()
    });
    for (t, b) in expired {
        if let Some(b) = b {
            bootstrap_ready(t, false);
            if let Some(h) = b.host() {
                h.close_browser(1);
            }
        } else {
            remove(t);
        }
    }
}
pub fn close_all() {
    let plans = STATE.with(|slot| {
        let mut s = slot.borrow_mut();
        s.draining = true;
        s.entries
            .iter_mut()
            .map(|(t, e)| {
                e.closing = true;
                (*t, e.browser.clone())
            })
            .collect::<Vec<_>>()
    });
    for (t, b) in plans {
        if let Some(b) = b {
            if let Some(h) = b.host() {
                h.close_browser(1);
            }
        } else {
            remove(t);
        }
    }
}
#[cfg(target_os = "windows")]
wrap_task! {struct ClosePopup{browser:Browser,identity:i32,window:u32,surface:Surface}impl Task{fn execute(&self){
 use windows::Win32::{Foundation::HWND,System::Threading::{GetCurrentProcessId,GetCurrentThreadId},UI::WindowsAndMessaging::*};
 unsafe{let raw=super::handle(&self.browser);let h=HWND(raw as usize as _);let mut pid=0;let tid=GetWindowThreadProcessId(h,Some(&mut pid));
 let parent=GetParent(h).ok().map(|p|p.0 as usize as u32);let own=self.browser.identifier()==self.identity&&raw!=0&&raw!=self.window&&pid==GetCurrentProcessId()&&tid==GetCurrentThreadId()&&(self.surface==Surface::Window||parent==Some(self.window));
 if own{let _=DestroyWindow(h);}else{eprintln!("Native popup child close ownership refused");}}
}}}
pub fn do_close(ticket: u64, browser: &Browser) -> i32 {
    #[cfg(target_os = "windows")]
    {
        let target = STATE.with(|s| {
            s.borrow()
                .entries
                .get(&ticket)
                .filter(|e| {
                    e.browser
                        .as_ref()
                        .is_some_and(|b| b.identifier() == browser.identifier())
                })
                .map(|e| (e.opener.window, e.surface))
        });
        if let Some((window, surface)) = target {
            let _ = post_task(
                ThreadId::UI,
                Some(&mut ClosePopup::new(
                    browser.clone(),
                    browser.identifier(),
                    window,
                    surface,
                )),
            );
        } else {
            destroy_unclaimed(browser);
        }
        1
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (ticket, browser);
        0
    }
}
fn close_unclaimed(browser: &Browser) {
    if let Some(h) = browser.host() {
        h.close_browser(1);
    }
}
fn destroy_unclaimed(browser: &Browser) {
    #[cfg(target_os = "windows")]
    {
        let _ = post_task(
            ThreadId::UI,
            Some(&mut ClosePopup::new(
                browser.clone(),
                browser.identifier(),
                0,
                Surface::Window,
            )),
        );
    }
    #[cfg(not(target_os = "windows"))]
    {
        if let Some(h) = browser.host() {
            h.close_browser(1);
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn adopted_ordinary_tabs_leave_window_budget_and_verified_noopener_edge() {
        assert!(!counts_budget(Surface::Tab, true));
        assert!(counts_budget(Surface::Tab, false));
        assert!(counts_budget(Surface::Window, true));
        assert!(blocks_sleep(Surface::Tab, true, true));
        assert!(!blocks_sleep(Surface::Tab, true, false));
        assert!(blocks_sleep(Surface::Window, true, false));
        assert!(blocks_sleep(Surface::Tab, false, false));
    }
    #[test]
    fn all_native_popup_requests_use_tabs_and_dimensions_remain_bounded() {
        assert_eq!(
            surface(WindowOpenDisposition::NEW_BACKGROUND_TAB, None),
            Surface::Tab
        );
        assert_eq!(
            surface(WindowOpenDisposition::NEW_POPUP, None),
            Surface::Tab
        );
        assert_eq!(
            surface(WindowOpenDisposition::NEW_WINDOW, None),
            Surface::Tab
        );
        let popup = PopupFeatures {
            is_popup: 1,
            ..Default::default()
        };
        assert_eq!(
            surface(WindowOpenDisposition::NEW_POPUP, Some(&popup)),
            Surface::Tab
        );
        let f = PopupFeatures {
            width_set: 1,
            width: 100000,
            height_set: 1,
            height: -1,
            ..Default::default()
        };
        let r = geometry(
            Mesto {
                x: 0,
                y: 0,
                w: 800,
                h: 600,
            },
            Some(&f),
        );
        assert_eq!((r.width, r.height), (1280, 240));
    }
}
