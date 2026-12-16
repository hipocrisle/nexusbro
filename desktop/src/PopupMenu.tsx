import {useEffect,useLayoutEffect,useRef,useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
import './PopupMenu.css';
import {RoutePanel} from './TabRouteSelector';
import TabSearch from './TabSearch';
import DownloadPanel from './DownloadPanel';
import {shortcutKey} from './shortcuts';
type Payload={view?:string;items:({text:string;enabled:boolean}|null)[];theme:{colors:Record<string,[number,number,number]>;font_family:string;font_size:number}};
export default function PopupMenu(){
 const [menu,setMenu]=useState<Payload|null>(null),[error,setError]=useState(''),[kbd,setKbd]=useState(false);
 const panel=useRef<HTMLDivElement>(null),chosen=useRef(false);
 async function dismiss(restore_focus=false){if(chosen.current)return;chosen.current=true;await invoke('popup_menu_dismiss',{restoreFocus:restore_focus}).catch(()=>{});}
 async function select(index:number){if(chosen.current)return;chosen.current=true;await invoke('popup_menu_choose',{index}).catch(()=>{});}
 useEffect(()=>{
  let alive=true;
  void invoke<Payload>('popup_menu_data').then(data=>{
   if(!alive)return;
   const root=document.documentElement;root.dataset.popup='menu';
   for(const [key,color] of Object.entries(data.theme.colors))root.style.setProperty(key,`rgb(${color.join(',')})`);
   root.style.setProperty('--font-ui',data.theme.font_family);root.style.setProperty('--font-size-ui',data.theme.font_size+'px');root.style.setProperty('--popup-row',(data.theme.font_size+20)+'px');
   root.style.colorScheme=data.theme.colors['--fon2'].reduce((a,b)=>a+b,0)>480?'light':'dark';
   setMenu(data);
  }).catch(()=>{if(alive)setError('Меню недоступно');});
  return()=>{alive=false;};
 },[]);
 useLayoutEffect(()=>{
  if(!menu)return;
  let cancelled=false;
  // Hidden WebViews may suspend requestAnimationFrame. React has committed the
  // themed DOM here; force layout before showing the owner-bound native popup.
  panel.current?.getBoundingClientRect();
  void invoke('popup_menu_ready').then(()=>{
   if(cancelled)return;
   if(menu.view==='tabs'||menu.view==='downloads'||menu.view==='route'){
    const first=panel.current?.querySelector<HTMLElement>('input')||panel.current?.querySelector<HTMLElement>('button:not(:disabled)');
    (first||panel.current)?.focus();
   }else{
    panel.current?.focus();
   }
  }).catch(()=>{});
  return()=>{cancelled=true;};
 },[menu]);
 if(menu?.view==='route')return <div ref={panel} className="route-panel" tabIndex={-1} onKeyDown={event=>{
  if(event.ctrlKey&&event.shiftKey&&shortcutKey(event)==='l'){event.preventDefault();void invoke('popup_menu_lock');}
  if(event.key==='Escape'&&!event.defaultPrevented)void dismiss(true);
 }}>
  <RoutePanel onClose={()=>void dismiss(true)}/>
 </div>;
 return <div ref={panel} className={menu?.view==='tabs'?'tab-search-popup':menu?.view==='downloads'?'downloads-panel':'nexus-popup-menu'} data-kbd={kbd?'1':undefined} tabIndex={-1} role={menu?.view==='tabs'||menu?.view==='downloads'?'dialog':'menu'} aria-label={menu?.view==='tabs'?'Поиск по вкладкам':menu?.view==='downloads'?'Загрузки':'Меню NexusBro'} onPointerMove={()=>{if(kbd)setKbd(false);}} onContextMenu={e=>e.preventDefault()} onKeyDown={e=>{
  if(menu?.view==='downloads'&&e.ctrlKey&&!e.shiftKey&&!e.altKey&&shortcutKey(e)==='j'){e.preventDefault();void select(0);return;}
  if(e.ctrlKey&&e.shiftKey&&!e.altKey&&shortcutKey(e)==='l'){e.preventDefault();void invoke('popup_menu_lock');return;}
  if(e.key==='Escape'||(e.key==='Tab'&&menu?.view!=='downloads'&&menu?.view!=='tabs')){e.preventDefault();void dismiss(true);return;}
  if(menu?.view==='downloads'||menu?.view==='tabs')return;
  const buttons=Array.from(panel.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')||[]);
  if(!buttons.length)return;
  const current=buttons.indexOf(document.activeElement as HTMLButtonElement);
  let next:number|undefined;
  if(e.key==='ArrowDown')next=current<0?0:(current+1)%buttons.length;
  else if(e.key==='ArrowUp')next=current<=0?buttons.length-1:current-1;
  else if(e.key==='Home')next=0;
  else if(e.key==='End')next=buttons.length-1;
  if(next!==undefined){e.preventDefault();setKbd(true);buttons[next]?.focus();buttons[next]?.scrollIntoView({block:'nearest'});}
 }}>
 {menu?.view==='tabs'?<TabSearch popup onClose={()=>void dismiss(true)}/>:menu?.view==='downloads'?<DownloadPanel onAll={()=>void select(0)}/>:menu?.items.map((item,index)=>{
   if(!item)return <div key={index} role="separator" className="nexus-popup-separator"/>;
   const [label,...keys]=item.text.split('\t');
   const shortcut=keys.join(' ');
   // Keep the native accessible name and index, including CEF's check mark.
   const checked=label.startsWith('✓ ');
   return <button type="button" role="menuitem" aria-label={label} key={index}
     disabled={!item.enabled} data-checked={checked||undefined}
     onPointerEnter={event=>{
       const button=event.currentTarget;
       const text=button.querySelector('span');
       const hint=button.querySelector('kbd');
       if((text&&text.scrollWidth>text.clientWidth)||(hint&&hint.scrollWidth>hint.clientWidth)){
         button.title=[label,shortcut].filter(Boolean).join(' · ');
       }else button.removeAttribute('title');
     }}
     onClick={()=>void select(index)}>
     <span>{checked?<><b aria-hidden="true">✓ </b>{label.slice(2)}</>:label}</span>
     {shortcut&&<kbd aria-hidden="true">{shortcut}</kbd>}
   </button>;
 })}
 {error&&<span role="alert">{error}</span>}
 </div>;
}
