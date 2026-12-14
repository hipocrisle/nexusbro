//! Session-row work on the CEF UI thread. Browser creation may fail or wait
//! for a route. Neither case needs a speculative copy of every saved page.
use crate::sessiya::Sessiya;
use crate::tab_routes::RouteChoice;
use std::collections::HashMap;

pub(super) fn append<B, E>(
    session: &mut Sessiya,
    browsers: &mut HashMap<u64, B>,
    address: &str,
    private: bool,
    route: RouteChoice,
    background: bool,
    create: impl FnOnce(u64, &RouteChoice) -> Result<Option<B>, E>,
) -> Result<(), E> {
    // All callbacks enqueue events. Nothing else can mutate this session
    // between reading the next id and committing the row on this thread.
    let browser = create(session.sleduyushchaya, &route)?;
    let selected = session.aktivnaya;
    let id = session.dobavit(address);
    let tab = session.vkladki.last_mut().expect("dobavit appends one tab");
    tab.privatnaya = private;
    tab.route = route;
    if background {
        session.aktivnaya = selected;
    }
    if let Some(browser) = browser {
        browsers.insert(id, browser);
    }
    // Ok(None) commits an unresolved row for route_tick to retry.
    Ok(())
}

#[derive(Default)]
pub(super) struct Maintenance {
    settled: bool,
}

impl Maintenance {
    pub fn invalidate(&mut self) {
        self.settled = false;
    }

    /// Take the previous result. Any early return (shutdown, hibernation,
    /// error) leaves a full pass pending on the next normal turn.
    pub fn begin(&mut self, events: bool, pending: bool) -> bool {
        !std::mem::take(&mut self.settled) || events || pending
    }

    /// Run after route changes, incoming commands, close callbacks and focus.
    /// A browser id is immutable for a given browser. A missing live browser,
    /// unlike a deferred row, must retry even when no new events arrive.
    pub fn finish(
        &mut self,
        session: &mut Sessiya,
        refresh: bool,
        mut identity: impl FnMut(u64) -> Option<i32>,
    ) -> bool {
        self.settled = true;
        if !refresh {
            return false;
        }
        let mut changed = false;
        for tab in &mut session.vkladki {
            let id = identity(tab.id).unwrap_or(0);
            if tab.browser_id != id {
                tab.browser_id = id;
                changed = true;
            }
            if id == 0 && !tab.route_pending {
                if tab.route_error.is_some() {
                    if tab.zagruzka {
                        tab.zagruzka = false;
                        changed = true;
                    }
                } else if !tab.otlozhena {
                    self.settled = false;
                }
            }
        }
        changed
    }
}
