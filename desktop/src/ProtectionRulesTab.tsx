import { useState } from "react";
import Icon from "./Icons";

export function normalizeDomainInput(raw: string): string {
  const s = raw.trim().toLowerCase().replace(/^https?:\/\//, "").split(/[/?#:]/)[0] ?? "";
  const clean = s.replace(/^\*+\./, "").replace(/^\.+|\.+$/g, "");
  if (!clean || clean.length > 253 || !clean.includes(".") || !/^[a-z0-9.-]+$/.test(clean)) return "";
  return clean;
}

export function hostMatchesList(host: string, list: string[]): boolean {
  const h = host.toLowerCase().replace(/\.+$/, "");
  if (!h) return false;
  return list.some(d => h === d || h.endsWith("." + d));
}

export default function ProtectionRulesTab({
  level,
  allowlist,
  blocklist,
  busy,
  onUpdate,
}: {
  level: string;
  allowlist: string[];
  blocklist: string[];
  busy: boolean;
  onUpdate: (patch: { reklama_uroven?: string; reklama_isklyucheniya?: string[]; reklama_chernyj?: string[] }) => Promise<void>;
}) {
  const [allowInput, setAllowInput] = useState("");
  const [blockInput, setBlockInput] = useState("");
  const [err, setErr] = useState("");

  async function addAllow() {
    const d = normalizeDomainInput(allowInput);
    if (!d) { setErr("Укажите корректный домен, например example.com"); return; }
    setErr("");
    if (!allowlist.includes(d)) {
      await onUpdate({ reklama_isklyucheniya: [...allowlist, d], reklama_chernyj: blocklist.filter(x => x !== d) });
    }
    setAllowInput("");
  }

  async function addBlock() {
    const d = normalizeDomainInput(blockInput);
    if (!d) { setErr("Укажите корректный домен, например tracker.example.com"); return; }
    setErr("");
    if (!blocklist.includes(d)) {
      await onUpdate({ reklama_chernyj: [...blocklist, d], reklama_isklyucheniya: allowlist.filter(x => x !== d) });
    }
    setBlockInput("");
  }

  return (
    <div className="protection-rules-pane">
      <div className="protection-level-card">
        <div>
          <strong>Уровень фильтрации</strong>
          <p>Стандартный режим режет рекламу и трекеры, не ломая сайты. Строгий дополнительно блокирует виджеты, пуши, телеметрию и режет больше параметров слежки в URL.</p>
        </div>
        <div className="protection-level-switch" role="group" aria-label="Уровень фильтрации">
          <button type="button" disabled={busy} className={level !== "strogij" ? "selected" : ""} aria-pressed={level !== "strogij"} onClick={() => void onUpdate({ reklama_uroven: "standart" })}>Стандартная</button>
          <button type="button" disabled={busy} className={level === "strogij" ? "selected" : ""} aria-pressed={level === "strogij"} onClick={() => void onUpdate({ reklama_uroven: "strogij" })}>Строгая</button>
        </div>
      </div>

      {err && <p className="protection-rule-error" role="alert">{err}</p>}

      <div className="protection-rule-grid">
        <div className="protection-rule-box">
          <h3>Исключения (разрешить) <span>{allowlist.length}</span></h3>
          <p>На этих сайтах блокировщик и косметическая очистка ставятся на паузу.</p>
          <div className="protection-rule-form">
            <input aria-label="Добавить домен в исключения" placeholder="example.com" value={allowInput} onChange={e => setAllowInput(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); void addAllow(); } }} />
            <button type="button" disabled={busy || !allowInput.trim()} onClick={() => void addAllow()}>Добавить</button>
          </div>
          {allowlist.length === 0 ? <small className="protection-rule-empty">Исключений пока нет.</small> : (
            <ul className="protection-rule-list">
              {allowlist.map(d => (
                <li key={d}><code>{d}</code><button type="button" disabled={busy} aria-label={"Убрать " + d + " из исключений"} onClick={() => void onUpdate({ reklama_isklyucheniya: allowlist.filter(x => x !== d) })}><Icon name="close" size={14} /></button></li>
              ))}
            </ul>
          )}
        </div>

        <div className="protection-rule-box">
          <h3>Свой чёрный список <span>{blocklist.length}</span></h3>
          <p>Эти домены и их поддомены будут блокироваться всегда.</p>
          <div className="protection-rule-form">
            <input aria-label="Добавить домен в чёрный список" placeholder="ads.example.com" value={blockInput} onChange={e => setBlockInput(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); void addBlock(); } }} />
            <button type="button" disabled={busy || !blockInput.trim()} onClick={() => void addBlock()}>Блокировать</button>
          </div>
          {blocklist.length === 0 ? <small className="protection-rule-empty">Своих правил блокировки пока нет.</small> : (
            <ul className="protection-rule-list">
              {blocklist.map(d => (
                <li key={d}><code>{d}</code><button type="button" disabled={busy} aria-label={"Убрать " + d + " из чёрного списка"} onClick={() => void onUpdate({ reklama_chernyj: blocklist.filter(x => x !== d) })}><Icon name="close" size={14} /></button></li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
