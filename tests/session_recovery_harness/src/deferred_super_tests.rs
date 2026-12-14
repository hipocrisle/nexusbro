use crate::{
    sessiya::{Obychnaya, Sessiya},
    super_cookie_escrow::{seal, EphemeralKey, Scope},
    super_hibernation_protocol::{fully_deferred, Payload, Prepare, Scroll, Snapshot, WireKey},
    tab_routes::RouteChoice,
};

fn fixture() -> (Sessiya, Prepare, EphemeralKey) {
    let mut session = Sessiya::novaya("https://first.test");
    session.dobavit("https://second.test");
    let key = EphemeralKey::generate().unwrap();
    let request = Prepare {
        scope: Scope {
            profile_key: "a".repeat(64),
            context_key: "b".repeat(64),
            generation: 1,
            attempt: 2,
        },
        revision: 3,
        key: WireKey::new(key.wire_base64().to_string()),
    };
    (session.public_snapshot(), request, key)
}

#[test]
fn unopened_is_authenticated_and_distinct_from_empty_cookie_import() {
    let (session, request, key) = fixture();
    let original = Snapshot::unopened(&request, &key, &session).unwrap();
    let mut snapshot: Snapshot =
        serde_json::from_slice(&serde_json::to_vec(&original).unwrap()).unwrap();
    assert!(matches!(snapshot.payload(&key), Ok(Payload::Unopened)));
    assert_eq!(snapshot.session.aktivnaya, 2);
    assert_eq!(snapshot.session.vkladki[1].adres, "https://second.test");
    assert!(snapshot
        .payload(&EphemeralKey::generate().unwrap())
        .is_err());
    snapshot.scope.generation += 1;
    assert!(snapshot.payload(&key).is_err());
    snapshot.scope.generation -= 1;
    snapshot.sealed = seal(&snapshot.scope, &key, br#"{"cookies":[]}"#).unwrap();
    match snapshot.payload(&key).unwrap() {
        Payload::Cookies(cookies) => assert_eq!(cookies.counts(), (0, 0, 0)),
        Payload::Unopened => panic!("A real empty snapshot still needs the regular import path"),
    }
}

#[test]
fn unopened_rejects_live_private_pending_and_protected_rows() {
    let (session, request, key) = fixture();
    let forbidden: &[fn(&mut Obychnaya)] = &[
        |t| t.otlozhena = false,
        |t| t.browser_id = 1,
        |t| t.privatnaya = true,
        |t| t.zakreplena = true,
        |t| t.zagruzka = true,
        |t| t.memory_pending = true,
        |t| t.route_pending = true,
        |t| t.route_error = Some("unavailable".into()),
        |t| t.route = RouteChoice::Direct,
        |t| t.nazad = true,
        |t| t.vpered = true,
        |t| t.zvuk = true,
    ];
    for change in forbidden {
        let mut snapshot = Snapshot::unopened(&request, &key, &session).unwrap();
        change(&mut snapshot.session.vkladki[0]);
        assert!(Snapshot::unopened(&request, &key, &snapshot.session).is_err());
        assert!(snapshot.payload(&key).is_err());
    }
    let mut snapshot = Snapshot::unopened(&request, &key, &session).unwrap();
    snapshot.scroll.push(Scroll {
        id: 1,
        route_generation: 0,
        x: 0.,
        y: 1.,
    });
    assert!(snapshot.payload(&key).is_err());
    snapshot.session.aktivnaya = 3;
    assert!(!fully_deferred(&snapshot.session));
    snapshot.session.vkladki.clear();
    assert!(!fully_deferred(&snapshot.session));
}
