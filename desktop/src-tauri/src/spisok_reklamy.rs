//! База рекламных, следящих и вредоносных узлов + пользовательские правила.
//!
//! Совпадение по хвосту имени: `ads.example.com` поймает и `a.ads.example.com`,
//! но не поймает `notads.example.com`. Белый список (исключения пользователя)
//! имеет наивысший приоритет и отменяет блокировку на выбранном домене.

use std::collections::HashSet;
use std::sync::{OnceLock, RwLock};

/// Стандартный список: рекламные сети, трекеры, тизерки, пуш-спам и криптомайнеры.
/// Без «серых» доменов логина, оплаты, банков и поиска.
pub const SPISOK: &[&str] = &[
    // ── Реклама и промо Яндекса ──
    "yabs.yandex.ru",
    "an.yandex.ru",
    "ads.yandex.ru",
    "advertising.yandex.ru",
    "an.yandex.com",
    "yandexwebcache.net",
    "strm.yandex.ru",
    "mc.yandex.ru",
    "mc.yandex.com",
    "mc.yandex.by",
    "mc.yandex.kz",
    "metrika.yandex.ru",
    "awaps.yandex.ru",
    "bs.yandex.ru",
    "kiks.yandex.ru",
    "adfox.ru",
    "ads.adfox.ru",
    "banners.adfox.ru",
    // ── Реклама и счётчики РФ / СНГ ──
    "ad.adriver.ru",
    "adriver.ru",
    "adv.mail.ru",
    "ad.mail.ru",
    "rb.mail.ru",
    "r.mail.ru",
    "rs.mail.ru",
    "top-fwz1.mail.ru",
    "target.my.com",
    "tracker.my.com",
    "counter.rambler.ru",
    "top100.rambler.ru",
    "ad.rambler.ru",
    "dsp-rambler.ru",
    "smi2.ru",
    "smi2.net",
    "luckyads.pro",
    "relap.io",
    "mediametrics.ru",
    "x01.aidata.io",
    "onetag-sys.com",
    "mgid.com",
    "marketgid.com",
    "lentainform.com",
    "directadvert.ru",
    "teasernet.com",
    "bodyclick.net",
    "tizerlady.ru",
    "visitweb.com",
    "adlabs.ru",
    "soloway.ru",
    "betweenx.com",
    "betweendigital.com",
    "hybrid.ai",
    "buzzoola.com",
    "nativeroll.tv",
    "pladform.ru",
    "videonow.ru",
    "viqeo.tv",
    "recreativ.ru",
    "begun.ru",
    "sape.ru",
    "kadam.net",
    "clickadu.com",
    "propellerads.com",
    "propellerclick.com",
    "popads.net",
    "popcash.net",
    "exoclick.com",
    "juicyads.com",
    "trafficjunky.net",
    "adsterra.com",
    "hilltopads.net",
    "pushwoosh.com",
    "gravitec.net",
    "sendpulse.com",
    "onesignal.com",
    "webpushs.com",
    "counter.yadro.ru",
    "tns-counter.ru",
    "mediascope.net",
    "openstat.net",
    "spylog.com",
    "liveinternet.ru",
    // ── Рекламные сети и трекеры Google ──
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "adservice.google.com",
    "adservice.google.ru",
    "pagead2.googlesyndication.com",
    "tpc.googlesyndication.com",
    "fundingchoicesmessages.google.com",
    "google-analytics.com",
    "analytics.google.com",
    "googletagmanager.com",
    "googletagservices.com",
    "imasdk.googleapis.com",
    // ── Крупные зарубежные рекламные сети и RTB ──
    "adnxs.com",
    "adsrvr.org",
    "criteo.com",
    "criteo.net",
    "taboola.com",
    "outbrain.com",
    "pubmatic.com",
    "rubiconproject.com",
    "openx.net",
    "casalemedia.com",
    "sharethrough.com",
    "smartadserver.com",
    "teads.tv",
    "33across.com",
    "bidswitch.net",
    "amazon-adsystem.com",
    "advertising.com",
    "adroll.com",
    "adform.net",
    "adtech.de",
    "adtechus.com",
    "adsafeprotected.com",
    "doubleverify.com",
    "moatads.com",
    "indexww.com",
    "lijit.com",
    "sovrn.com",
    "yieldmo.com",
    "triplelift.com",
    "media.net",
    "contextweb.com",
    "gumgum.com",
    "spotxchange.com",
    "spotx.tv",
    "springserve.com",
    "revcontent.com",
    "zemanta.com",
    "nativo.com",
    "mediavine.com",
    "adthrive.com",
    "ezoic.net",
    "buysellads.com",
    "carbonads.net",
    "flashtalking.com",
    "serving-sys.com",
    "sizmek.com",
    "quantcount.com",
    "quantserve.com",
    "scorecardresearch.com",
    "bluekai.com",
    "krxd.net",
    "demdex.net",
    "omtrdc.net",
    "everesttech.net",
    "rlcdn.com",
    "tapad.com",
    "exelator.com",
    "agkn.com",
    "eyeota.net",
    "lotame.com",
    "crwdcntrl.net",
    "liadm.com",
    "id5-sync.com",
    "uidapi.com",
    "pippio.com",
    "turn.com",
    "mathtag.com",
    "mediamath.com",
    "mookie1.com",
    "rfihub.com",
    "simpli.fi",
    "stackadapt.com",
    "zemanta.net",
    "chartbeat.com",
    "chartbeat.net",
    "parsely.com",
    "kissmetrics.com",
    // ── Слежка соцсетей и мобильная атрибуция ──
    "connect.facebook.net",
    "pixel.facebook.com",
    "an.facebook.com",
    "ads.twitter.com",
    "static.ads-twitter.com",
    "analytics.twitter.com",
    "analytics.tiktok.com",
    "ads.tiktok.com",
    "business-api.tiktok.com",
    "ads.linkedin.com",
    "px.ads.linkedin.com",
    "snap.licdn.com",
    "ct.pinterest.com",
    "trk.pinterest.com",
    "tr.snapchat.com",
    "sc-static.net",
    "ads.reddit.com",
    "alb.reddit.com",
    "bat.bing.com",
    "ads.yahoo.com",
    "analytics.yahoo.com",
    "branch.io",
    "app.link",
    "appsflyer.com",
    "adjust.com",
    "kochava.com",
    "singular.net",
    // ── Поведенческая аналитика и телеметрия ──
    "hotjar.com",
    "hotjar.io",
    "mixpanel.com",
    "segment.io",
    "segment.com",
    "amplitude.com",
    "heap.io",
    "heapanalytics.com",
    "fullstory.com",
    "mouseflow.com",
    "crazyegg.com",
    "clarity.ms",
    "inspectlet.com",
    "logrocket.com",
    "logrocket.io",
    "smartlook.com",
    "sentry.io",
    "bugsnag.com",
    "newrelic.com",
    "nr-data.net",
    "bam.nr-data.net",
    "datadoghq.com",
    "browser-intake-datadoghq.com",
    // ── Криптомайнеры в браузере ──
    "coinhive.com",
    "coin-hive.com",
    "authedmine.com",
    "cryptoloot.pro",
    "webminepool.com",
    "minero.cc",
];

/// Дополнительный слой «Строгий режим»: A/B-тесты, маркетинг-чаты,
/// куки-баннеры/CMP-трекеры и расширенная телеметрия.
pub const SPISOK_STROGIJ: &[&str] = &[
    "optimizely.com",
    "cdn.optimizely.com",
    "vwo.com",
    "dev.visualwebsiteoptimizer.com",
    "abtasty.com",
    "kameleoon.eu",
    "hubspot.com",
    "js.hs-scripts.com",
    "js.hs-analytics.net",
    "js.hsadspixel.net",
    "track.hubspot.com",
    "marketo.net",
    "munchkin.marketo.net",
    "pardot.com",
    "pi.pardot.com",
    "klaviyo.com",
    "static.klaviyo.com",
    "braze.com",
    "braze.eu",
    "cdn.cookielaw.org",
    "geolocation.onetrust.com",
    "consent.cookiebot.com",
    "consent.trustarc.com",
    "cdn.quantummetric.com",
    "cdn.pendo.io",
    "data.pendo.io",
    "cdn.walkme.com",
    "widget.intercom.io",
    "api-iam.intercom.io",
    "js.driftt.com",
    "jivosite.com",
    "code.jivo.ru",
    "carrotquest.io",
    "cdn.carrotquest.app",
    "roistat.com",
    "cloud.roistat.com",
    "calltouch.ru",
    "mod.calltouch.ru",
    "comagic.ru",
    "app.comagic.ru",
    "mango-office.ru",
    "widgets.mango-office.ru",
    "flocktory.com",
    "api.flocktory.com",
    "mindbox.ru",
    "api.mindbox.ru",
    "retailrocket.ru",
    "cdn.retailrocket.net",
    "diginetica.net",
    "stats.vk-portal.net",
    "top-fwz1.mail.ru",
];

/// Рекламные ПУТИ внутри сайта. ⛔ Смотрим их только у вызовов страницы
/// (`borba_s_reklamoy.rs`), и НИКОГДА — у документа верхней навигации:
/// `yandex.ru/ads/...` — реклама, а сам yandex.ru обязан открываться.
pub const PUTI: &[&str] = &[
    "/ads/", "/advert", "/adv/", "/banners/", "/promo/", "/pagead/",
    "/adserver", "/adsense", "/gampad", "/doubleclick", "/yabs/",
    "/adsystem/", "/adservice/", "/prebid", "/hb-bid", "/rtb/",
];

/// Параметры адреса, которые есть ТОЛЬКО у рекламных и следящих вызовов.
/// (utm_* не берём в стандартном режиме: их ставят и обычные ссылки.)
pub const ZAPRESHCHENNYE_PARAMETRY: &[(&str, &str)] = &[
    ("ad_type", ""), ("adtype", ""), ("ad_unit", ""), ("adunit", ""),
    ("gclid", ""), ("yclid", ""), ("fbclid", ""), ("ttclid", ""),
    ("msclkid", ""), ("twclid", ""), ("rb_clickid", ""),
    ("adv_id", ""), ("banner_id", ""), ("clickid", ""),
];

/// Дополнительные трекинговые параметры для строгого режима (только для фоновых ресурсов,
/// никогда для документа верхней навигации).
pub const ZAPRESHCHENNYE_PARAMETRY_STROGIE: &[(&str, &str)] = &[
    ("utm_source", ""), ("utm_medium", ""), ("utm_campaign", ""),
    ("mc_eid", ""), ("fbp", ""),
];

/// Точечные правила «содержит в адресе → отменить» для вызовов со своего домена.
pub const PUTI_VYZOVA: &[&str] = &[
    "/promo/p.gif",
    "/promo.png",
    "/promo.gif",
    "/ads/banner",
    "/banner.gif",
    "/banner.png",
    "/pagead/",
    "/adunit=",
    "/ad_unit=",
    "/click?",
    "/clck?",
    "/track?",
    "/pixel?",
    "/counter?",
    "/metrika?",
    "ad_type=",
    "adtype=",
    "adv_id=",
    "banner_id=",
    "clickid=",
    "adunit=",
    "yclid=",
    "gclid=",
    "fbclid=",
];

#[derive(Default)]
struct PolzovatelPravila {
    strogij: bool,
    isklyucheniya: HashSet<String>,
    chernyj: HashSet<String>,
}

static PRAVILA: OnceLock<RwLock<PolzovatelPravila>> = OnceLock::new();

fn hranilishche() -> &'static RwLock<PolzovatelPravila> {
    PRAVILA.get_or_init(|| RwLock::new(PolzovatelPravila::default()))
}

/// Нормализовать пользовательский ввод до чистого доменного имени.
pub fn normalizovat_domen(raw: &str) -> Option<String> {
    let s = raw.trim();
    if s.is_empty() || s.len() > 255 {
        return None;
    }
    let host = if s.contains("://") {
        reqwest::Url::parse(s).ok()?.host_str()?.to_owned()
    } else {
        s.split('/').next()?.split(':').next()?.to_owned()
    };
    let clean = host
        .trim()
        .trim_start_matches("*.")
        .trim_start_matches('.')
        .trim_end_matches('.')
        .to_ascii_lowercase();
    if clean.is_empty()
        || clean.len() > 253
        || !clean.contains('.')
        || clean.contains("..")
        || !clean
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'.')
    {
        return None;
    }
    if clean
        .split('.')
        .any(|label| label.is_empty() || label.starts_with('-') || label.ends_with('-'))
    {
        return None;
    }
    Some(clean)
}

/// Применить настройки фильтрации (вызывается при старте и после сохранения настроек).
pub fn obnovit_pravila(uroven: &str, isklyucheniya: &[String], chernyj: &[String]) {
    let Ok(mut p) = hranilishche().write() else {
        return;
    };
    p.strogij = uroven == "strogij";
    p.isklyucheniya = isklyucheniya
        .iter()
        .filter_map(|s| normalizovat_domen(s))
        .take(500)
        .collect();
    p.chernyj = chernyj
        .iter()
        .filter_map(|s| normalizovat_domen(s))
        .take(500)
        .collect();
}

pub fn strogij_rezhim() -> bool {
    hranilishche().read().map(|p| p.strogij).unwrap_or(false)
}

fn sovpadaet_s_naborom(host: &str, set: &HashSet<String>) -> bool {
    if set.is_empty() {
        return false;
    }
    let h = host.trim_end_matches('.').to_ascii_lowercase();
    if set.contains(&h) {
        return true;
    }
    let mut rest = h.as_str();
    while let Some((_, tail)) = rest.split_once('.') {
        if set.contains(tail) {
            return true;
        }
        rest = tail;
    }
    false
}

/// Входит ли домен (или его родительский домен) в белый список пользователя.
pub fn v_isklyucheniyah(host: &str) -> bool {
    if host.is_empty() {
        return false;
    }
    hranilishche()
        .read()
        .map(|p| sovpadaet_s_naborom(host, &p.isklyucheniya))
        .unwrap_or(false)
}

pub fn v_chernom(host: &str) -> bool {
    if host.is_empty() {
        return false;
    }
    hranilishche()
        .read()
        .map(|p| sovpadaet_s_naborom(host, &p.chernyj))
        .unwrap_or(false)
}

/// Общее число активных доменных правил (встроенные + строгий слой + свои).
pub fn vsego_pravil() -> usize {
    let (strogij, custom) = hranilishche()
        .read()
        .map(|p| (p.strogij, p.chernyj.len()))
        .unwrap_or((false, 0));
    SPISOK.len() + if strogij { SPISOK_STROGIJ.len() } else { 0 } + custom
}

/// Правила для страницы: те, что реально включены.
pub fn pravila_vyzova_json() -> String {
    serde_json::to_string(PUTI_VYZOVA).unwrap_or_else(|_| "[]".into())
}

fn najti_v_spiske(h: &str, list: &[&'static str]) -> Option<&'static str> {
    list.iter()
        .copied()
        .find(|p| h == *p || (h.len() > p.len() && h.ends_with(*p) && h.as_bytes()[h.len() - p.len() - 1] == b'.'))
}

/// Поймать рекламный узел по хвосту имени (с учётом белого/чёрного списка и уровня).
pub fn reklamnyj_host(host: &str) -> Option<&'static str> {
    let h = host.trim_end_matches('.').to_ascii_lowercase();
    if h.is_empty() {
        return None;
    }
    if v_isklyucheniyah(&h) {
        return None;
    }
    if v_chernom(&h) {
        return Some("пользовательский список");
    }
    if let Some(hit) = najti_v_spiske(&h, SPISOK) {
        return Some(hit);
    }
    if strogij_rezhim() {
        return najti_v_spiske(&h, SPISOK_STROGIJ);
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizovat_domen_strips_scheme_path_and_rejects_junk() {
        assert_eq!(normalizovat_domen("https://WWW.Example.COM/path?a=1").as_deref(), Some("www.example.com"));
        assert_eq!(normalizovat_domen("*.sub.bank.ru.").as_deref(), Some("sub.bank.ru"));
        assert_eq!(normalizovat_domen("localhost"), None);
        assert_eq!(normalizovat_domen("bad host.com"), None);
        assert_eq!(normalizovat_domen(""), None);
    }

    #[test]
    fn allowlist_overrides_builtin_and_strict_adds_extra_layer() {
        obnovit_pravila("standart", &["doubleclick.net".into()], &["custom-tracker.test".into()]);
        assert_eq!(reklamnyj_host("stats.doubleclick.net"), None);
        assert_eq!(reklamnyj_host("sub.custom-tracker.test"), Some("пользовательский список"));
        assert_eq!(reklamnyj_host("cdn.optimizely.com"), None);
        assert!(v_isklyucheniyah("a.doubleclick.net"));

        obnovit_pravila("strogij", &[], &[]);
        assert_eq!(reklamnyj_host("cdn.optimizely.com"), Some("optimizely.com"));
        assert_eq!(reklamnyj_host("stats.doubleclick.net"), Some("doubleclick.net"));
        // Reset back to default state for other tests in same process.
        obnovit_pravila("standart", &[], &[]);
    }
}
