import Vybor from "./Vybor";
import { useEffect, useMemo, useRef, useState } from "react";
import Icon from "./Icons";
import ProtectionRulesTab, { hostMatchesList, normalizeDomainInput } from "./ProtectionRulesTab";
import "./protectionWorkspace.css";
export type Zhurnal = { vklyuchena: boolean; zarezano: number; udaleny_elementy?:number; propushcheno: number; pravila_vsego: number; summy: [string, number][]; zapisi: { domen: string; pravilo: string; metod: string; vremya_ms: number;kolichestvo?:number }[] };
type Opisanie = { servis: string; kategoriya: string; zachem: string };
const ads = "Реклама", stats = "Аналитика", social = "Социальные сети", telemetry = "Диагностика", tags = "Управление тегами";
const catalog: [string[], string, string, string][] = [
  [["doubleclick.net","googlesyndication.com","googleadservices.com","adservice.google.com","pagead2.googlesyndication.com","googletagservices.com"],"Google Ads / DoubleClick",ads,"Показ рекламы, рекламные аукционы и измерение эффективности объявлений."],
  [["google-analytics.com","analytics.google.com"],"Google Analytics",stats,"Сбор статистики посещений и действий на сайтах."],
  [["googletagmanager.com"],"Google Tag Manager",tags,"Загрузка тегов аналитики и рекламы. Не каждый тег является рекламой."],
  [["mc.yandex.ru"],"Яндекс Метрика",stats,"Счётчик посещений и событий, аналитика поведения на сайте."],
  [["an.yandex.ru"],"Рекламная сеть Яндекса",ads,"Запросы к рекламной сети и её рекламным материалам."],
  [["adfox.ru","ads.adfox.ru"],"Adfox",ads,"Управление показами рекламы и рекламными кампаниями."],
  [["top-fwz1.mail.ru"],"Счётчик Mail.ru",stats,"Статистика посещаемости и аудитории сайтов."],
  [["ad.mail.ru","rb.mail.ru"],"Реклама Mail.ru",ads,"Показ и измерение рекламы рекламной сети."],
  [["counter.rambler.ru","top100.rambler.ru"],"Рамблер / Топ-100",stats,"Счётчик посещаемости и статистика аудитории."],
  [["smi2.ru"],"СМИ2",ads,"Сеть новостных рекомендаций и рекламных переходов."],
  [["luckyads.pro"],"LuckyAds",ads,"Рекламные рекомендации и продвижение материалов."],
  [["relap.io"],"Relap",ads,"Рекомендации материалов и рекламные блоки."],
  [["adnxs.com"],"AppNexus / Xandr",ads,"Рекламные аукционы, подбор и показ объявлений."],
  [["adsrvr.org"],"The Trade Desk",ads,"Рекламная платформа: подбор аудитории и измерение рекламы."],
  [["criteo.com","criteo.net"],"Criteo",ads,"Персонализированная реклама и повторный показ объявлений."],
  [["taboola.com"],"Taboola",ads,"Рекламные рекомендации материалов и объявлений."],
  [["outbrain.com"],"Outbrain",ads,"Рекомендации и продвижение рекламных материалов."],
  [["pubmatic.com"],"PubMatic",ads,"Автоматизированная продажа и показ рекламы."],
  [["rubiconproject.com"],"Rubicon Project",ads,"Рекламная биржа и аукционы рекламных мест."],
  [["openx.net"],"OpenX",ads,"Рекламная биржа и подбор объявлений."],
  [["casalemedia.com"],"Casale Media",ads,"Рекламная биржа и доставка объявлений."],
  [["sharethrough.com"],"Sharethrough",ads,"Рекламная платформа для размещения объявлений."],
  [["smartadserver.com"],"Smart AdServer",ads,"Сервер показа и измерения рекламы."],
  [["teads.tv"],"Teads",ads,"Рекламная платформа, в том числе видеореклама."],
  [["33across.com"],"33Across",ads,"Рекламная платформа и работа с рекламной аудиторией."],
  [["bidswitch.net"],"BidSwitch",ads,"Обмен запросами между участниками рекламных аукционов."],
  [["connect.facebook.net"],"Meta / Facebook",social,"Загрузка социальных и измерительных скриптов. Блокировка может затронуть виджеты."],
  [["ads.twitter.com"],"Реклама Twitter / X",ads,"Рекламные запросы и измерение кампаний."],
  [["analytics.tiktok.com"],"Аналитика TikTok",stats,"Измерение событий и эффективности рекламных переходов."],
  [["ads.tiktok.com"],"Реклама TikTok",ads,"Запросы к рекламной платформе TikTok."],
  [["scorecardresearch.com"],"ScorecardResearch",stats,"Измерение аудитории и посещаемости."],
  [["quantserve.com"],"Quantcast",stats,"Измерение аудитории и рекламная аналитика."],
  [["hotjar.com"],"Hotjar",stats,"Аналитика поведения пользователей и взаимодействия со страницей."],
  [["mixpanel.com"],"Mixpanel",stats,"Продуктовая аналитика: события и действия пользователей."],
  [["segment.io"],"Segment",stats,"Сбор и передача событий в системы аналитики."],
  [["amplitude.com"],"Amplitude",stats,"Продуктовая аналитика и измерение пользовательских событий."],
  [["branch.io"],"Branch",stats,"Измерение переходов и источников привлечения пользователей."],
  [["appsflyer.com"],"AppsFlyer",stats,"Атрибуция установок, переходов и рекламных кампаний."],
  [["adjust.com"],"Adjust",stats,"Атрибуция и измерение рекламных кампаний."],
  [["sentry.io"],"Sentry",telemetry,"Отчёты об ошибках приложения. Это техническая телеметрия, а не рекламный баннер."],
  [["bugsnag.com"],"Bugsnag",telemetry,"Отправка отчётов об ошибках и сбоях сайта."],
  [["newrelic.com","nr-data.net"],"New Relic",telemetry,"Мониторинг производительности и техническая телеметрия."],
];
export function opisanie(rule: string): Opisanie {
  const row = catalog.find(([rules]) => rules.some(domain=>rule===domain||rule.endsWith("."+domain)));
  return row ? { servis: row[1], kategoriya: row[2], zachem: row[3] } : { servis: rule, kategoriya: "Другие сервисы", zachem: "Сработало правило защиты; точная причина и источник указаны в событии." };
}
export type ProtectionRulesPatch = { reklama_uroven?: string; reklama_isklyucheniya?: string[]; reklama_chernyj?: string[] };
export default function Blokirovki({
  journal,
  name,
  onClose,
  currentHost = "",
  level = "standart",
  allowlist = [],
  blocklist = [],
  onUpdateRules,
}: {
  journal: Zhurnal;
  name: string;
  onClose: () => void;
  currentHost?: string;
  level?: string;
  allowlist?: string[];
  blocklist?: string[];
  onUpdateRules?: (patch: ProtectionRulesPatch, reloadCurrent?: boolean) => Promise<void>;
}) {
  const workspace = useRef<HTMLElement>(null);
  useEffect(() => {
    const previous = document.activeElement;
    workspace.current?.focus();
    return () => { if (previous instanceof HTMLElement && previous.isConnected) previous.focus(); };
  }, []);
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [view, setView] = useState<"summary" | "events" | "rules">("summary");
  const [busy, setBusy] = useState(false);
  const normalizedHost = normalizeDomainInput(currentHost);
  const hostPaused = !!normalizedHost && hostMatchesList(normalizedHost, allowlist);
  async function applyRules(patch: ProtectionRulesPatch, reloadCurrent = false) {
    if (!onUpdateRules || busy) return;
    setBusy(true);
    try { await onUpdateRules(patch, reloadCurrent); } finally { setBusy(false); }
  }
  async function toggleCurrentHost() {
    if (!normalizedHost) return;
    if (hostPaused) {
      await applyRules({ reklama_isklyucheniya: allowlist.filter(d => !(normalizedHost === d || normalizedHost.endsWith("." + d))) }, true);
    } else {
      await applyRules({ reklama_isklyucheniya: [...new Set([...allowlist, normalizedHost])], reklama_chernyj: blocklist.filter(d => d !== normalizedHost) }, true);
    }
  }
  async function allowDomain(domain: string) {
    const d = normalizeDomainInput(domain);
    if (!d || allowlist.includes(d)) return;
    await applyRules({ reklama_isklyucheniya: [...allowlist, d], reklama_chernyj: blocklist.filter(x => x !== d) }, false);
  }
  const services = useMemo(() => {
    const grouped = new Map<string, Opisanie & { count: number; rules: string[]; domains: string[] }>();
    for (const entry of journal.zapisi ?? []) {
      const info = opisanie(entry.domen), prior = grouped.get(info.servis);
      grouped.set(info.servis, {
        ...info, count: (entry.kolichestvo ?? 1) + (prior?.count ?? 0),
        rules: [...new Set([...(prior?.rules ?? []), entry.pravilo])],
        domains: [...new Set([...(prior?.domains ?? []), entry.domen])],
      });
    }
    return [...grouped.values()].sort((a, b) => b.count - a.count);
  }, [journal.zapisi]);
  const fits = (info: Opisanie, text: string) => (!category || category === info.kategoriya)
    && (info.servis + " " + text).toLocaleLowerCase().includes(search.trim().toLocaleLowerCase());
  const visibleServices = services.filter(s => fits(s, s.domains.join(" ") + " " + s.rules.join(" ")));
  const visibleEvents = journal.zapisi.filter(r => fits(opisanie(r.domen), r.domen + " " + r.pravilo));
  const empty = view === "summary" ? !visibleServices.length : !visibleEvents.length;
  const hasEvents = journal.zapisi.length > 0;
  return <div className="protection-workspace-backdrop"><section ref={workspace} tabIndex={-1} className="protection-workspace" role="dialog" aria-modal="true" aria-label="Защита супер-вкладки" onKeyDown={e => {
    if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); e.stopPropagation(); onClose(); }
    if (e.key === "Tab" && !e.defaultPrevented) {
      const controls = [...(workspace.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), summary, [tabindex="0"]') ?? [])].filter(el => el.getClientRects().length);
      const first = controls[0], last = controls[controls.length - 1];
      if (first && e.shiftKey && (document.activeElement === first || document.activeElement === workspace.current)) { e.preventDefault(); last.focus(); }
      else if (first && !e.shiftKey && (document.activeElement === last || document.activeElement === workspace.current)) { e.preventDefault(); first.focus(); }
    }
  }}>
    <header className="protection-workspace-header">
      <div><p className="protection-scope">Супервкладка «{name}»</p><h1>Защита и блокировки</h1></div>
      <button type="button" className="icon-button" aria-label="Закрыть журнал защиты" title="Закрыть · Esc" onClick={onClose}><Icon name="close" /></button>
    </header>
    <div className="protection-workspace-body">
      <div className="protection-page-heading"><div><h2>Что остановила защита</h2><p>Все вкладки супервкладки «{name}» за текущий запуск.</p></div>
        <span className={"protection-state" + (journal.vklyuchena ? " enabled" : "")}><Icon name="shield" size={15}/>{journal.vklyuchena ? "Блокировка включена" : "Блокировка выключена"}</span>
      </div>
      <div className="protection-statistics" aria-label="Статистика защиты">
        <div><strong>{journal.zarezano.toLocaleString()}</strong><span>Заблокировано запросов</span></div>
        <div><strong>{(journal.udaleny_elementy ?? 0).toLocaleString()}</strong><span>Убрано элементов страницы</span></div>
        <div><strong>{journal.propushcheno.toLocaleString()}</strong><span>Пропущено соединений</span></div>
      </div>
      <p className="protection-scope-note">Запросы и убранные элементы считаются отдельно. Активно правил фильтрации: {journal.pravila_vsego.toLocaleString()} ({level === "strogij" ? "строгий режим" : "стандартный режим"}).</p>
      {onUpdateRules && (
        <div className="protection-quick-bar">
          {normalizedHost ? (
            <div className="protection-site-control">
              <div className="protection-site-info">
                <strong>{normalizedHost}</strong>
                <small>{hostPaused ? "Защита на этом сайте на паузе" : "Защита на этом сайте активна"}</small>
              </div>
              <button type="button" disabled={busy} className={"protection-site-toggle" + (hostPaused ? " paused" : "")} onClick={() => void toggleCurrentHost()}>
                {hostPaused ? "Возобновить защиту" : "Пауза на этом сайте"}
              </button>
            </div>
          ) : (
            <div className="protection-site-control">
              <div className="protection-site-info">
                <strong>Быстрое управление</strong>
                <small>Откройте сайт, чтобы поставить защиту на паузу для конкретного домена.</small>
              </div>
            </div>
          )}
          <div className="protection-level-switch" role="group" aria-label="Быстрый выбор уровня защиты">
            <button type="button" disabled={busy} className={level !== "strogij" ? "selected" : ""} aria-pressed={level !== "strogij"} onClick={() => void applyRules({ reklama_uroven: "standart" })}>Стандартная</button>
            <button type="button" disabled={busy} className={level === "strogij" ? "selected" : ""} aria-pressed={level === "strogij"} onClick={() => void applyRules({ reklama_uroven: "strogij" })}>Строгая</button>
          </div>
        </div>
      )}
      <div className="protection-journal-tools">
        <div className="protection-journal-tabs" role="group" aria-label="Вид журнала">
          <button type="button" aria-pressed={view === "summary"} className={view === "summary" ? "selected" : ""} onClick={() => setView("summary")}>По сервисам</button>
          <button type="button" aria-pressed={view === "events"} className={view === "events" ? "selected" : ""} onClick={() => setView("events")}>События</button>
          {onUpdateRules && <button type="button" aria-pressed={view === "rules"} className={view === "rules" ? "selected" : ""} onClick={() => setView("rules")}>Правила{(allowlist.length + blocklist.length) > 0 ? ` (${allowlist.length + blocklist.length})` : ""}</button>}
        </div>
        {view !== "rules" && <>
          <div className="protection-search"><Icon name="search" size={16}/><input aria-label="Поиск в журнале защиты" placeholder="Домен, сервис или правило" value={search} onChange={e => setSearch(e.target.value)}/></div>
          <Vybor aria-label="Категория блокировки" value={category} onChange={e => setCategory(e.target.value)}><option value="">Все категории</option>{[ads, stats, social, tags, telemetry, "Другие сервисы"].map(c => <option key={c}>{c}</option>)}</Vybor>
        </>}
      </div>
      {view === "rules" && onUpdateRules ? (
        <ProtectionRulesTab level={level} allowlist={allowlist} blocklist={blocklist} busy={busy} onUpdate={p => applyRules(p, false)} />
      ) : (
      <div className="protection-journal">
        {view === "summary" ? visibleServices.map(s => <details className="protection-entry" key={s.servis}>
          <summary><span className="blocked-kind"><Icon name="shield" size={18}/></span><div className="blocked-service"><strong>{s.servis}</strong><small>{s.kategoriya}</small></div><b className="blocked-count">{s.count.toLocaleString()}</b><Icon name="chevronDown" size={15}/></summary>
          <div className="blocked-details"><p>{s.zachem}</p><dl><dt>Домены</dt><dd>{s.domains.map(d => <span className="blocked-domain-chip" key={d}><code>{d}</code>{onUpdateRules && !hostMatchesList(d, allowlist) && <button type="button" className="blocked-allow-btn" disabled={busy} onClick={() => void allowDomain(d)}>Разрешить</button>}</span>)}</dd><dt>Правила</dt><dd>{s.rules.map(r => <code key={r}>{r}</code>)}</dd><dt>Сводка</dt><dd>По последним событиям журнала. Запросы и убранные элементы показаны в итогах отдельно.</dd></dl></div>
        </details>) : visibleEvents.map((r, i) => {
          const info = opisanie(r.domen);
          return <details className="protection-entry" key={r.vremya_ms + ":" + i}>
            <summary><span className="blocked-kind"><Icon name="shield" size={18}/></span><div className="blocked-service"><strong>{info.servis}</strong><small>{r.domen}</small></div><time dateTime={new Date(r.vremya_ms).toISOString()}>{new Date(r.vremya_ms).toLocaleTimeString()}</time><Icon name="chevronDown" size={15}/></summary>
            <div className="blocked-details"><p>{info.zachem}</p><dl>
              <dt>Категория</dt><dd>{info.kategoriya}</dd>
              <dt>Действие</dt><dd>{r.metod === "DOM" ? `Убрано элементов: ${r.kolichestvo ?? 1}` : "Запрос отменён до загрузки"}</dd>
              {r.metod !== "DOM" && <><dt>Количество</dt><dd>{r.kolichestvo ?? 1}</dd></>}
              <dt>Домен</dt><dd><span className="blocked-domain-chip"><code>{r.domen}</code>{onUpdateRules && r.metod !== "DOM" && !hostMatchesList(r.domen, allowlist) && <button type="button" className="blocked-allow-btn" disabled={busy} onClick={() => void allowDomain(r.domen)}>В исключения</button>}</span></dd>
              <dt>Протокол</dt><dd>{r.metod === "DOM" ? "Косметическая очистка" : r.metod === "CEF" ? "Обработчик ресурса CEF" : r.metod === "CONNECT" ? "HTTPS (CONNECT)" : "HTTP · " + r.metod}</dd>
              <dt>Правило</dt><dd><code>{r.pravilo}</code></dd>
              <dt>Источник</dt><dd>{r.metod === "DOM" ? "Правила очистки страницы" : r.metod === "CEF" ? "Правила ресурсов CEF" : "Список доменов прокси"}</dd>
              <dt>Время</dt><dd>{new Date(r.vremya_ms).toLocaleString()}</dd>
            </dl></div>
          </details>;
        })}
        {empty && <div className="protection-journal-empty"><Icon name={hasEvents ? "search" : "shield"} size={26}/><strong>{hasEvents ? "По вашему запросу ничего не найдено" : "Заблокированных событий пока нет"}</strong><p>{hasEvents ? "Измените запрос или выберите другую категорию." : journal.vklyuchena ? "Здесь появятся домены и правила, когда защита остановит запрос или уберёт элемент страницы." : "Блокировку рекламы можно включить в настройках этой супервкладки."}</p></div>}
      </div>
      )}
      <footer className="protection-workspace-note"><Icon name="shield" size={16}/><p>Журнал обновляется автоматически и хранит последние 200 событий в памяти. После закрытия приватных вкладок журнал профиля очищается. Страница, отправившая запрос, в журнале не сохраняется.<br/>Прокси не расшифровывает HTTPS. Обработчик CEF проверяет адреса ресурсов; очистка страницы сообщает правило и число удалённых элементов.</p></footer>
    </div>
  </section></div>;
}
