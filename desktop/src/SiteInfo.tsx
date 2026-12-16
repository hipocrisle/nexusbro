import {useCallback,useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {invoke} from '@tauri-apps/api/core';
import {listenWindow} from './windowEvents';
import Icon from './Icons';
import './siteInfo.css';
type SiteTab={id:number;adres:string;browser_id?:number;route_generation?:number;route_pending?:boolean;memory_pending?:boolean;zagruzka:boolean};
export type SiteInfoSnapshot={tip:'site-info';request:string;id:number;browser_id?:number;route_generation?:number;frame_id?:string;navigation_epoch?:number;expected_url?:string;actual_url?:string;state:'https'|'http'|'warning'|'internal'|'unavailable';secure_connection?:boolean;cert_status?:number;cert_error?:boolean;content_status?:number;tls_version?:string;reputation:'unknown';error?:string;certificate?:{subject_cn?:string|null;subject?:string|null;issuer_cn?:string|null;issuer?:string|null;issuer_org?:string[];valid_from_unix_ms?:number|null;valid_to_unix_ms?:number|null;serial_hex?:string|null;sha256?:string|null}};
let sequence=0;
function useSiteInfo(owner:string|null,tab:SiteTab|undefined){
 const [snapshot,setSnapshot]=useState<SiteInfoSnapshot|null>(null),[error,setError]=useState('');
 const latest=useRef({owner,tab});latest.current={owner,tab};
 const pending=useRef<{request:string;owner:string;tab:number;browser:number;url:string;generation:number}|null>(null);
 const subscribed=useRef<Promise<void>>(Promise.resolve()),alive=useRef(false),timer=useRef<ReturnType<typeof setTimeout>>();
 const refresh=useCallback(async()=>{
  const {owner,tab}=latest.current;
  if(!owner||!tab||!tab.browser_id||tab.route_generation===undefined||tab.route_pending||tab.memory_pending||tab.zagruzka){pending.current=null;setSnapshot(null);return;}
  const request='site-'+Date.now().toString(36)+'-'+(++sequence).toString(36);
  const binding={request,owner,tab:tab.id,browser:tab.browser_id,url:tab.adres,generation:tab.route_generation};
  pending.current=binding;setError('');setSnapshot(null);clearTimeout(timer.current);
  try{await subscribed.current;}catch(value){if(alive.current&&pending.current===binding){pending.current=null;setError(String(value));}return;}
  if(!alive.current||pending.current!==binding)return;
  timer.current=setTimeout(()=>{if(alive.current&&pending.current===binding){pending.current=null;setError('Движок не ответил. Повторите проверку.');}},5000);
  try{await invoke('obychnaya_komanda',{id:owner,komanda:{deystvie:'site_info',id:tab.id,request,expected_browser:tab.browser_id,expected_url:tab.adres,expected_route_generation:tab.route_generation}});}
  catch(value){if(alive.current&&pending.current===binding){clearTimeout(timer.current);pending.current=null;setError(String(value));}}
 },[]);
 useEffect(()=>{
  alive.current=true;
  const off=listenWindow<{super_id:string;data:SiteInfoSnapshot}>('stranica-ui',event=>{
   const binding=pending.current,data=event.payload.data,current=latest.current;
   if(!alive.current||!binding||event.payload.super_id!==binding.owner||data.tip!=='site-info'||data.request!==binding.request||data.id!==binding.tab)return;
   if(current.owner!==binding.owner||current.tab?.id!==binding.tab||current.tab?.browser_id!==binding.browser||current.tab?.adres!==binding.url||current.tab?.route_generation!==binding.generation||current.tab?.zagruzka||current.tab?.route_pending||current.tab?.memory_pending)return;
   if(data.state!=='unavailable'&&(data.browser_id!==binding.browser||data.expected_url!==binding.url||data.route_generation!==binding.generation))return;
   clearTimeout(timer.current);pending.current=null;setSnapshot(data);
  });
  subscribed.current=off.then(()=>{});
  return()=>{alive.current=false;pending.current=null;clearTimeout(timer.current);void off.then(stop=>stop()).catch(()=>{});};
 },[]);
 useEffect(()=>{setSnapshot(null);setError('');void refresh();return()=>{pending.current=null;clearTimeout(timer.current);};},[owner,tab?.id,tab?.browser_id,tab?.adres,tab?.route_generation,tab?.route_pending,tab?.memory_pending,tab?.zagruzka,refresh]);
 return{snapshot,error,refresh};
}
let visibilityQueue:Promise<unknown>=Promise.resolve(),visibilityEpoch=0;
function visibility(visible:boolean){const next=visibilityQueue.catch(()=>{}).then(()=>invoke('pokazat_dvizhki',{vidno:visible}));visibilityQueue=next.catch(()=>{});return next;}
const otherDialogs='.zatemnenie,[role=dialog],[role=alertdialog],.browser-lock-screen,.settings-overlay,.security-overlay';
function date(value:number|null|undefined){return value==null?'Не предоставлено движком':new Date(value).toLocaleString();}
function SiteInfoDialog({snapshot,error,refresh,onClose,onError}:{snapshot:SiteInfoSnapshot|null;error:string;refresh:()=>Promise<void>;onClose:()=>void;onError:(message:string)=>void}){
 const [ready,setReady]=useState(false),[section,setSection]=useState<'connection'|'certificate'>('connection');
 const close=useRef<HTMLButtonElement>(null),callbacks=useRef({onClose,onError});callbacks.current={onClose,onError};
 useEffect(()=>{
  let alive=true;const previous=document.activeElement;
  const other=()=>[...document.querySelectorAll(otherDialogs)].some(el=>!el.closest('[data-site-info-root]'));
  if(other()){callbacks.current.onClose();return;}
  ++visibilityEpoch;const hidden=visibility(false);
  void hidden.then(()=>{if(!alive)return;if(other()){callbacks.current.onClose();return;}setReady(true);}).catch(value=>{if(alive){callbacks.current.onError(String(value));callbacks.current.onClose();}});
  const observer=new MutationObserver(()=>{if(other())callbacks.current.onClose();});observer.observe(document.body,{childList:true,subtree:true});
  return()=>{alive=false;observer.disconnect();const epoch=++visibilityEpoch;void hidden.catch(()=>{}).then(()=>requestAnimationFrame(()=>{
   if(epoch!==visibilityEpoch||document.querySelector(otherDialogs))return;
   void visibility(true).then(()=>{if(document.querySelector(otherDialogs))void visibility(false).catch(()=>{});}).catch(()=>{});
   if(previous instanceof HTMLElement&&previous.isConnected)previous.focus();
  }));};
 },[]);
 useEffect(()=>{if(ready)close.current?.focus();},[ready]);
 if(!ready)return null;
 const cert=snapshot?.certificate;
 const title=snapshot?.state==='https'?'Соединение зашифровано':snapshot?.state==='http'?'Соединение не зашифровано':snapshot?.state==='warning'?'Есть замечания к соединению':snapshot?.state==='internal'?'Внутренняя страница браузера':'Состояние соединения не подтверждено';
 let hostname='';try{hostname=snapshot?.expected_url?new URL(snapshot.expected_url).hostname:'';}catch{}
 return createPortal(<div className="site-info-overlay" data-site-info-root="true"><section className="site-info-dialog" data-site-info-state={snapshot?.state||'loading'} role="dialog" aria-modal="true" aria-label="Информация о сайте" onKeyDown={event=>{
  if(event.key==='Escape'){event.preventDefault();event.stopPropagation();onClose();}
  if(event.key==='Tab'){const buttons=[...event.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')];const first=buttons[0],last=buttons[buttons.length-1];if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus();}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus();}}
 }}>
  <header className="site-info-header"><div><p>{hostname||'Текущая вкладка'}</p><h2>Информация о сайте</h2></div><button type="button" className="icon-button" ref={close} aria-label="Закрыть информацию о сайте" title="Закрыть · Esc" onClick={onClose}><Icon name="close"/></button></header>
  <nav className="site-info-tabs" aria-label="Сведения о сайте"><button type="button" aria-pressed={section==='connection'} className={section==='connection'?'selected':''} onClick={()=>setSection('connection')}>Соединение</button><button type="button" aria-pressed={section==='certificate'} className={section==='certificate'?'selected':''} onClick={()=>setSection('certificate')}>Сертификат</button></nav>
  <div className="site-info-content" key={section}>
   {error&&<p role="alert" className="site-info-error">{error}</p>}
   {!snapshot&&!error&&<p role="status" className="site-info-muted">Получаем сведения от движка…</p>}
   {section==='connection'?<>
    <div className={'site-info-transport '+(snapshot?.state||'unavailable')}><Icon name={snapshot?.state==='https'?'lock':'info'} size={23}/><div><h3>{title}</h3><p>{snapshot?.state==='https'?'Движок подтвердил HTTPS-соединение текущей страницы. Это не проверка добросовестности сайта.':snapshot?.state==='http'?'Передаваемые данные могут быть видны или изменены участниками сети.':snapshot?.state==='warning'?'Проверьте статус сертификата и смешанного содержимого ниже.':snapshot?.state==='internal'?'У этой внутренней страницы нет собственного внешнего TLS-сертификата.':'Не удалось получить подтверждённые сведения о текущем соединении.'}</p></div></div>
    <div className="site-info-reputation"><Icon name="shieldQuestion" size={22}/><div><strong>Репутация сайта не проверена</strong><p>Проверка мошеннических сайтов не подключена. Шифрование соединения и блокировка рекламы не подтверждают безопасность сайта.</p></div></div>
    {snapshot&&<dl className="site-info-fields"><dt>Протокол</dt><dd>{snapshot.state==='http'?'HTTP':snapshot.state==='internal'?'Внутренняя страница':snapshot.tls_version||'Не определён'}</dd><dt>Сертификат</dt><dd>{snapshot.cert_error===false?'Движок не сообщил ошибок':snapshot.cert_error===true?'Движок сообщил об ошибке (код '+snapshot.cert_status+')':'Не предоставлен'}</dd><dt>Смешанное содержимое</dt><dd>{snapshot.content_status===0?'Движок не сообщил о смешанном содержимом':snapshot.content_status!==undefined?'Движок сообщил о небезопасном содержимом (код '+snapshot.content_status+')':'Не определено'}</dd></dl>}
   </>:cert?<dl className="site-info-fields certificate-fields"><dt>Кому выдан</dt><dd>{cert.subject_cn||cert.subject||'Не предоставлено'}</dd><dt>Кем выдан</dt><dd>{cert.issuer_cn||cert.issuer||'Не предоставлено'}</dd><dt>Организация</dt><dd>{cert.issuer_org?.join(', ')||'Не предоставлено'}</dd><dt>Действует с</dt><dd>{date(cert.valid_from_unix_ms)}</dd><dt>Действует до</dt><dd>{date(cert.valid_to_unix_ms)}</dd><dt>Серийный номер</dt><dd><code>{cert.serial_hex||'Не предоставлен'}</code></dd><dt>Отпечаток SHA-256</dt><dd data-site-info-sha256={cert.sha256||''}><code>{cert.sha256||'Не предоставлен движком'}</code></dd></dl>:<div className="site-info-no-certificate"><Icon name="info" size={28}/><h3>Сертификат не предоставлен</h3><p>Он доступен только для текущего подтверждённого HTTPS-соединения. Для HTTP и внутренних страниц сертификата нет.</p></div>}
  </div>
  <footer className="site-info-footer"><span>Сведения текущей страницы от CEF</span><button type="button" onClick={()=>void refresh()}>Проверить снова</button></footer>
 </section></div>,document.body);
}
export function SiteInfoButton({owner,tab,onError}:{owner:string|null;tab:SiteTab|undefined;onError:(message:string)=>void}){
 const [open,setOpen]=useState(false);const{snapshot,error,refresh}=useSiteInfo(owner,tab);
 useEffect(()=>setOpen(false),[owner,tab?.id,tab?.browser_id,tab?.adres,tab?.route_generation,tab?.zagruzka,tab?.route_pending,tab?.memory_pending]);
 const state=snapshot?.state||'unavailable';
 const label=state==='https'?'Соединение зашифровано. Информация о сайте':state==='http'?'Соединение не зашифровано. Информация о сайте':state==='warning'?'Замечания к соединению. Информация о сайте':'Информация о сайте и соединении';
 return <><button type="button" className={'site-info-button '+state} aria-label={label} title={label} disabled={!owner||!tab?.browser_id||tab.memory_pending||tab.route_pending||tab.zagruzka} onClick={()=>{setOpen(true);void refresh();}}><Icon name={state==='https'?'lock':'info'} size={17}/></button>{open&&<SiteInfoDialog snapshot={snapshot} error={error} refresh={refresh} onClose={()=>setOpen(false)} onError={onError}/>}</>;
}
