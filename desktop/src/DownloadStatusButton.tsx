import {useEffect,useRef,useState} from "react";
import {invoke} from "@tauri-apps/api/core";
import {listenWindow as listen} from "./windowEvents";
import Icon from "./Icons";
import {editableTarget} from "./addressSelection";
import {openDownloadsPanel} from "./nativeMenu";
import type {DownloadRow} from "./DownloadPanel";
import "./downloads.css";

type Row=DownloadRow;
const seenDownloads=new Set<string>();
let initialized=false;
const activeRow=(d:Row)=>d.status==='Загружается'||d.status==='Приостановлена';

/** Компактная кнопка текущих загрузок в адресной панели. Показывает только
 * реальные backend-факты: счётчик активных; процент — лишь когда у ВСЕХ
 * активных известен размер (взвешенно по байтам), иначе без процента.
 * Обновления — по событию zagruzki-izmenilis и при возврате видимости;
 * никакого фонового опроса. */
export default function DownloadStatusButton({superId}:{superId:string|null}){
 const button=useRef<HTMLButtonElement>(null),opened=useRef(false),scope=useRef(superId);
 scope.current=superId;
 async function show(){if(opened.current||!button.current)return;opened.current=true;try{await openDownloadsPanel(button.current.getBoundingClientRect());}catch(e){console.error("Панель загрузок:",e);}finally{opened.current=false;}}
 const [rows,setRows]=useState<Row[]>([]);
 const inflight=useRef(false),pending=useRef(false),alive=useRef(true);
 async function refresh(){
  if(!alive.current||document.visibilityState!=='visible')return;
  if(inflight.current){pending.current=true;return;}
  inflight.current=true;
  try{const result=await invoke<Row[]>('zagruzki_spisok');if(alive.current){
   setRows(result);
   const fresh=initialized&&result.some(d=>!seenDownloads.has(d.id)&&d.super_id===scope.current&&(!!d.path||d.received>0));
   for(const d of result)if(d.path||d.received>0||!activeRow(d))seenDownloads.add(d.id);
   initialized=true;
   if(fresh&&!editableTarget(document.activeElement)&&!document.querySelector('.zatemnenie,[role="dialog"]'))void show();
  }}
  catch{/* ошибки списка показывает открытая библиотека */}
  finally{inflight.current=false;if(pending.current&&alive.current){pending.current=false;void refresh();}}
 }
 useEffect(()=>{alive.current=true;
  const off=listen('zagruzki-izmenilis',()=>void refresh());
  void off.then(()=>{if(alive.current)void refresh();}).catch(()=>{});
  const visible=()=>{if(document.visibilityState==='visible')void refresh();};
  document.addEventListener('visibilitychange',visible);
  return()=>{alive.current=false;document.removeEventListener('visibilitychange',visible);void off.then(f=>f());};
 },[]);
 const active=rows.filter(activeRow);

 const known=active.every(d=>d.total>0&&d.percent>=0);
 const totalBytes=active.reduce((sum,d)=>sum+Math.max(0,d.total),0);
 const receivedBytes=active.reduce((sum,d)=>sum+Math.max(0,d.received),0);
 const percent=known&&totalBytes>0?Math.min(100,Math.round(receivedBytes*100/totalBytes)):null;
 return <button ref={button} type="button" className="downloads-status" title={active.length?'Текущие загрузки':'Загрузки'}
  aria-label={!active.length?'Загрузки':percent===null?`Текущие загрузки: ${active.length}`:`Текущие загрузки: ${active.length}, ${percent}%`}
  onClick={()=>void show()}>
  <span className="downloads-status-icon"><Icon name="download" size={17}/>{active.length>0&&<svg className={percent===null?'download-ring indeterminate':'download-ring'} viewBox="0 0 32 32" aria-hidden="true"><circle className="download-ring-track" cx="16" cy="16" r="14"/><circle cx="16" cy="16" r="14" pathLength="100" strokeDasharray={`${percent===null?28:percent} 100`}/></svg>}</span>{active.length>0&&<b>{active.length}</b>}
  {active.length>0&&percent!==null&&<i aria-hidden="true">{percent}%</i>}
 </button>;
}
