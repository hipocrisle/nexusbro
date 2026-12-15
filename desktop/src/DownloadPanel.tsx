import {useEffect,useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
import {listenWindow} from './windowEvents';
import './downloads.css';
export type DownloadRow={id:string;super_id:string;name:string;path:string;received:number;total:number;percent:number;speed:number;status:string};
export const activeDownload=(d:DownloadRow)=>d.status==='Загружается'||d.status==='Приостановлена';
function bytes(n:number){return n>=1048576?`${(n/1048576).toFixed(1)} МБ`:n>=1024?`${Math.round(n/1024)} КБ`:`${Math.max(0,n)} Б`;}
function description(d:DownloadRow){
 if(!activeDownload(d))return d.status==='Готово'?`Готово · ${bytes(d.received)}`:d.status;
 const parts=[d.status==='Приостановлена'?'Пауза':`${bytes(d.received)}${d.total>0?' из '+bytes(d.total):''}`];
 if(d.status==='Загружается'&&d.speed>0){parts.push(bytes(d.speed)+'/с');if(d.total>d.received){const secs=Math.ceil((d.total-d.received)/d.speed);parts.push(secs<60?`${secs} с осталось`:`${Math.ceil(secs/60)} мин осталось`);}}
 return parts.join(' · ');
}
type Action='pause'|'resume'|'cancel'|'open'|'folder'|'retry';
function DownloadItem({d,onError}:{d:DownloadRow;onError:(message:string)=>void}){
 const [busy,setBusy]=useState(false);
 const name=d.name||'Загрузка';
 // Truncate only the stem so two long names ending in .txt and .exe remain distinguishable.
 const dot=name.lastIndexOf('.');
 const split=dot>0 && name.length-dot<=13 ? dot : name.length;
 async function run(action:Action){
  if(busy)return;
  setBusy(true);
  onError('');
  try{await invoke('popup_download_action',{superId:d.super_id,id:d.id,action});}
  catch(e){onError(String(e));}
  finally{setBusy(false);}
 }
 function button(action:Action,label:string){
  const missingPath=(action==='open'||action==='folder')&&!d.path;
  return <button aria-description={name} disabled={missingPath} aria-disabled={busy||missingPath}
   onClick={()=>void run(action)}>{label}</button>;
 }
 const paused=d.status==='Приостановлена';
 return <article className="download-row" data-download-id={d.id} aria-label={name}>
  <strong className="download-filename" title={name}>
   <bdi>{name.slice(0,split)}</bdi>{split<name.length&&<span>{name.slice(split)}</span>}
  </strong>
  <small>{description(d)}</small>
  {activeDownload(d)&&<progress aria-label={'Загрузка: '+name} max={100}
    value={d.total>0&&d.percent>=0?Math.min(100,d.percent):undefined}/>}
  <div className="download-actions">
   {activeDownload(d)?<>
    {paused?button('resume','Продолжить'):button('pause','Пауза')}
    {button('cancel','Отменить')}
   </>:d.status==='Готово'?<>
    {button('open','Открыть файл')}
    {button('folder','Показать в папке')}
   </>:button('retry','Повторить')}
  </div>
 </article>;
}
export default function DownloadPanel({onAll}:{onAll:()=>void}){
 const [rows,setRows]=useState<DownloadRow[]>([]),[error,setError]=useState(''),[actionError,setActionError]=useState('');
 useEffect(()=>{
  let alive=true,running=false,again=false;
  async function refresh(){if(running){again=true;return;}running=true;try{const data=await invoke<DownloadRow[]>('popup_downloads_list');if(alive){setRows(data);setError('');}}catch(e){if(alive)setError(String(e));}finally{running=false;if(again&&alive){again=false;void refresh();}}}
  const off=listenWindow('zagruzki-izmenilis',()=>void refresh());
  void off.then(()=>refresh()).catch(e=>{if(alive)setError(String(e));});
  // Fetch even before this initially hidden owned window has been shown.
  void refresh();
  return()=>{alive=false;void off.then(f=>f()).catch(()=>{});};
 },[]);
 const recent=[...rows.filter(activeDownload),...rows.filter(d=>!activeDownload(d))].slice(0,20);
 return <><header><strong>Загрузки</strong><button aria-label="Закрыть загрузки" onClick={()=>void invoke('popup_menu_dismiss',{restoreFocus:true})}>×</button></header>
 <div className="downloads-panel-list">
  {recent.map(d=><DownloadItem key={d.id} d={d} onError={setActionError}/>)}
  {!recent.length&&!error&&<p>Загрузок пока нет</p>}
 </div>
 {(error||actionError)&&<p className="downloads-panel-error" role="alert" tabIndex={0}>{error||actionError}</p>}
 <footer><button onClick={onAll}>Все загрузки</button></footer></>;
}
