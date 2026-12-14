use crate::{
    sessiya::Sessiya,
    tab_routes::{ConnectionId, RouteChoice},
    tab_rows::{append, Maintenance},
};
use std::collections::HashMap;

fn route() -> RouteChoice {
    RouteChoice::Connection {
        id: ConnectionId::parse("test-route").unwrap(),
    }
}

#[test]
fn rejected_create_leaves_no_row_or_route_for_the_reused_id() {
    let mut s = Sessiya::novaya("https://first.test");
    let before = serde_json::to_string(&s).unwrap();
    let mut browsers = HashMap::new();
    let id = s.sleduyushchaya;
    let result = append(
        &mut s,
        &mut browsers,
        "https://failed.test",
        true,
        route(),
        false,
        |requested, choice| {
            assert_eq!(requested, id);
            assert_eq!(choice, &route());
            Err("failed")
        },
    );
    assert!(result.is_err());
    assert_eq!(before, serde_json::to_string(&s).unwrap());
    assert!(browsers.is_empty());
    append(
        &mut s,
        &mut browsers,
        "about:blank",
        false,
        RouteChoice::Inherit,
        false,
        |requested, choice| {
            assert_eq!(requested, id);
            assert_eq!(choice, &RouteChoice::Inherit);
            Ok::<_, ()>(Some(7))
        },
    )
    .unwrap();
    assert_eq!(s.aktivnaya, id);
    assert_eq!(s.vkladki.last().unwrap().route, RouteChoice::Inherit);
    assert_eq!(browsers[&id], 7);
}

#[test]
fn background_waits_for_route_then_reconciles_close_sleep_and_wake() {
    let mut s = Sessiya::novaya("https://first.test");
    let selected = s.aktivnaya;
    let id = s.sleduyushchaya;
    let mut browsers = HashMap::from([(selected, 5)]);
    append(
        &mut s,
        &mut browsers,
        "https://second.test",
        true,
        route(),
        true,
        |requested, choice| {
            assert_eq!(requested, id);
            assert_eq!(choice, &route());
            Ok::<_, ()>(None)
        },
    )
    .unwrap();
    assert_eq!(selected, s.aktivnaya);
    assert_eq!(s.vkladki[1].route, route());
    assert!(s.vkladki[1].privatnaya);
    let mut rows = Maintenance::default();
    assert!(rows.begin(false, false));
    assert!(rows.finish(&mut s, true, |id| browsers.get(&id).copied()));
    assert!(rows.begin(false, false), "native route still unresolved");
    browsers.insert(id, 9);
    assert!(rows.finish(&mut s, true, |id| browsers.get(&id).copied()));
    assert_eq!(s.vkladki[1].browser_id, 9);
    assert!(!rows.begin(false, false));
    assert!(!rows.finish(&mut s, false, |_| panic!("unexpected lookup")));
    assert!(
        rows.begin(false, true),
        "pending command even with no events"
    );
    assert!(!rows.finish(&mut s, true, |id| browsers.get(&id).copied()));
    assert!(rows.begin(true, false), "OnBeforeClose");
    browsers.remove(&id);
    s.vkladki[1].otlozhena = true;
    assert!(rows.finish(&mut s, true, |id| browsers.get(&id).copied()));
    assert_eq!(s.vkladki[1].browser_id, 0);
    assert!(!rows.begin(false, false));
    assert!(!rows.finish(&mut s, false, |_| panic!("unexpected lookup")));
    assert!(rows.begin(true, false), "wake");
    s.vkladki[1].otlozhena = false;
    browsers.insert(id, 12);
    assert!(rows.finish(&mut s, true, |id| browsers.get(&id).copied()));
    assert_eq!(s.vkladki[1].browser_id, 12);
    assert_eq!(s.vkladki[1].route, route());
}

#[test]
fn interrupted_pass_and_lock_invalidate_idle_state() {
    let mut s = Sessiya::novaya("https://first.test");
    s.vkladki[0].route_error = Some("unavailable".into());
    let mut rows = Maintenance::default();
    assert!(rows.begin(false, false));
    assert!(rows.finish(&mut s, true, |_| None));
    assert!(!s.vkladki[0].zagruzka);
    assert!(!rows.begin(false, false));
    // Early return for hibernation/shutdown without finish.
    assert!(rows.begin(false, false));
    assert!(!rows.finish(&mut s, true, |_| None));
    rows.invalidate();
    assert!(rows.begin(false, false));
}

#[test]
fn saved_pages_before_after() {
    // v0.2.42 deep-cloned the whole session before appending, and looked up
    // every row's browser on every tick. Use the same input for both paths.
    let mut s = Sessiya::novaya("https://fixture.test/page");
    for _ in 1..1000 {
        s.dobavit("https://fixture.test/page");
    }
    let browsers: HashMap<u64, i32> = (1..=24).map(|id| (id, id as i32)).collect();
    for tab in &mut s.vkladki {
        tab.otlozhena = !browsers.contains_key(&tab.id);
        tab.ikonka = Some("x".repeat(1024));
    }
    s.aktivnaya = 1;

    let mut legacy = s.clone();
    let mut rows = Maintenance::default();
    let (mut old_lookups, mut new_lookups) = (0, 0);
    for _ in 0..100 {
        for tab in &mut legacy.vkladki {
            old_lookups += 1;
            tab.browser_id = browsers.get(&tab.id).copied().unwrap_or(0);
        }
        let refresh = rows.begin(false, false);
        rows.finish(&mut s, refresh, |id| {
            new_lookups += 1;
            browsers.get(&id).copied()
        });
    }
    assert_eq!(old_lookups, 100_000);
    assert_eq!(new_lookups, 1000);
    assert_eq!(
        serde_json::to_string(&legacy).unwrap(),
        serde_json::to_string(&s).unwrap()
    );

    // Count only pre-existing payload bytes whose backing allocations changed.
    // The old strings stay alive until all copies have been made. Exclude row
    // vectors, allocator metadata, CEF and the newly appended page.
    fn payloads(s: &Sessiya) -> Vec<(*const u8, usize)> {
        s.vkladki
            .iter()
            .flat_map(|t| [&t.adres, &t.zagolovok, t.ikonka.as_ref().unwrap()])
            .map(|v| (v.as_ptr(), v.len()))
            .collect()
    }
    let replaced = |before: Vec<_>, after: Vec<_>| {
        before
            .into_iter()
            .zip(after)
            .filter_map(|((old, n), (new, _))| (old != new).then_some(n))
            .sum::<usize>()
    };
    let original = payloads(&legacy);
    let mut next = legacy.clone();
    next.dobavit("about:blank");
    legacy = next;
    let original_new = payloads(&s);
    let mut browsers = browsers;
    append(
        &mut s,
        &mut browsers,
        "about:blank",
        false,
        RouteChoice::Inherit,
        false,
        |_, _| Ok::<_, ()>(Some(25)),
    )
    .unwrap();
    // Discard the newly opened row to inspect just the previous 1000.
    legacy.vkladki.pop();
    s.vkladki.pop();
    let old = replaced(original, payloads(&legacy));
    let new = replaced(original_new, payloads(&s));
    assert!(old >= 1_024_000);
    assert_eq!(new, 0);
    println!("browser lookups {old_lookups} -> {new_lookups}, copied existing string bytes {old} -> {new}");
}
