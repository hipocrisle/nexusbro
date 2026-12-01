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
export default function DownloadPanel({onAll}:{onAll:()=>void}){
 const [rows,setRows]=useState<DownloadRow[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState<string|null>(null);
 useEffect(()=>{
  let alive=true,running=false,again=false;
  async function refresh(){if(running){again=true;return;}running=true;try{const data=await invoke<DownloadRow[]>('popup_downloads_list');if(alive){setRows(data);setError('');}}catch(e){if(alive)setError(String(e));}finally{running=false;if(again&&alive){again=false;void refresh();}}}
  const off=listenWindow('zagruzki-izmenilis',()=>void refresh());
  void off.then(()=>refresh()).catch(e=>{if(alive)setError(String(e));});
  // Fetch even before this initially hidden owned window has been shown.
  void refresh();
  return()=>{alive=false;void off.then(f=>f()).catch(()=>{});};
 },[]);
 async function action(d:DownloadRow,action:string){setBusy(d.id);setError('');try{await invoke('popup_download_action',{superId:d.super_id,id:d.id,action});}catch(e){setError(String(e));}finally{setBusy(null);}}
 const recent=[...rows.filter(activeDownload),...rows.filter(d=>!activeDownload(d))].slice(0,20);
 return <><header><strong>Загрузки</strong><button aria-label="Закрыть загрузки" onClick={()=>void invoke('popup_menu_dismiss',{restoreFocus:true})}>×</button></header>
 <div className="downloads-panel-list">{recent.map(d=><article key={d.id} className="download-row" data-download-id={d.id}>
  <strong className="download-filename" title={d.name}>{d.name||'Загрузка'}</strong>
  <small>{description(d)}</small>
  {activeDownload(d)&&(d.total>0&&d.percent>=0?<progress aria-label={'Загрузка: '+d.name} max={100} value={Math.min(100,Math.max(0,d.percent))}/>:<progress aria-label={'Загрузка: '+d.name}/>)}
  <div className="download-actions">{activeDownload(d)?<><button disabled={busy===d.id} onClick={()=>void action(d,d.status==='Приостановлена'?'resume':'pause')}>{d.status==='Приостановлена'?'Продолжить':'Пауза'}</button><button disabled={busy===d.id} onClick={()=>void action(d,'cancel')}>Отменить</button></>:d.status==='Готово'?<><button disabled={busy===d.id||!d.path} onClick={()=>void action(d,'open')}>Открыть файл</button><button disabled={busy===d.id||!d.path} onClick={()=>void action(d,'folder')}>Показать в папке</button></>:<button disabled={busy===d.id} onClick={()=>void action(d,'retry')}>Повторить</button>}</div>
 </article>)}{!recent.length&&<p>Загрузок пока нет</p>}</div>
 {error&&<p className="downloads-panel-error" role="alert">{error}</p>}
 <footer><button onClick={onAll}>Все загрузки</button></footer></>;
}
