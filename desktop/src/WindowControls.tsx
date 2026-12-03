import {getCurrentWindow} from '@tauri-apps/api/window';
export default function WindowControls(){
 const win=getCurrentWindow();
 const run=(action:()=>Promise<unknown>)=>{void action().catch(()=>{});};
 return <><div className="window-resize-edges" aria-hidden="true">{(["North","South","East","West","NorthEast","NorthWest","SouthEast","SouthWest"] as const).map(edge=><div key={edge} data-resize-edge={edge} onMouseDown={e=>{if(e.button!==0)return;e.preventDefault();e.stopPropagation();run(()=>win.startResizeDragging(edge));}}/>)}</div><div className="window-drag-space" data-window-drag-region onMouseDown={e=>{if(e.button!==0)return;e.preventDefault();run(()=>e.detail===2?win.toggleMaximize():win.startDragging());}} aria-hidden="true"/><div className="window-controls"><button type="button" aria-label="Свернуть окно" onClick={()=>run(()=>win.minimize())}>─</button><button type="button" aria-label="Развернуть или восстановить окно" onClick={()=>run(()=>win.toggleMaximize())}>□</button><button type="button" aria-label="Закрыть окно" className="window-close" onClick={()=>run(()=>win.close())}>×</button></div></>;
}
