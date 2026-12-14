import {useCallback,useEffect,useRef,useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
import {listenWindow} from './windowEvents';
import Icon from './Icons';
import Vybor from './Vybor';
import {checkedRouteChoices,routeFromKey,routeKey,routeLabel,routePillLabel,routeStateKnown,type TabRouteChoices,type TabRouteTarget} from './tabRouteTypes';
import './tabRoutes.css';

function countryName(code?:string|null){
 if(!code)return 'страна не определена';
 try{const Names=Reflect.get(Intl,'DisplayNames');return typeof Names==='function'?new Names(['ru'],{type:'region'}).of(code)||code:code;}catch{return code;}
}
export function TabRouteButton({tab,choices,onOpen,expanded}:{expanded:boolean;tab:TabRouteTarget|undefined;choices:TabRouteChoices|null;onOpen:()=>void}){
 const known=!!tab&&routeStateKnown(tab);
 const state=tab?.route_pending?'pending':tab?.route_error||tab?.route?.kind==='blocked'?'error':known?'applied':'unknown';
 const label=routeLabel(tab?.route,choices);
 const pill=routePillLabel(tab?.route,choices);
 const detail=state==='pending'?'Применяем путь. Подтверждённый: '+label:tab?.route_error?'Путь не применён. '+tab.route_error+' Подтверждённый: '+label:label;
 return <button type="button" className="tab-route-button" data-route-state={state} aria-label="Сеть вкладки" aria-haspopup="dialog" aria-expanded={expanded} aria-description={detail} aria-busy={!!tab?.route_pending} title={'Сеть вкладки: '+detail} disabled={!known||!!tab?.memory_pending||!!tab?.route_pending} onClick={onOpen}>
  <Icon name="globe" size={16}/><span className="tab-route-label">{pill}</span>
 </button>;
}

export function useTabRouteChoices(owner:string|null,generation:number|undefined){
 const [choices,setChoices]=useState<TabRouteChoices|null>(null),[error,setError]=useState('');
 const request=useRef(0),live=useRef(false),ownerRef=useRef(owner);ownerRef.current=owner;
 const refresh=useCallback(async()=>{
  if(!owner||ownerRef.current!==owner)return;
  const token=++request.current;setError('');
  try{const result=checkedRouteChoices(await invoke<TabRouteChoices>('tab_route_choices',{id:owner}));if(live.current&&ownerRef.current===owner&&token===request.current)setChoices(result);}
  catch(value){if(live.current&&ownerRef.current===owner&&token===request.current){setChoices(null);setError(String(value));}}
 },[owner]);
 useEffect(()=>{
  live.current=true;setChoices(null);setError('');
  if(owner)void refresh();
  const offSettings=listenWindow('nastrojki-izmenilis',()=>{void refresh();});
  const offSupers=listenWindow('vkladki-izmenilis',()=>{void refresh();});
  return()=>{live.current=false;request.current++;void offSettings.then(stop=>stop());void offSupers.then(stop=>stop());};
 },[owner,generation,refresh]);
 return {choices,error,refresh};
}

type Snapshot={tab:TabRouteTarget;choices:TabRouteChoices};

export function RoutePanel({onClose}:{onClose:()=>void}){
 const [snapshot,setSnapshot]=useState<Snapshot|null>(null);
 const [problem,setProblem]=useState('');
 const request=useRef(0);
 async function refresh(){
  const token=++request.current;
  setProblem('');
  try{
   const next=await invoke<Snapshot>('popup_route_action',{action:{kind:'snapshot'}});
   if(token===request.current)setSnapshot({...next,choices:checkedRouteChoices(next.choices)});
  }catch(e){if(token===request.current)setProblem(String(e));}
 }
 useEffect(()=>{void refresh();return()=>{request.current++;};},[]);
 if(!snapshot)return <section className="dialog tab-route-dialog">
  {problem?<><p role="alert">{problem}</p><button onClick={()=>void refresh()}>Повторить</button></>:<p role="status">Загружаю пути…</p>}
  <button onClick={onClose}>Закрыть</button>
 </section>;
 return <TabRouteDialog {...snapshot} onClose={onClose} onRefresh={refresh} problem={problem}/>;
}

function TabRouteDialog({tab,choices,onClose,onRefresh,problem}:Snapshot & {
 onClose:()=>void;onRefresh:()=>Promise<void>;problem:string;
}){
 const [draft,setDraft]=useState(routeKey(tab.route));
 const [subNodes,setSubNodes]=useState<{name:string;selected:boolean}[]>([]),[subLoading,setSubLoading]=useState(false),[subError,setSubError]=useState(''),[selectedNode,setSelectedNode]=useState('');
 const [applying,setApplying]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const [checking,setChecking]=useState(false),[exit,setExit]=useState<{ip:string;country?:string|null;ms:number;checked:number}|null>(null),[exitError,setExitError]=useState('');
 const probe=useRef(0);
 useEffect(()=>{++probe.current;setExit(null);setExitError('');setChecking(false);return()=>{++probe.current;};},[tab.id,tab.route_generation]);
 async function checkExit(){
  if(checking||busy)return;const token=++probe.current;setChecking(true);setExit(null);setExitError('');
  try{const value=await invoke<{ip:string;country?:string|null;ms:number;checked:number}>('popup_route_action',{action:{kind:'check',generation:tab.route_generation}});if(alive.current&&token===probe.current)setExit(value);}
  catch(value){if(alive.current&&token===probe.current)setExitError(String(value));}
  finally{if(alive.current&&token===probe.current)setChecking(false);}
 }
 const running=useRef(false),alive=useRef(true),cancel=useRef<HTMLButtonElement>(null),dialog=useRef<HTMLElement>(null);
 const previousGeneration=useRef(tab.route_generation);
 const busy=applying||!!tab.route_pending;
 useEffect(()=>{
  if(previousGeneration.current!==tab.route_generation){
   previousGeneration.current=tab.route_generation;
   if(!running.current){setDraft(routeKey(tab.route));setNotice('Путь изменён. Проверьте выбор перед применением.');}
  }
 },[tab.route,tab.route_generation]);
 useEffect(()=>{
  alive.current=true;
  cancel.current?.focus();
  return()=>{alive.current=false;};
 },[]);
 const chosen=routeFromKey(draft);
 const subSourceId=draft==='inherit'?(choices?.inheritIsSubscription?'__inherit__':null):draft.startsWith('connection:')&&choices?.connections.find(value=>'connection:'+value.id===draft)?.isSubscription?draft.slice(11):null;
 useEffect(()=>{
  setSelectedNode('');setSubNodes([]);setSubError('');
  if(!subSourceId){setSubLoading(false);return;}
  let active=true;
  setSubLoading(true);
  void invoke<{name:string;selected:boolean}[]>('popup_route_action',{action:{kind:'nodes',connection_id:subSourceId}})
   .then(list=>{if(!active)return;setSubNodes(Array.isArray(list)?list:[]);})
   .catch(value=>{if(!active)return;setSubError(String(value));})
   .finally(()=>{if(active)setSubLoading(false);});
  return()=>{active=false;};
 },[subSourceId]);
 const choiceAvailable=!!chosen&&(chosen.kind!=='connection'||!!choices?.connections.some(value=>value.id===chosen.id));
 const routeChanged=draft!==routeKey(tab.route)||!!selectedNode;
 async function apply(){
  if(running.current||busy||!choiceAvailable||!chosen||!routeStateKnown(tab)||(!routeChanged&&!tab.route_error))return;
  running.current=true;setApplying(true);setError('');setNotice('');
  try{
   await invoke('popup_route_action',{action:{
    kind:'apply',route:chosen,generation:tab.route_generation,node:subSourceId&&selectedNode||null,
   }});
   if(alive.current)onClose();
  }catch(value){
   if(alive.current){setError(String(value));await onRefresh();}
  }
  finally{running.current=false;if(alive.current)setApplying(false);}
 }
 const missing=draft.startsWith('connection:')&&!choices?.connections.some(value=>'connection:'+value.id===draft);
 return <section className="dialog tab-route-dialog" data-tab-route-root="true" ref={dialog} tabIndex={-1} role="dialog" aria-modal="true" aria-label="Сеть вкладки" aria-describedby={draft!==routeKey(tab.route)?"tab-route-profile-warning":undefined} onClick={event=>event.stopPropagation()} onKeyDown={event=>{
   if(event.key==='Escape'){event.preventDefault();event.stopPropagation();if(!busy)onClose();}
   if(event.key==='Tab'){
    const controls=Array.from(event.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),[tabindex="0"]'));
    event.preventDefault();
    const insidePopup=(event.target as Element).closest('.vybor-popup');
    const current=insidePopup?controls.findIndex(element=>element.getAttribute('role')==='combobox'):controls.indexOf(document.activeElement as HTMLElement);
    if(controls.length)controls[(current+(event.shiftKey?-1:1)+controls.length)%controls.length]?.focus();else dialog.current?.focus();
   }
  }}>
   <header><h2>Сеть вкладки</h2><button type="button" aria-label="Закрыть сеть вкладки" disabled={busy} onClick={onClose}><Icon name="close" size={17}/></button></header>
   <strong className="tab-route-tab-title">{tab.zagolovok||'Новая вкладка'}</strong>
   <p className="tab-route-current">Текущий путь: {routeStateKnown(tab)?routeLabel(tab.route,choices):'ещё не получен'}</p>
   <label className="tab-route-choice">Подключение<Vybor aria-label="Выберите путь вкладки" value={draft} disabled={busy||!choices} onChange={event=>{setDraft(event.target.value);setError('');setNotice('');}}>
    {draft==='blocked'&&<option value="blocked" disabled>Сохранённый путь недоступен — выберите другой</option>}
    {missing&&<option value={draft} disabled>Выбранное подключение недоступно</option>}
    <option value="inherit">{choices?'Как у супервкладки: '+choices.inheritLabel:'Как у супервкладки'}</option>
    <option value="direct">Прямое соединение</option>
    {choices?.connections.map(value=><option key={value.id} value={'connection:'+value.id}>{value.name}</option>)}
   </Vybor></label>
   {subSourceId&&<label className="tab-route-choice">Узел подписки<Vybor aria-label="Узел подписки вкладки" value={selectedNode} disabled={busy||subLoading} onChange={event=>{setSelectedNode(event.target.value);setError('');setNotice('');}}>
    <option value="">{subLoading?'Загружаю узлы подписки…':'Узел по умолчанию'}</option>
    {subNodes.map(node=><option key={node.name} value={node.name}>{node.name}{node.selected?' (текущий)':''}</option>)}
   </Vybor></label>}
   {subSourceId&&subError&&<p className="tab-route-error" role="alert">{subError}</p>}
   {routeChanged&&<p id="tab-route-profile-warning" className="tab-route-warning">Страница перезагрузится. У другого пути отдельный профиль — может понадобиться повторный вход.</p>}
   <div className="tab-route-exit"><span>Фактический выход: {checking?'проверяется…':exit?exit.ip+' · '+countryName(exit.country):exitError?'ошибка проверки':'не проверен'}</span><button type="button" disabled={checking||busy} onClick={()=>void checkExit()}>{checking?'Проверяю…':'Проверить IP'}</button></div>
   {exit&&<small className="muted">{exit.ms} мс · {new Date(exit.checked*1000).toLocaleTimeString()}</small>}
   {exitError&&<p className="tab-route-error" role="alert">{exitError}</p>}
   {problem&&<p role="alert">{problem}</p>}
   {(error||tab.route_error)&&<p className="tab-route-error" role="alert">{error||tab.route_error}</p>}
   {notice&&<p role="status">{notice}</p>}
   {busy&&<p role="status" aria-live="polite">Меняем путь…</p>}
   <div className="knopki"><button ref={cancel} type="button" disabled={busy} onClick={onClose}>Отмена</button><button type="button" className="glavnaya" disabled={busy||!choices||!choiceAvailable||!routeStateKnown(tab)||(!routeChanged&&!tab.route_error)} onClick={()=>void apply()}>{busy?'Применяем…':'Применить путь'}</button></div>
  </section>;
}
