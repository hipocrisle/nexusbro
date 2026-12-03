import {useRef} from 'react';
import {getCurrentWindow} from '@tauri-apps/api/window';

export default function WindowControls(){
 const win=getCurrentWindow();
 const press=useRef<{id:number;x:number;y:number}|null>(null);
 const run=(action:()=>Promise<unknown>)=>{void action().catch(()=>{});};
 return <>
  <div className="window-resize-edges" aria-hidden="true">{(["North","South","East","West","NorthEast","NorthWest","SouthEast","SouthWest"] as const).map(edge=><div key={edge} data-resize-edge={edge} onMouseDown={e=>{if(e.button!==0)return;e.preventDefault();e.stopPropagation();run(()=>win.startResizeDragging(edge));}}/>)}</div>
  <div className="window-drag-space" aria-hidden="true"
   onPointerDown={e=>{
    if(e.button!==0)return;
    press.current={id:e.pointerId,x:e.clientX,y:e.clientY};
    e.currentTarget.setPointerCapture(e.pointerId);
   }}
   onPointerMove={e=>{
    const start=press.current;
    if(!start||start.id!==e.pointerId)return;
    if(!(e.buttons&1)){press.current=null;return;}
    if(Math.hypot(e.clientX-start.x,e.clientY-start.y)<4)return;
    // Starting the native grab on mousedown can consume the second click on
    // Linux. Enter native dragging only once this gesture actually moves.
    press.current=null;
    e.currentTarget.releasePointerCapture(e.pointerId);
    e.preventDefault();
    run(()=>win.startDragging());
   }}
   onPointerUp={e=>{
    press.current=null;
    if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId);
   }}
   onPointerCancel={()=>{press.current=null;}}
   onLostPointerCapture={()=>{press.current=null;}}
   onDoubleClick={e=>{if(e.button!==0)return;e.preventDefault();run(()=>win.toggleMaximize());}}
  />
  <div className="window-controls"><button type="button" aria-label="Свернуть окно" onClick={()=>run(()=>win.minimize())}>─</button><button type="button" aria-label="Развернуть или восстановить окно" onClick={()=>run(()=>win.toggleMaximize())}>□</button><button type="button" aria-label="Закрыть окно" className="window-close" onClick={()=>run(()=>win.close())}>×</button></div>
 </>;
}
