import { useEffect, useRef, useState } from "react";
import type { NastrojkiApp } from "./Nastrojki";

/** Coalesce edits while a write is in flight; never persist an older draft last. */
export function useSettingsAutosave(value: NastrojkiApp, onSave: (value: NastrojkiApp) => Promise<void>) {
  const [settings, setSettings] = useState(value);
  const draft = useRef(value);
  const pending = useRef<NastrojkiApp | null>(null);
  const running = useRef<Promise<boolean> | null>(null);
  const save = useRef(onSave);
  save.current = onSave;
  const mounted = useRef(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    if (!pending.current && !running.current) { draft.current = value; setSettings(value); }
  }, [value]);

  function flush(): Promise<boolean> {
    if (running.current) return running.current;
    if (!pending.current) return Promise.resolve(true);
    if (mounted.current) { setBusy(true); setError(""); }
    const task = (async () => {
      while (pending.current) {
        const next = pending.current;
        pending.current = null;
        try { await save.current(next); }
        catch (cause) {
          // Retain the newest draft for an explicit retry. No endless retry loop.
          pending.current ??= next;
          if (mounted.current) setError("Не удалось применить настройки: " + String(cause));
          return false;
        }
      }
      return true;
    })();
    running.current = task;
    void task.finally(() => {
      running.current = null;
      if (mounted.current) setBusy(false);
    });
    return task;
  }
  function field<K extends keyof NastrojkiApp>(key: K, value: NastrojkiApp[K]) {
    if (Object.is(draft.current[key], value)) return;
    const next = { ...draft.current, [key]: value };
    draft.current = next;
    pending.current = next;
    setSettings(next);
    void flush();
  }
  return { settings, field, flush, busy, error };
}
