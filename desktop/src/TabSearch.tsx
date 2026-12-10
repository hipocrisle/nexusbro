import {type CSSProperties,useEffect,useMemo,useRef,useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
import Icon from './Icons';
import './tabSearch.css';
export type SearchTab={super_id:string;super_name:string;super_icon?:string;super_color?:string;window:string;tab_id:number|null;title:string;address:string;sleeping:boolean;index:number;route:unknown;route_label?:string;closed?:boolean;last_active?:number};
const validColors=new Set(['#5b9ee8','#56b6a2','#72b566','#d4ae55','#dc9365','#d77d8f','#b48ad8']);
const validIcons=new Set(['globe','code','network','archive','shield','monitor','tabs','pin','search','download','save','settings','text','check','book','briefcase','heart','music']);
export function matchTabs(rows:SearchTab[],query:string){const parts=query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);return rows.filter(row=>{const text=`${row.super_name} ${row.title} ${row.address}`.toLocaleLowerCase();return parts.every(part=>text.includes(part));});}
function recentFirst(a:SearchTab,b:SearchTab){return (b.last_active||0)-(a.last_active||0);}
function siteMark(row:SearchTab){return Array.from((row.title||row.address.replace(/^https?:\/\//i,'')||row.super_name).trim())[0]?.toLocaleUpperCase()||'·';}
export default function TabSearch({onClose,popup=false}:{onClose:()=>void;popup?:boolean}){
 const [rows,setRows]=useState<SearchTab[]>([]),[query,setQuery]=useState(''),[scope,setScope]=useState<'all'|'open'|'closed'>('all'),[error,setError]=useState(''),[loading,setLoading]=useState(true),[busy,setBusy]=useState(false),[selected,setSelected]=useState(0);
 const input=useRef<HTMLInputElement>(null),alive=useRef(true),choosing=useRef(false),keyboardSelection=useRef(false);
 const matches=useMemo(()=>matchTabs(rows,query),[rows,query]);
 const counts=useMemo(()=>{
  let open=0,closed=0;
  for(const row of matches){if(row.closed)closed++;else open++;}
  return {all:matches.length,open,closed};
 },[matches]);
 const groups=useMemo(()=>{
  const open=scope==='closed'?[]:matches.filter(row=>!row.closed).sort(recentFirst);
  const closed=scope==='open'?[]:matches.filter(row=>row.closed).sort(recentFirst);
  // Keep both sections discoverable in a large snapshot. Search can narrow
  // either group; the displayed bound is explicit instead of rendering 10k DOM rows.
  const closedLimit=scope==='closed'?Math.min(closed.length,150):Math.min(closed.length,50);
  const openLimit=scope==='open'?Math.min(open.length,150):Math.min(open.length,150-closedLimit);
  return {open:open.slice(0,openLimit),closed:closed.slice(0,scope==='closed'?150:150-openLimit)};
 },[matches,scope]);
 const visible=useMemo(()=>[...groups.open,...groups.closed],[groups]);
 useEffect(()=>{
  alive.current=true;
  void invoke<SearchTab[]>(popup?'popup_tab_search_snapshot':'tab_search_snapshot').then(data=>{if(alive.current)setRows(data);}).catch(e=>{if(alive.current)setError(String(e));}).finally(()=>{if(alive.current)setLoading(false);});
  if(popup)input.current?.focus();
  else void invoke('fokus_obolochke').then(()=>{if(alive.current)input.current?.focus();}).catch(()=>{});
  return()=>{alive.current=false;};
 },[popup]);
 useEffect(()=>{setSelected(0);document.getElementById('tab-search-results')?.scrollTo(0,0);},[query,scope]);
 // Wheel scrolling changes the row beneath the pointer. Hover must never
 // scroll that row back into view; only keyboard navigation follows selection.
 useEffect(()=>{if(keyboardSelection.current){keyboardSelection.current=false;document.getElementById(`tab-search-${selected}`)?.scrollIntoView({block:'nearest'});}},[selected]);
 async function choose(row:SearchTab){if(choosing.current)return;choosing.current=true;setBusy(true);setError('');try{await invoke(popup?'popup_tab_search_activate':'tab_search_activate',{entry:row});onClose();}catch(e){if(alive.current){setError(String(e));setBusy(false);choosing.current=false;}}}
 function renderRow(row:SearchTab,i:number){
  const icon=row.super_icon&&validIcons.has(row.super_icon)?row.super_icon:'';
  const color=row.super_color&&validColors.has(row.super_color)?row.super_color:undefined;
  return <button type="button" className="tab-search-row" role="option" aria-selected={selected===i} id={`tab-search-${i}`} key={`${row.closed?'closed':'open'}/${row.window}/${row.super_id}/${row.tab_id}/${row.index}`} disabled={busy} onFocus={()=>setSelected(i)} onMouseMove={e=>{if(e.movementX||e.movementY)setSelected(i);}} onClick={()=>void choose(row)}>
   <span className="tab-search-site" aria-hidden="true">{siteMark(row)}</span>
   <span className="tab-search-copy"><strong>{row.title||row.address||row.super_name}</strong><span className="tab-search-meta"><span className={"tab-search-super-pill"+(color?" has-color":"")} style={color?{'--super-color':color} as CSSProperties:undefined}><span className="tab-search-super-icon" aria-hidden="true"><Icon name={icon||'tabs'} size={12}/></span>{row.super_name}</span>{row.window!=='main'?' · другое окно':''}{!row.closed&&row.tab_id===null?' · сохранена':''}</span>{row.address&&<small>{row.address}</small>}</span>
   {row.closed&&<span className="tab-search-restore" aria-hidden="true">↶</span>}
  </button>;
 }
 const shownCount=scope==='open'?counts.open:scope==='closed'?counts.closed:counts.all;
 const content=<section className={(popup?'tab-search tab-search-popup':'dialog tab-search')} role="dialog" aria-modal={popup?undefined:true} aria-labelledby="tab-search-title" onClick={e=>e.stopPropagation()} onKeyDown={e=>{
  if(e.key==='Tab'){const nodes=[...e.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled)')];const first=nodes[0],last=nodes[nodes.length-1];if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}}
  if(e.key==='Escape'){e.preventDefault();e.stopPropagation();if(!busy)onClose();}
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();e.stopPropagation();keyboardSelection.current=true;setSelected(i=>Math.max(0,Math.min(visible.length-1,i+(e.key==='ArrowDown'?1:-1))));}
  if(e.key==='Enter'&&visible[selected]&&!(e.target instanceof HTMLButtonElement)){e.preventDefault();e.stopPropagation();void choose(visible[selected]);}
 }}>
  <header><h2 id="tab-search-title">Поиск по вкладкам</h2><button type="button" aria-label="Закрыть поиск по вкладкам" disabled={busy} onClick={onClose}>×</button></header>
  <input ref={input} role="combobox" aria-expanded="true" aria-autocomplete="list" aria-label="Найти вкладку или супервкладку" placeholder="Поиск по всем вкладкам" value={query} onChange={e=>setQuery(e.target.value)} aria-controls="tab-search-results" aria-activedescendant={visible.length?`tab-search-${selected}`:undefined} autoComplete="off" spellCheck={false}/>
  <div className="tab-search-filters" role="group" aria-label="Фильтр вкладок">
   <button type="button" className={scope==='all'?'selected':''} aria-pressed={scope==='all'} onClick={()=>setScope('all')}>Все <span>{counts.all}</span></button>
   <button type="button" className={scope==='open'?'selected':''} aria-pressed={scope==='open'} onClick={()=>setScope('open')}>Открытые <span>{counts.open}</span></button>
   <button type="button" className={scope==='closed'?'selected':''} aria-pressed={scope==='closed'} onClick={()=>setScope('closed')}>Недавно закрытые <span>{counts.closed}</span></button>
  </div>
  {error&&<p role="alert">{error}</p>}
  <small className="tab-search-status" role="status">{loading?'Загрузка вкладок…':busy?'Открываем…':`${shownCount} ${query.trim()?'найдено':'в списке'}${shownCount>visible.length?` · показано ${visible.length}, уточните поиск`:''}`}</small>
  <div id="tab-search-results" className="tab-search-results" role="listbox" aria-label="Найденные вкладки">
   {groups.open.length>0&&<div role="group" aria-label="Открытые вкладки"><h3>Открытые вкладки</h3>{groups.open.map((row,i)=>renderRow(row,i))}</div>}
   {groups.closed.length>0&&<div role="group" aria-label="Недавно закрытые"><h3>Недавно закрытые</h3>{groups.closed.map((row,i)=>renderRow(row,groups.open.length+i))}</div>}
  </div>
  {!loading&&!visible.length&&<p className="tab-search-empty">{query.trim()?'Ничего не найдено':scope==='closed'?'Недавно закрытых вкладок пока нет':scope==='open'?'Открытых вкладок пока нет':'Открытых и недавно закрытых вкладок пока нет'}</p>}
 </section>;
 return popup?content:<div className="zatemnenie" onClick={()=>{if(!busy)onClose();}}>{content}</div>;
}
