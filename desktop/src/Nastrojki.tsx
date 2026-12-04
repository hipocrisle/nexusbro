import Vybor from "./Vybor";
import UzlyPodpiski from "./UzlyPodpiski";
import { useEffect, useRef, useState } from "react";
import { useSettingsAutosave } from "./useSettingsAutosave";
import "./settingsWorkspace.css";
import { getVersion } from "@tauri-apps/api/app";
import { invoke } from "@tauri-apps/api/core";
import Icon from "./Icons";
export type Vyhod = { id: string; nazvanie: string; adres: string; proxy_uzel?: string };
export type NastrojkiApp = {
  memory_saver: boolean; memory_saver_minutes: number;
  tema: string; shrift: string; razmer_shrifta: number; plotnost: string; masshtab_stranic: number; vyhody: Vyhod[];
  panel_shirina: number; panel_svernuta: boolean; panel_zakladok: boolean; novaya_stranica: string; poisk: string; avtoobnovleniya: boolean; apparatnoe_uskorenie: boolean;
};
export const poUmolchaniyu: NastrojkiApp = {
  memory_saver: true, memory_saver_minutes: 30,
  tema: "temnaya", shrift: "system", razmer_shrifta: 14, plotnost: "udobno", masshtab_stranic: 100, vyhody: [],
  panel_shirina: 180, panel_svernuta: false, panel_zakladok: false, novaya_stranica: "about:blank", poisk: "duckduckgo", avtoobnovleniya: true, apparatnoe_uskorenie: false,
};
export const shrifty: Record<string, string> = { system: 'system-ui, "Segoe UI", sans-serif', segoe: '"Segoe UI", system-ui, sans-serif', arial: 'Arial, sans-serif', verdana: 'Verdana, sans-serif', georgia: 'Georgia, serif', consolas: 'Consolas, "Liberation Mono", monospace' };
const temy = [{ id: "temnaya", name: "Полночь", color: "#4f9df8" }, { id: "svetlaya", name: "Светлая", color: "#ecf0f7" }, { id: "grafit", name: "Графит", color: "#8593a8" }, { id: "nexus", name: "Nexus", color: "#53d6a0" }, { id: "okean", name: "Океан", color: "#50bfe8" }, { id: "sliva", name: "Слива", color: "#bc91ec" }, { id: "pesok", name: "Песок", color: "#e5c291" }, { id: "sistemnaya", name: "Как в системе", color: "linear-gradient(135deg,#263040 50%,#ecf0f7 50%)" }];
type Section = "vid" | "vkladki" | "set" | "privacy" | "about";
export default function Nastrojki({ value, onSave, onClose }: { value: NastrojkiApp; onSave: (n: NastrojkiApp) => Promise<void>; onClose: () => void }) {
  const { settings: n, field, flush, busy, error } = useSettingsAutosave(value, onSave);
  const [section, setSection] = useState<Section>("vid");
  const [version, setVersion] = useState("");
  const [newPage, setNewPage] = useState(value.novaya_stranica);
  const [pageError, setPageError] = useState("");
  const closing = useRef(false);
  const formRef = useRef<HTMLFormElement>(null);
  const newPageDirty = useRef(false);
  const newPageRef = useRef(newPage);
  newPageRef.current = newPage;
  const [name, setName] = useState(""); const [address, setAddress] = useState(""); const [test, setTest] = useState(""); const [testing, setTesting] = useState(false);
  useEffect(() => { void getVersion().then(setVersion).catch(() => {}); }, []);
  function commitNewPage(reportError = false): boolean {
    // Untouched text must never overwrite a setting received from another window/sync.
    if (!newPageDirty.current) return true;
    const text = newPageRef.current.trim();
    let valid = text === "about:blank";
    try { const url = new URL(text); valid ||= ["http:", "https:"].includes(url.protocol) && !!url.hostname; } catch { /* An incomplete address remains a local draft. */ }
    if (!valid) {
      if (reportError) setPageError("Укажите полный адрес http://, https:// или about:blank.");
      return false;
    }
    setPageError("");
    field("novaya_stranica", text);
    newPageDirty.current = false;
    return true;
  }
  useEffect(() => {
    // Read the autosave draft, not raw props: it retains a failed pending write.
    if (!newPageDirty.current) {
      newPageRef.current = n.novaya_stranica;
      setNewPage(n.novaya_stranica);
    }
  }, [n.novaya_stranica]);
  useEffect(() => {
    const timer = window.setTimeout(() => { commitNewPage(); }, 600);
    return () => window.clearTimeout(timer);
  }, [newPage]);
  async function closeSettings() {
    if (closing.current) return;
    if (!commitNewPage(true)) { setSection("vkladki"); return; }
    closing.current = true;
    try { if (await flush()) onClose(); } finally { closing.current = false; }
  }
  const closeRef = useRef(closeSettings);
  closeRef.current = closeSettings;
  useEffect(() => {
    const close = () => { void closeRef.current(); };
    window.addEventListener("nexusbro-settings-close", close);
    return () => window.removeEventListener("nexusbro-settings-close", close);
  }, []);
  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const focusInside = () => formRef.current?.querySelector<HTMLButtonElement>('[aria-label="Закрыть настройки"]')?.focus();
    const retainFocus = (event: FocusEvent) => {
      const form = formRef.current;
      if (!form?.getClientRects().length || !(event.target instanceof Element)) return;
      if (!form.contains(event.target) && !event.target.closest(".vybor-popup")) focusInside();
    };
    focusInside();
    document.addEventListener("focusin", retainFocus);
    return () => { document.removeEventListener("focusin", retainFocus); if (previous?.isConnected) previous.focus(); };
  }, []);
  function keyboardInWorkspace(e: React.KeyboardEvent) {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); void closeSettings(); return; }
    if (e.key !== "Tab") return;
    const form = formRef.current;
    if (!form) return;
    if (e.target instanceof Element && e.target.closest(".vybor-popup")) {
      // Vybor closes its portal on Tab. Return to its owning control before traversal.
      e.preventDefault();
      form.querySelector<HTMLButtonElement>('[role="combobox"][aria-expanded="true"]')?.focus();
      return;
    }
    const controls = [...form.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),a[href],[tabindex="0"]')].filter(el => el.getClientRects().length > 0);
    const first = controls[0], last = controls[controls.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
  }
  const sectionNames: [Section, string, string][] = [["vid", "text", "Внешний вид"], ["vkladki", "tabs", "Вкладки и поиск"], ["set", "network", "Сеть и VPN"], ["privacy", "shield", "Приватность"], ["about", "globe", "Обновления и версия"]];
  return <div className="zatemnenie settings-workspace-overlay" onKeyDown={keyboardInWorkspace}>
    <form ref={formRef} className="dialog nastrojki-okno settings-workspace" role="dialog" aria-modal="true" aria-label="Настройки NexusBro" onSubmit={(e) => { e.preventDefault(); commitNewPage(true); }}>
      <header className="settings-header"><div><span className="settings-caption">NexusBro</span><h2>Настройки</h2></div><button type="button" className="icon-button" aria-label="Закрыть настройки" onClick={() => { void closeSettings(); }}><Icon name="close" /></button></header>
      <div className="settings-layout"><nav className="settings-nav" aria-label="Разделы настроек">
        {sectionNames.map(([key, icon, label]) => <button key={key} type="button" className={section === key ? "selected" : ""} aria-current={section === key ? "page" : undefined} title={label} onClick={() => { commitNewPage(); setSection(key); }}><Icon name={icon} /><span>{label}</span></button>)}
        <button type="button" title="Пароли, аккаунт и синхронизация" onClick={()=>window.dispatchEvent(new Event("nexusbro-security"))}><Icon name="shield"/><span>Пароли, аккаунт и синхронизация</span></button>
        <small className="settings-version">NexusBro {version || "…"}</small>
      </nav><div className="settings-content">
        {section === "vid" && <><h3>Ваше рабочее пространство</h3><p className="muted">Тема, шрифт и плотность интерфейса.</p>
          <div className="theme-grid">{temy.map((t) => <button type="button" key={t.id} className={"theme-option" + (n.tema === t.id ? " selected" : "")} aria-pressed={n.tema === t.id} onClick={() => field("tema", t.id)}><span className="theme-swatch" style={{ background: t.color }} /><span>{t.name}</span>{n.tema === t.id && <Icon name="check" size={14} />}</button>)}</div>
          <label>Шрифт интерфейса<Vybor aria-label="Шрифт интерфейса" value={n.shrift} onChange={(e) => field("shrift", e.target.value)}>{Object.keys(shrifty).map((id) => <option key={id} value={id}>{({ system: "Системный", segoe: "Segoe UI", arial: "Arial", verdana: "Verdana", georgia: "Georgia", consolas: "Consolas" } as Record<string, string>)[id]}</option>)}</Vybor><small>Если шрифт не установлен, используется системная замена.</small></label>
          <div className="settings-pair"><label>Размер текста<Vybor aria-label="Размер текста" value={n.razmer_shrifta} onChange={(e) => field("razmer_shrifta", Number(e.target.value))}>{[12,13,14,15,16,18,20].map((v) => <option key={v} value={v}>{v} px</option>)}</Vybor></label>
          <label>Плотность<Vybor aria-label="Плотность интерфейса" value={n.plotnost} onChange={(e) => field("plotnost", e.target.value)}><option value="udobno">Удобная</option><option value="kompaktno">Компактная</option></Vybor></label></div>
          <div className="font-preview" style={{ fontFamily: shrifty[n.shrift], fontSize: n.razmer_shrifta }}>NexusBro — место для ваших вкладок.<small>Аа Бб Вв · 0123456789</small></div>
          <p className="settings-tip">Ширину левой панели меняйте перетаскиванием её границы.</p>
        </>}
        {section === "vkladki" && <><h3>Открывайте привычным способом</h3><label>Поисковая система<Vybor aria-label="Поисковая система" value={n.poisk} onChange={(e) => field("poisk", e.target.value)}><option value="duckduckgo">DuckDuckGo</option><option value="google">Google</option><option value="yandex">Яндекс</option></Vybor></label>
          <label>Страница новой вкладки<input aria-label="Страница новой вкладки" value={newPage} aria-invalid={!!pageError} aria-describedby={pageError ? "new-page-error" : undefined} onChange={(e) => { newPageDirty.current = true; setNewPage(e.target.value); setPageError(""); }} onBlur={() => { commitNewPage(true); }} placeholder="about:blank" />{pageError && <small id="new-page-error" role="alert" className="settings-field-error">{pageError}</small>}</label>
          <label>Масштаб страниц<Vybor aria-label="Масштаб страниц" value={n.masshtab_stranic} onChange={(e) => field("masshtab_stranic", Number(e.target.value))}>{[50,67,75,80,90,100,110,125,150,175,200].map((v) => <option key={v} value={v}>{v}%</option>)}</Vybor></label>
          <label className="galka"><input type="checkbox" checked={!!n.panel_zakladok} onChange={e=>field("panel_zakladok",e.target.checked)}/><span>Показывать панель закладок<small>Также переключается через Ctrl+Shift+B.</small></span></label>
          <label className="galka"><input type="checkbox" aria-label="Экономить память неактивных вкладок" checked={n.memory_saver} onChange={e=>field("memory_saver",e.target.checked)}/><span>Экономить память неактивных вкладок<small>Не выгружать вкладки с медиа, звонками, вводом и загрузками. Страница восстановится при открытии.</small></span></label>
          {n.memory_saver&&<label>Выгружать после бездействия<Vybor aria-label="Выгружать после бездействия" value={n.memory_saver_minutes} onChange={e=>field("memory_saver_minutes",Number(e.target.value))}>{[[15,"15 минут"],[30,"30 минут"],[60,"1 час"],[120,"2 часа"],[240,"4 часа"]].map(([minutes,label])=><option key={minutes} value={minutes}>{label}</option>)}</Vybor></label>}
          <div className="shortcut-list"><span>Новая вкладка<kbd>Ctrl T</kbd></span><span>Закрыть вкладку<kbd>Ctrl W</kbd></span><span>Переключить вкладку<kbd>Ctrl Tab</kbd></span><span>Адресная строка<kbd>Ctrl L</kbd></span><span>Обновить страницу<kbd>F5</kbd></span><span>Обновить без кеша<kbd>Ctrl F5</kbd></span><span>Инструменты разработчика<kbd>F12</kbd></span><span>Исходный код<kbd>Ctrl U</kbd></span></div>
        </>}
        {section === "set" && <><h3>Подключения для супер-вкладок</h3><p className="muted">Сохраните свои подписки и прокси. У каждой супер-вкладки можно выбрать отдельное подключение и узел.</p>
          <div className="connection-list">{n.vyhody.map((v) => <div className="connection-record" key={v.id}><div className="connection-item"><Icon name="network" /><div><strong>{v.nazvanie}</strong><small>{v.adres.startsWith("socks") ? "SOCKS5-прокси" : v.adres.startsWith("vless:") ? "VLESS-узел" : "Подписка / прокси"}</small></div><button type="button" className="icon-button" aria-label={"Удалить подключение «"+v.nazvanie+"»"} onClick={() => field("vyhody", n.vyhody.filter((x) => x.id !== v.id))}><Icon name="close" size={16} /></button></div><UzlyPodpiski key={v.adres} adres={v.adres} /></div>)}{n.vyhody.length === 0 && <p className="settings-tip">Пока сохранённых подключений нет.</p>}</div>
          <label>Название подключения<input value={name} onChange={(e) => setName(e.target.value)} placeholder="Мой VPN" /></label><label>Ссылка подписки или адрес прокси<input type="password" autoComplete="off" value={address} onChange={(e) => { setAddress(e.target.value); setTest(""); }} placeholder="https://… / vless://… / socks5://…" /><small>Поддерживаются VLESS-ссылки, подписки со списком ссылок и полные Xray JSON-конфигурации, включая автовыбор Happ.</small></label>
          <div className="connection-actions"><button type="button" disabled={!address.trim() || testing} onClick={async () => { setTesting(true); try { setTest(await invoke<string>("proverit_vyhod", { adres: address })); } catch (e) { setTest(String(e)); } finally { setTesting(false); } }}>{testing ? "Проверяю…" : "Проверить"}</button><button type="button" disabled={!name.trim() || !address.trim()} onClick={() => { field("vyhody", [...n.vyhody, { id: "vyh"+Date.now().toString(36), nazvanie: name.trim(), adres: address.trim() }]); setName(""); setAddress(""); setTest(""); }}>Добавить подключение</button></div>{test && <p className="settings-tip" role="status">{test}</p>}
        </>}
        {section === "privacy" && <><h3>Профили и защита</h3><div className="info-card"><Icon name="shield" size={24} /><div><strong>Своя среда для каждой супер-вкладки</strong><p>Входы на сайты и обычные вкладки разделены по профилям. Подключение к сети выбирается отдельно.</p></div></div><p>Блокировку рекламы включайте в настройках супер-вкладки. Кнопка «Защита» рядом с адресной строкой показывает заблокированные домены и сработавшие правила.</p><p className="settings-tip">Блокируются рекламные домены и адреса ресурсов, убираются рекламные элементы страницы. Прокси не расшифровывает HTTPS. Полное удаление видеорекламы на обычном YouTube не гарантируется.</p>
          <label className="galka"><input type="checkbox" checked={n.apparatnoe_uskorenie} onChange={(e) => field("apparatnoe_uskorenie", e.target.checked)} /><span>Аппаратное ускорение страниц<small>Применится после перезапуска супер-вкладки. При проблемах с изображением отключите.</small></span></label>
        </>}
        {section === "about" && <><div className="about-brand"><img src="/nexusbro.png" width="48" height="48" alt=""/><h3>NexusBro</h3><span className="version-chip">Версия {version || "…"}</span></div><p className="muted">Супер-вкладки для отдельных профилей и подключений. Обычные вкладки — для повседневной работы.</p><label className="galka"><input type="checkbox" checked={n.avtoobnovleniya} onChange={(e) => field("avtoobnovleniya", e.target.checked)} /><span>Проверять обновления при запуске<small>Установка всегда требует подтверждения. Проверить вручную можно кнопкой обновления в левой панели.</small></span></label></>}
      </div></div>
      <footer className="settings-footer settings-autosave-footer"><span role="status" aria-live="polite">{busy ? "Применяем изменения…" : error ? "Есть неприменённые изменения" : "Изменения применяются автоматически"}</span>{error && <div className="settings-save-error"><span role="alert">{error}</span><button type="button" disabled={busy} onClick={() => { void flush(); }}>Повторить</button></div>}</footer>
    </form>
  </div>;
}
