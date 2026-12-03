#!/usr/bin/env python3
"""One-app native essentials acceptance on disposable Windows/Linux runners.

Uses real Tauri IPC/CEF, physical keys/clicks, real loopback HTTP and OS process
measurements. Inspector JS observes state; it never injects application events,
network failures, button clicks or replacement IPC results. Not run on DE-1.
"""
import argparse
import collections
import http.server
import json
import os
import pathlib
import socket
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import psutil
import websocket
from client import Client
from security_native import Device, call, js_wait, painted, require, settings, super_record, wait_for
from tab_routes import WindowsDevice, WindowsClient, activate_saved, click_control, write_json
from download_popup_probe import connect_popup
from youtube_player_native import OwnedWindowManager


def keys(device, *names):
    if sys.platform == 'win32':
        import pyautogui
        pyautogui.hotkey(*names)
    else:
        linux = {'esc':'Escape','enter':'Return'}
        chord = '+'.join(linux.get(name,name) for name in names)
        subprocess.run(['xdotool','key','--clearmodifiers',chord],
            env={**os.environ,'DISPLAY':device.display},check=True,timeout=5)



def fill_search(client,text):
    selector='input[aria-label="Найти вкладку или супервкладку"]'
    if sys.platform!='win32':
        client.fill(selector,text)
        return
    # These fixture queries are deliberately ASCII; no clipboard or DOM input
    # injection is used. WindowsClient inherits a Linux-only fill() otherwise.
    require(text.isascii(),'Physical search fixture requires an ASCII query')
    import pyautogui
    client.click(selector)
    pyautogui.hotkey('ctrl','a')
    pyautogui.write(text,interval=.01)
    js_wait(client,'document.querySelector('+json.dumps(selector)+').value==='+json.dumps(text),
            'Physical Windows typing did not reach the actual search input',5)


def foreground(client):
    call(client,'fokus_obolochke')
    click_control(client,'input[aria-label="Адрес страницы"]',15)
    js_wait(client,'document.hasFocus()&&document.activeElement?.getAttribute("aria-label")==="Адрес страницы"',
            'Native shell address did not own physical keyboard focus')


def focus_initial_shell(client):
    """Bring the actual main WebView forward before the first physical tab click.

    Its address input can legitimately be disabled while restored rows are lazy.
    Do not use foreground(), whose editable-address assertion belongs after load.
    """
    require(client.js('window.__TAURI_INTERNALS__?.metadata?.currentWindow?.label')=='main',
            'Initial activation inspector does not belong to the main native shell')
    call(client,'fokus_obolochke')
    js_wait(client,'document.hasFocus()',
            'Initial main shell did not own desktop focus before physical activation',15)
    painted(client)


def copy_failure_logs(device,out,report):
    if not device:return
    sources=list(device.root.glob('*.log'))
    if device.data.exists():
        sources.extend(device.data.glob('zhurnal*.log'))
        for pattern in ('profili/*/engine.log','profili/*/engine.log.1','profili/*/cef*.log'):
            sources.extend(device.data.glob(pattern))
    copied=[];errors=[]
    for index,source in enumerate(sorted(set(sources))):
        if not source.is_file() or source.is_symlink():continue
        target=out/('failure-owned-'+str(index)+'-'+source.name+('' if source.name.endswith('.log') else '.log'))
        try:shutil.copyfile(source,target);copied.append(target.name)
        except OSError as error:errors.append(type(error).__name__)
    report['failure_logs']=copied
    if errors:report['failure_log_copy_errors']=errors


def failure_diagnostics(device,out,report):
    """Owned-window IDs, rectangles and focus only; never read form values/text."""
    if not device:return
    try:
        from PIL import ImageGrab
        ImageGrab.grab(**({'xdisplay':device.display} if sys.platform!='win32' else {})).save(out/'native-failure-full-screen.png')
        report['failure_full_screen_saved']=True
    except Exception as error:report['failure_screenshot_error']=type(error).__name__
    observers=[]
    for label,observer in getattr(device,'essentials_clients',{}).items():
        try:
            state=observer.js('(()=>{const e=document.activeElement,r=e?.getBoundingClientRect();return {document_has_focus:document.hasFocus(),window_width:innerWidth,window_height:innerHeight,active_tag:e?.tagName??null,active_disabled:!!e?.disabled,active_rect:r?[r.x,r.y,r.width,r.height]:null}})()')
            observers.append({'window':label,'state':state})
        except Exception as error:observers.append({'window':label,'error_type':type(error).__name__})
    report['failure_shell_focus']=observers
    try:
        process=psutil.Process(device.app.pid)
        pids={process.pid}|{p.pid for p in process.children(recursive=True)}
        if sys.platform=='win32':
            import ctypes
            from ctypes import wintypes
            user=ctypes.WinDLL('user32',use_last_error=True)
            user.GetForegroundWindow.restype=wintypes.HWND
            user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
            user.GetWindowThreadProcessId.restype=wintypes.DWORD
            user.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
            user.IsWindowVisible.argtypes=[wintypes.HWND]
            callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
            user.EnumWindows.argtypes=[callback_type,wintypes.LPARAM]
            windows=[]
            def collect(hwnd,_parameter):
                pid=wintypes.DWORD();thread=user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
                if pid.value in pids:
                    rect=wintypes.RECT();have_rect=user.GetWindowRect(hwnd,ctypes.byref(rect))
                    windows.append({'handle':int(hwnd),'pid':pid.value,'thread':thread,'visible':bool(user.IsWindowVisible(hwnd)),
                        'rect':[rect.left,rect.top,rect.right,rect.bottom] if have_rect else None})
                return True
            user.EnumWindows(callback_type(collect),0)
            hwnd=user.GetForegroundWindow();pid=wintypes.DWORD();thread=user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
            class GuiThreadInfo(ctypes.Structure):
                _fields_=[('size',wintypes.DWORD),('flags',wintypes.DWORD),('active',wintypes.HWND),('focus',wintypes.HWND),('capture',wintypes.HWND),('menu',wintypes.HWND),('move_size',wintypes.HWND),('caret',wintypes.HWND),('caret_rect',wintypes.RECT)]
            user.GetGUIThreadInfo.argtypes=[wintypes.DWORD,ctypes.POINTER(GuiThreadInfo)]
            gui=GuiThreadInfo();gui.size=ctypes.sizeof(gui)
            info={'foreground_handle':int(hwnd or 0),'foreground_pid':pid.value,'foreground_thread':thread,'owned_windows':windows}
            if user.GetGUIThreadInfo(thread,ctypes.byref(gui)):
                info.update({'active_handle':int(gui.active or 0),'focus_handle':int(gui.focus or 0),'capture_handle':int(gui.capture or 0)})
            report['failure_os_focus']=info
        else:
            env={**os.environ,'DISPLAY':device.display}
            focus=subprocess.run(['xdotool','getwindowfocus'],env=env,capture_output=True,text=True,timeout=3)
            windows=[]
            for pid in pids:
                result=subprocess.run(['xdotool','search','--onlyvisible','--pid',str(pid)],env=env,capture_output=True,text=True,timeout=3)
                if result.returncode==0:windows.extend({'handle':int(xid),'pid':pid} for xid in result.stdout.splitlines() if xid.isdigit())
            report['failure_os_focus']={'focus_handle':int(focus.stdout.strip()) if focus.returncode==0 and focus.stdout.strip().isdigit() else None,'owned_visible_windows':windows}
    except Exception as error:report['failure_os_focus_error']=type(error).__name__
    copy_failure_logs(device,out,report)


def task_native_focus_snapshot(device,client=None):
    """Read-only Linux XRes creator role; does NOT claim exact main ancestry."""
    if sys.platform!='linux':return {'available':False,'unsupported_platform':True}
    native=None
    try:
        if sys.platform=='linux':
            from x11_owned_cef_focus import NativeX11
        from resource_soak import kernel_birth
        family={device.app.pid}|{p.pid for p in psutil.Process(device.app.pid).children(recursive=True)}
        require(len(family)<=128,'Owned focus family bound exceeded')
        native=NativeX11(device.display);focus=native.input_focus();pid=native.pid_of(focus)
        role='other'
        if pid in family:
            process=psutil.Process(pid);birth=kernel_birth(pid,'linux_ticks');args=process.cmdline()
            if pathlib.Path(process.exe()).resolve()==device.exe.resolve() and kernel_birth(pid,'linux_ticks')==birth:
                role='owned_cef' if '--nb-dvizhok' in args or any(arg.startswith('--type=') for arg in args) else 'owned_shell'
        result={'available':True,'focus_role':role,'main_ancestry_checked':False}
        if client is not None:
            require(client.js('window.__TAURI_INTERNALS__.metadata.currentWindow.label')=='main','WM acknowledgement requires main inspector')
            owners=[]
            for member in family:
                try:
                    process=psutil.Process(member);args=process.cmdline()
                    if pathlib.Path(process.exe()).resolve()==device.exe.resolve() and '--nb-dvizhok' not in args and not any(arg.startswith('--type=') for arg in args):owners.append(process)
                except psutil.NoSuchProcess:pass
            require(len(owners)==1,'WM shell process identity ambiguous')
            owner=owners[0];birth=kernel_birth(owner.pid,'linux_ticks')
            # Tauri returns physical inner coordinates/size, as does X11.
            origin=call(client,'plugin:window|inner_position',label='main');size=call(client,'plugin:window|inner_size',label='main')
            expected=(origin['x'],origin['y'],size['width'],size['height'])
            env={**os.environ,'DISPLAY':device.display}
            active=subprocess.check_output(['xdotool','getactivewindow'],env=env,text=True,timeout=3).strip()
            require(active.isdecimal(),'WM active window is unavailable')
            listed=subprocess.run(['xdotool','search','--all','--onlyvisible','--pid',str(owner.pid)],env=env,capture_output=True,text=True,timeout=3)
            windows=[int(value) for value in listed.stdout.split() if value.isdecimal()]
            require(len(windows)<=16,'WM owned-window bound exceeded')
            matches=[]
            for window in windows:
                if native.pid_of(window)!=owner.pid or native.is_tooltip(window):continue
                geo=native.geometry(window)
                if geo['viewable'] and all(abs(a-b)<=1 for a,b in zip((geo['x'],geo['y'],geo['w'],geo['h']),expected)):matches.append(window)
            require(kernel_birth(owner.pid,'linux_ticks')==birth,'WM shell identity changed')
            result.update(main_geometry_matches=len(matches),wm_main_active=len(matches)==1 and matches[0]==int(active))
        return result
    except Exception as error:return {'available':False,'error_type':type(error).__name__}
    finally:
        if native:native.close()


CEF_FOCUS_HISTORY=r'''(()=>{
const internal=window.__TAURI_INTERNALS__,started=performance.now();
const state=window.__cefFocusHistory={rows:[],count:0,ready:false,failed:false};
const callback=internal.transformCallback(e=>{const p=e?.payload,d=p?.data;
if(p?.super_id!=='essentials-main'||d?.tip!=='cef-focus-trace')return;
if(!['system','navigation','unknown_source','got','take_forward','take_reverse'].includes(d.stage)||!['none','browser_window','browser_descendant','browser_parent','parent_descendant','other','unknown','unsupported'].includes(d.role))return;
state.count++;if(state.rows.length<128)state.rows.push({id:d.id,stage:d.stage,role:d.role,ms:Math.min(600000,Math.max(0,Math.round(performance.now()-started))),dom_tab_matches:document.querySelector('.obychnaya[aria-selected=true]')?.dataset.id===String(d.id)});
});
// Any is intentional: this process's 128-callback limit includes its secondary
// windows. A main-only target would miss those callbacks and miscount the cap.
internal.invoke('plugin:event|listen',{event:'stranica-ui',target:{kind:'Any'},handler:callback}).then(()=>state.ready=true).catch(()=>state.failed=true);
state.snapshot=expected=>({ready:state.ready,failed:state.failed,count:Math.min(state.count,128),source_limit:128,at_or_above_source_limit:state.count>=128,rows:state.rows.map(({id,...row})=>({...row,task_tab_matches:id===expected}))});
return true;
})()'''


TASK_INPUT_OBSERVER=r'''(()=>{
const internal=window.__TAURI_INTERNALS__,expected=__EXPECTED__,started=performance.now();
const state=window.__taskInputObservation={keys:[],events:[],cef_focus:[],shell_input:[],listener_ready:false,listener_failed:false};
const ms=()=>Math.min(60000,Math.max(0,Math.round(performance.now()-started)));
const shell=()=>({document_focus:document.hasFocus(),dom_tab_matches:document.querySelector('.obychnaya[aria-selected=true]')?.dataset.id===String(expected),dom_super_matches:document.querySelector('.vkladka.aktivna')?.dataset.superId==='essentials-main',task_dialog:!!document.querySelector('[aria-label="Диспетчер задач NexusBro"]')});
const key=e=>{if(!['Shift','Escape'].includes(e.key)||state.keys.length>=16)return;const row={type:e.type,key:e.key,trusted:e.isTrusted===true,shift:e.shiftKey===true,ctrl:e.ctrlKey===true,alt:e.altKey===true,meta:e.metaKey===true,ms:ms(),prevented:e.defaultPrevented===true};state.keys.push(row);queueMicrotask(()=>row.prevented=e.defaultPrevented===true);};
const custom=()=>{if(state.events.length<16)state.events.push({tip:'nexusbro-tasks',ms:ms(),...shell()});};
const input=e=>{if(state.shell_input.length>=32)return;const t=e.target instanceof Element?e.target:null;state.shell_input.push({type:e.type,trusted:e.isTrusted===true,ms:ms(),target:t?.closest('input[aria-label="Адрес страницы"]')?'address':t?.closest('.pole')?'content':t?.closest('.window-controls,.window-drag-space')?'chrome':'other'});};
const inputTypes=['pointerdown','mousedown','mouseup','click','focusin','focusout'];for(const type of inputTypes)window.addEventListener(type,input,{capture:true,passive:true});
window.addEventListener('keydown',key,{capture:true,passive:true});window.addEventListener('keyup',key,{capture:true,passive:true});window.addEventListener('nexusbro-tasks',custom);
const callback=internal.transformCallback(e=>{const p=e?.payload;if(p?.data?.tip==='browser-tasks'&&state.events.length<16)state.events.push({tip:'browser-tasks',super_matches:p.super_id==='essentials-main',tab_matches:p.data.id===expected,ms:ms(),...shell()});
if(p?.data?.tip==='cef-focus-trace'&&state.cef_focus.length<128&&['system','navigation','unknown_source','got','take_forward','take_reverse'].includes(p.data.stage)&&['none','browser_window','browser_descendant','browser_parent','parent_descendant','other','unknown','unsupported'].includes(p.data.role))state.cef_focus.push({stage:p.data.stage,role:p.data.role,super_matches:p.super_id==='essentials-main',tab_matches:p.data.id===expected,dom_tab_matches:document.querySelector('.obychnaya[aria-selected=true]')?.dataset.id===String(p.data.id),ms:ms()});});
let listener=null;
internal.invoke('plugin:event|listen',{event:'stranica-ui',target:{kind:'AnyLabel',label:'main'},handler:callback}).then(id=>{listener=id;state.listener_ready=true;}).catch(()=>{state.listener_failed=true;});
state.before=shell();state.snapshot=()=>({keys:state.keys,events:state.events,cef_focus:state.cef_focus,cef_focus_source_limit:128,cef_focus_source_exhaustion_unknown:true,shell_input:state.shell_input,listener_ready:state.listener_ready,listener_failed:state.listener_failed,before:state.before,after:shell()});
state.stop=()=>{for(const type of inputTypes)window.removeEventListener(type,input,true);window.removeEventListener('keydown',key,true);window.removeEventListener('keyup',key,true);window.removeEventListener('nexusbro-tasks',custom);if(listener!==null)void internal.invoke('plugin:event|unlisten',{event:'stranica-ui',eventId:listener}).catch(()=>{});internal.unregisterCallback(callback);return state.snapshot();};return true;
})()'''


def main_rows(client):
    return call(client,'obychnye_spisok',id='essentials-main')


def loaded(client, address, timeout=35):
    def ready():
        current=main_rows(client)
        row=next((row for row in current['vkladki'] if row['id']==current['aktivnaya']),None)
        return row if row and row.get('adres')==address and row.get('zagolovok')=='EssentialsNativeFixture' and not row.get('zagruzka') else None
    return wait_for(ready,'Actual CEF fixture did not load at the selected ordinary row',timeout)


def connect_window(device,label):
    """One retained inspector connection per native shell route.

    WebKit disconnects an existing inspector when another attaches to the same
    route. Never probe a route already owned by this fixture's main/extra client.
    """
    clients=getattr(device,'essentials_clients',None)
    if clients is None:
        clients={};device.essentials_clients=clients;device.essentials_routes=set()
    if sys.platform!='win32' and label not in clients:
        detach_shell_observers(device)
        clients=device.essentials_clients
    if label in clients:
        require(device.app.poll() is None,'Native application exited before inspector lookup')
        require(clients[label].js('window.__TAURI_INTERNALS__?.metadata?.currentWindow?.label')==label,
                'Retained inspector no longer belongs to its recorded native window')
        return clients[label]
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if sys.platform!='win32':
        with opener.open(f'http://127.0.0.1:{device.inspector}',timeout=3) as response:
            import re
            routes=re.findall(r'/socket/\d+/\d+/WebPage',response.read().decode())
        endpoints=[f'ws://127.0.0.1:{device.inspector}'+route for route in routes]
    else:
        with opener.open(f'http://127.0.0.1:{device.inspector}/json/list',timeout=3) as response:
            pages=json.load(response)
        endpoints=[page['webSocketDebuggerUrl'] for page in pages
                   if page.get('type')=='page' and page.get('webSocketDebuggerUrl')]
    for endpoint_url in endpoints:
        if endpoint_url in device.essentials_routes:
            continue
        endpoint=urllib.parse.urlsplit(endpoint_url)
        require(endpoint.scheme=='ws' and endpoint.hostname in ('127.0.0.1','localhost')
                and endpoint.port==device.inspector and not endpoint.username and not endpoint.password,
                'Inspector target escaped the owned loopback endpoint')
        transport=socket.create_connection(('127.0.0.1',device.inspector),timeout=3)
        candidate=WindowsClient.__new__(WindowsClient) if sys.platform=='win32' else Client.__new__(Client)
        candidate.seq=0;candidate.display=getattr(device,'display',None)
        try:
            candidate.ws=websocket.create_connection(endpoint_url,socket=transport,
                timeout=5,suppress_origin=True,http_proxy_host=None,http_no_proxy=['127.0.0.1','localhost'])
            if sys.platform!='win32':
                candidate.target='page-7';candidate.ws.settimeout(.3)
                try:
                    event=json.loads(candidate.ws.recv())
                    if event.get('method')=='Target.targetCreated':
                        candidate.target=event['params']['targetInfo']['targetId']
                except websocket.WebSocketTimeoutException:
                    pass
                candidate.ws.settimeout(5)
            actual=candidate.js('window.__TAURI_INTERNALS__?.metadata?.currentWindow?.label')
            if not isinstance(actual,str) or not actual:
                candidate.close();continue
            require(actual not in clients,'One shell label advertised multiple inspector routes')
            if sys.platform!='win32' and actual!=label:
                candidate.close();continue
            candidate.essentials_endpoint=endpoint_url
            clients[actual]=candidate;device.essentials_routes.add(endpoint_url)
            if actual==label:
                return candidate
        except (OSError,RuntimeError,websocket.WebSocketException):
            if getattr(candidate,'ws',None): candidate.close()
            else: transport.close()
    return None


def detach_shell_observers(device):
    """Transfer the one WebKit inspector lease before attaching an owned popup."""
    if sys.platform=='win32':return
    for observer in list(getattr(device,'essentials_clients',{}).values()):
        observer.close()
    device.essentials_clients={};device.essentials_routes=set();device.client=None


def native_header(client):
    label=client.js('window.__TAURI_INTERNALS__.metadata.currentWindow.label')
    decorated=call(client,'plugin:window|is_decorated',label=label)
    require(decorated is False,'Restored native decorations brought back a separate system title bar')
    fact=client.js('(()=>{const row=document.querySelector(".polosa"),controls=document.querySelector(".window-controls");if(!row||!controls)return null;const r=row.getBoundingClientRect();return {top:r.top,height:r.height,buttons:[...controls.querySelectorAll("button")].map(e=>{const b=e.getBoundingClientRect();return {name:e.getAttribute("aria-label"),visible:b.width>10&&b.height>10&&b.right<=innerWidth+1&&b.top>=0}})}})()')
    require(fact and abs(fact['top'])<=1 and 28<=fact['height']<=60,
            'Ordinary tab row is not at the native client top edge')
    require(len(fact['buttons'])==3 and all(row['visible'] for row in fact['buttons']),
            'Three custom native window controls are not visible')
    require({row['name'] for row in fact['buttons']}=={'Свернуть окно','Развернуть или восстановить окно','Закрыть окно'},
            'Custom native window controls do not expose their real actions')
    fact['native_decorated']=decorated
    return fact


def search_page_pixel(client,device):
    label=client.js('window.__TAURI_INTERNALS__.metadata.currentWindow.label')
    origin=call(client,'plugin:window|inner_position',label=label)
    point=client.js('(()=>{const r=document.querySelector(".pole").getBoundingClientRect();return {left:r.left,top:r.top,right:r.right,bottom:r.bottom,k:devicePixelRatio||1}})()')
    from PIL import ImageGrab
    width,height=ImageGrab.grab(**({'xdisplay':device.display} if sys.platform!='win32' else {})).size
    # A real drag may leave part of the window outside the runner's display.
    # Sample the actual visible page, never an off-screen image coordinate.
    monitor=call(client,'plugin:window|current_monitor',label=label)
    area=monitor.get('workArea') if isinstance(monitor,dict) else None
    require(isinstance(area,dict) and 'position' in area and 'size' in area,
            'Native monitor work area is unavailable for the page raster witness')
    right=min(width,area['position']['x']+area['size']['width'])
    bottom=min(height,area['position']['y']+area['size']['height'])
    k=point['k']
    x=min(round(origin['x']+(point['right']-16)*k),right-16)
    y=min(round(origin['y']+(point['bottom']-16)*k),bottom-16)
    local_x=(x-origin['x'])/k;local_y=(y-origin['y'])/k
    require(0<=x<width and 0<=y<height and point['left']+8<local_x<point['right']-8 and
            max(600,point['top']+8)<local_y<point['bottom']-8,
            'Native search fixture has no visible uncovered page raster sample')
    return (x,y)


# Read-only observation of the ACTUAL document events and chrome IPC. Never
# dispatch events, prevent input, call chrome actions, or replace IPC results.
HEADER_INPUT_OBSERVER=r'''(()=>{
const internal=window.__TAURI_INTERNALS__;if(typeof internal?.invoke!=="function")return false;
const previous=window.__nativeHeaderInputObserver;if(previous?.stop)previous.stop();
const original=internal.invoke,started=performance.now(),events=[],ipc=[];
const types=['mousedown','mouseup','click','dblclick'];
const commands=new Set(['plugin:window|minimize','plugin:window|maximize','plugin:window|unmaximize','plugin:window|toggle_maximize','plugin:window|internal_toggle_maximize','plugin:window|close','plugin:window|start_dragging','plugin:window|start_resize_dragging']);
let live=true;
const attribute=value=>value===null||value===''||value==='true'||value==='false'?value:'other';
const region=document.querySelector('.window-drag-space');
const regionFact={drag_region_present:!!region?.hasAttribute('data-tauri-drag-region'),drag_region_value:attribute(region?.getAttribute('data-tauri-drag-region')??null)};
const ms=()=>Math.min(60000,Math.max(0,Math.round(performance.now()-started)));
const action=(command,phase)=>{if(live&&ipc.length<64)ipc.push({command,phase,ms:ms()});};
function wrapped(command){
 if(commands.has(command))action(command,'request');
 const result=Reflect.apply(original,this,arguments);
 if(commands.has(command))try{result?.then(()=>action(command,'resolved'),()=>action(command,'rejected'));}catch{}
 return result;
}
const capture=event=>{
 if(!live||events.length>=64)return;
 const target=event.target instanceof Element?event.target:null;
 const target_class=target?.classList.contains('window-drag-space')?'window-drag-space':target?.closest('.window-controls button')?'window-control-button':target?.closest('.window-controls')?'window-controls':target?.closest('.window-resize-edges')?'window-resize-edges':'other';
 const row={type:event.type,trusted:event.isTrusted===true,detail:Math.max(0,Math.min(8,Math.floor(event.detail||0))),ms:ms(),target_class,drag_region:!!target?.hasAttribute('data-tauri-drag-region'),drag_region_value:attribute(target?.getAttribute('data-tauri-drag-region')??null),default_prevented:event.defaultPrevented===true};
 events.push(row);queueMicrotask(()=>{row.default_prevented=event.defaultPrevented===true;});
};
internal.invoke=wrapped;
const ipc_observation_available=internal.invoke===wrapped;
for(const type of types)window.addEventListener(type,capture,{capture:true,passive:true});
window.__nativeHeaderInputObserver={stop:()=>{
 live=false;for(const type of types)window.removeEventListener(type,capture,true);
 const restored=internal.invoke===wrapped;if(restored)internal.invoke=original;
 return {available:true,ipc_observation_available,wrapper_restored:restored,...regionFact,events,ipc};
}};
return true;
})()'''


def safe_header_input_observation(value):
    """Fixed enums/booleans/relative time only; discard arguments/text/positions."""
    if not isinstance(value,dict):return {'available':False}
    result={'available':value.get('available') is True,'wrapper_restored':value.get('wrapper_restored') is True,
            'ipc_observation_available':value.get('ipc_observation_available') is True,
            'events':[],'ipc':[],'drag_region_present':value.get('drag_region_present') is True,
            'drag_region_value':value.get('drag_region_value') if value.get('drag_region_value') in (None,'','true','false') else 'other'}
    types={'mousedown','mouseup','click','dblclick'}
    classes={'window-drag-space','window-control-button','window-controls','window-resize-edges','other'}
    commands={'plugin:window|'+name for name in ('minimize','maximize','unmaximize','toggle_maximize',
        'internal_toggle_maximize','close','start_dragging','start_resize_dragging')}
    for row in value.get('events',[])[:64]:
        if not isinstance(row,dict) or row.get('type') not in types or row.get('target_class') not in classes:continue
        if type(row.get('detail')) is not int or not 0<=row['detail']<=8:continue
        if type(row.get('ms')) is not int or not 0<=row['ms']<=60000:continue
        result['events'].append({key:row[key] for key in ('type','detail','ms','target_class')})
        result['events'][-1].update({key:row.get(key) is True for key in ('trusted','drag_region','default_prevented')})
        result['events'][-1]['drag_region_value']=row.get('drag_region_value') if row.get('drag_region_value') in (None,'','true','false') else 'other'
    for row in value.get('ipc',[])[:64]:
        if not isinstance(row,dict) or row.get('command') not in commands or row.get('phase') not in {'request','resolved','rejected'}:continue
        if type(row.get('ms')) is not int or not 0<=row['ms']<=60000:continue
        result['ipc'].append({key:row[key] for key in ('command','phase','ms')})
    return result


def native_window_controls(client,device,report=None):
    """One actual maximize/restore button pair and two real header double-clicks."""
    label=client.js('window.__TAURI_INTERNALS__.metadata.currentWindow.label')
    require(label=='main','Window-control fixture must target its actual main shell')
    require(call(client,'plugin:window|is_maximized',label=label) is False,
            'Window-control fixture did not start restored')
    control='.window-controls button[aria-label="Развернуть или восстановить окно"]'
    click_control(client,control,10)
    wait_for(lambda:call(client,'plugin:window|is_maximized',label=label) is True,
             'Physical maximize button did not maximize the actual window',10)
    click_control(client,control,10)
    wait_for(lambda:call(client,'plugin:window|is_maximized',label=label) is False,
             'Physical restore button did not restore the actual window',10)
    def double_click_drag():
        painted(client)
        point=client.js('(()=>{const e=document.querySelector(".window-drag-space");if(!e)return null;const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;return r.width>=16&&r.height>=16&&document.elementFromPoint(x,y)===e?{x,y,k:devicePixelRatio||1}:null})()')
        require(point,'Native header drag area is not physically reachable')
        origin=call(client,'plugin:window|inner_position',label=label)
        x=round(origin['x']+point['x']*point['k']);y=round(origin['y']+point['y']*point['k'])
        if sys.platform=='win32':
            import pyautogui
            pyautogui.doubleClick(x,y,interval=.12,button='left')
        else:
            subprocess.run(['xdotool','mousemove',str(x),str(y),'click','--clearmodifiers','--repeat','2','--delay','120','1'],
                           env={**os.environ,'DISPLAY':device.display},check=True,timeout=5)
    observation={'available':False,'installation_observed':False}
    try:
        observation['installation_observed']=client.js(HEADER_INPUT_OBSERVER) is True
    except Exception as error:
        observation['install_error_type']=type(error).__name__
    try:
        double_click_drag()
        wait_for(lambda:call(client,'plugin:window|is_maximized',label=label) is True,
                 'Physical header double-click did not maximize the actual window',10)
        double_click_drag()
        wait_for(lambda:call(client,'plugin:window|is_maximized',label=label) is False,
                 'Physical header double-click did not restore the actual window',10)
    finally:
        try:
            captured=safe_header_input_observation(client.js('window.__nativeHeaderInputObserver?.stop()'))
            captured['installation_observed']=observation['installation_observed']
            observation=captured
        except Exception as error:
            observation['capture_error_type']=type(error).__name__
        if report is not None:report['native_header_input_observation']=observation
        # A failed observation never replaces the actual maximize assertion.
        try:print('NEXUSBRO_HEADER_INPUT_OBSERVATION '+json.dumps(observation),flush=True)
        except OSError:pass
    # Verify a real drag as well: preserving double-click must not disable moving.
    painted(client)
    point=client.js('(()=>{const e=document.querySelector(".window-drag-space"),r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2,k:devicePixelRatio||1}})()')
    origin=call(client,'plugin:window|inner_position',label=label)
    before=call(client,'plugin:window|outer_position',label=label)
    x=round(origin['x']+point['x']*point['k']);y=round(origin['y']+point['y']*point['k'])
    if sys.platform=='win32':
        import pyautogui
        pyautogui.moveTo(x,y);pyautogui.mouseDown(button='left')
        try:
            pyautogui.moveRel(8,8,duration=.1);time.sleep(.2)
            pyautogui.moveRel(24,16,duration=.2)
        finally:pyautogui.mouseUp(button='left')
    else:
        subprocess.run(['xdotool','mousemove',str(x),str(y),'mousedown','1',
                        'mousemove_relative','--','8','8','sleep','0.2',
                        'mousemove_relative','--','24','16','mouseup','1'],
                       env={**os.environ,'DISPLAY':device.display},check=True,timeout=5)
    def moved():
        after=call(client,'plugin:window|outer_position',label=label)
        return abs(after['x']-before['x'])>=8 or abs(after['y']-before['y'])>=8
    wait_for(moved,'Physical header drag did not move the actual window',10)
    return {'physical_maximize_button':True,'physical_restore_button':True,
            'physical_header_double_click_maximize':True,'physical_header_double_click_restore':True,
            'physical_header_drag_moves_window':True}


def seed_legacy_window_state(device,report):
    if sys.platform!='linux':
        # WindowsDevice does not isolate KnownFolder RoamingAppData. Never
        # infer that OS path or write outside this fixture's owned directory.
        report['legacy_window_state']={'seeded':False,'reason':'config_directory_not_isolated_on_this_platform'}
        return
    # Device.start sets XDG_CONFIG_HOME=<owned root>/config. The pinned Tauri
    # PathResolver app_config_dir is config_dir()/bundle_identifier; this app
    # defines no appDirectoriesOverride. Window-state's installed WindowState
    # uses this exact map and defaults filename to .window-state.json.
    config=json.loads((pathlib.Path(__file__).resolve().parents[2]/'desktop/src-tauri/tauri.conf.json').read_text())
    require(config['identifier']=='org.hipogas.nexusbro' and not config['app'].get('appDirectoriesOverride'),
            'Legacy migration fixture config-directory contract changed')
    target=device.root/'config'/config['identifier']/'.window-state.json'
    require(target.resolve().is_relative_to(device.root.resolve()) and not target.exists(),
            'Legacy window-state fixture escaped its fresh owned directory')
    state={'main':{'width':1100,'height':760,'x':20,'y':20,'prev_x':20,'prev_y':20,
                   'maximized':False,'visible':True,'decorated':True,'fullscreen':False}}
    write_json(target,state)
    require(json.loads(target.read_text())==state,'Legacy window state was not seeded exactly')
    report['legacy_window_state']={'seeded':True,'decorated_before_upgrade':True,
        'expected_restored_size':{'width':1100,'height':760},'scope':'owned_Device_XDG_CONFIG_HOME_only'}


def popup_native_rect(device):
    """OS client coordinates of the unique visible menu in the launched tree.

    menu-* deliberately has no window geometry IPC permissions. Bind native
    windows to the real app executable/PID birth, never widen those permissions
    merely to let the test send a physical click to the popup input.
    """
    require(device.app is not None and device.app.poll() is None,'Popup owner is not alive')
    wrapper=psutil.Process(device.app.pid)
    family=[wrapper,*wrapper.children(recursive=True)]
    require(len(family)<=128,'Owned popup process family exceeded fixture bound')
    owners={}
    for process in family:
        try:
            if pathlib.Path(process.exe()).resolve()!=device.exe.resolve():continue
            args=process.cmdline()
            if '--nb-dvizhok' in args or any(arg.startswith('--type=') for arg in args):continue
            owners[process.pid]=process.create_time()
        except (psutil.NoSuchProcess,psutil.AccessDenied):continue
    require(owners,'Actual application executable missing from owned popup family')
    matches=[]
    if sys.platform=='win32':
        import ctypes
        from ctypes import wintypes
        user=ctypes.WinDLL('user32',use_last_error=True)
        user.IsWindowVisible.argtypes=[wintypes.HWND]
        user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
        user.GetWindowTextW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
        callback=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
        def collect(hwnd,_parameter):
            pid=wintypes.DWORD();user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
            if pid.value in owners and user.IsWindowVisible(hwnd):
                title=ctypes.create_unicode_buffer(128);user.GetWindowTextW(hwnd,title,len(title))
                if title.value=='NexusBro — меню':matches.append((hwnd,pid.value))
            return True
        user.EnumWindows.argtypes=[callback,wintypes.LPARAM]
        user.EnumWindows(callback(collect),0)
        require(len(matches)==1,'Visible owned native search popup is not unique')
        hwnd,pid=matches[0]
        user.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        user.ClientToScreen.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.POINT)]
        box=wintypes.RECT();origin=wintypes.POINT(0,0)
        require(user.GetClientRect(hwnd,ctypes.byref(box)) and user.ClientToScreen(hwnd,ctypes.byref(origin)),
                'Owned popup client geometry was unavailable')
        rect=(origin.x,origin.y,box.right-box.left,box.bottom-box.top)
    else:
        env={**os.environ,'DISPLAY':device.display}
        for pid in owners:
            found=subprocess.run(['xdotool','search','--all','--onlyvisible','--pid',str(pid),'--name','^NexusBro — меню$'],
                                 env=env,capture_output=True,text=True,timeout=5)
            if found.returncode==0:matches.extend((xid,pid) for xid in found.stdout.split() if xid.isdecimal())
        require(len(matches)==1,'Visible owned native search popup is not unique')
        xid,pid=matches[0]
        geometry=subprocess.run(['xdotool','getwindowgeometry','--shell',xid],env=env,capture_output=True,text=True,check=True,timeout=5)
        values=dict(line.split('=',1) for line in geometry.stdout.split() if '=' in line)
        rect=tuple(int(values[k]) for k in ('X','Y','WIDTH','HEIGHT'))
    require(psutil.Process(pid).create_time()==owners[pid] and device.app.poll() is None,
            'Native popup PID identity changed during geometry lookup')
    require(rect[2]>200 and rect[3]>100,'Owned popup geometry is invalid')
    return rect


def bind_popup_physical_input(popup,device):
    # Client.fill/click call self.mouse; replace only that geometry transport.
    # DOM bounding boxes remain observations, and input is still OS mouse/keys.
    def mouse(x,y,button=1):
        require(popup.js('window.__TAURI_INTERNALS__.metadata.currentWindow.label')==popup.essentials_label,
                'Popup inspector route changed before physical input')
        left,top,width,height=popup_native_rect(device)
        scale=popup.js('devicePixelRatio||1')
        require(isinstance(scale,(int,float)) and .5<=scale<=4,'Popup scale is invalid')
        px,py=round(x*scale),round(y*scale)
        require(0<=px<width and 0<=py<height,'Physical input escaped owned popup client')
        if sys.platform=='win32':
            import pyautogui
            pyautogui.click(left+px,top+py,button={1:'left',2:'middle',3:'right'}[button])
        else:
            subprocess.run(['xdotool','mousemove',str(left+px),str(top+py),'click',str(button)],
                           env={**os.environ,'DISPLAY':device.display},check=True,timeout=5)
    popup.mouse=mouse


def attach_search_popup(client,device,pixel):
    def popup_labels():
        labels=call(client,'plugin:window|get_all_windows')
        menus=[label for label in labels if label.startswith('menu-')]
        return (labels,menus) if menus else None
    labels,menus=wait_for(popup_labels,'Physical command did not create an owned popup window',10)
    require(len(menus)==1,'Expected one native search popup, found ambiguous menu ownership')
    detach_shell_observers(device)
    # The shared downloads helper covers its main+popup topology (indices0/1).
    # This fixture also has a recovered secondary window; do not silently miss
    # the third actual WebKit page. Its exact native label was read above.
    if sys.platform!='win32' and len(labels)>2:
        popup=wait_for(lambda:connect_window(device,menus[0]),'Exact owned search inspector unavailable',10)
    else:
        popup=connect_popup(device,10)
    require(call(popup,'popup_menu_data')['view']=='tabs','Owned popup is not the native tab-search view')
    selector='.tab-search-popup input[aria-label="Найти вкладку или супервкладку"]'
    js_wait(popup,'!!document.querySelector('+json.dumps(selector)+')',
            'Physical search command did not open the actual popup input')
    popup.essentials_label=popup.js('window.__TAURI_INTERNALS__.metadata.currentWindow.label')
    bind_popup_physical_input(popup,device)
    painted(popup)
    from PIL import ImageGrab
    def raster_ready():
        left,top,width,height=popup_native_rect(device)
        require(not(left<=pixel[0]<left+width and top<=pixel[1]<top+height),
                'Native page raster witness is covered by the search popup')
        rgb=ImageGrab.grab(**({'xdisplay':device.display} if sys.platform!='win32' else {})).convert('RGB').getpixel(pixel)
        return list(rgb) if max(abs(a-b) for a,b in zip(rgb,(24,85,65)))<=3 else None
    wait_for(raster_ready,'Native CEF page was hidden or blank beneath tab-search popup',5)
    return popup


def release_search_popup(popup,device):
    label=popup.essentials_label
    popup.close()
    client=wait_for(lambda:connect_window(device,'main'),'Main inspector did not reconnect after popup input',15)
    device.client=client
    wait_for(lambda:label not in call(client,'plugin:window|get_all_windows'),
             'Native search popup did not close after physical input',40)
    return client


def image(device,path):
    from PIL import ImageGrab
    painted(device.client)
    ImageGrab.grab(**({'xdisplay':device.display} if sys.platform!='win32' else {})).save(path)


def run(args):
    out=pathlib.Path(args.out).resolve()
    out.mkdir(parents=True,exist_ok=False)
    report={'schema':1,'completed':False,'platform':sys.platform,'checks':[],
            'scope':'one native app; real CEF/IPC, OS metrics and physical input',
            'coverage':{'search':'not_executed','tasks':'not_executed','network_error':'not_executed'}}
    device=server=recovered_server=unrelated=extra_client=blocked=wm=None
    counts=collections.Counter()
    count_lock=threading.Lock()
    try:
        require(os.environ.get('GITHUB_ACTIONS')=='true','Only disposable GitHub desktop runners may run native acceptance')
        exe,cef=pathlib.Path(args.exe).resolve(),pathlib.Path(args.cef).resolve()
        require(exe.is_file() and cef.is_dir(),'Built app and CEF are required')

        class Page(http.server.BaseHTTPRequestHandler):
            def log_message(self,*_): pass
            def do_GET(self):
                path=urllib.parse.urlsplit(self.path).path
                with count_lock: counts[path]+=1
                body=b'<!doctype html><meta charset="utf-8"><title>EssentialsNativeFixture</title><style>html,body{margin:0;background:#185541;color:white;min-height:100vh}</style><main>Real native essentials fixture</main><script>addEventListener("pointerdown",e=>{if(e.isTrusted)fetch("/physical-pointer"+location.pathname)});addEventListener("keydown",e=>{if(e.isTrusted&&e.key==="Escape"&&e.shiftKey&&!e.ctrlKey&&!e.altKey&&!e.metaKey)fetch("/physical-shift-escape"+location.pathname)},{passive:true})</script>'
                self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)

        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Page)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        base=f'http://127.0.0.1:{server.server_port}'
        device=WindowsDevice(out/'device',exe,cef) if sys.platform=='win32' else Device('essentials',out/'device',exe,cef)
        config=settings('grafit','unused');config['vyhody']=[]
        write_json(device.data/'nastrojki.json',config)
        definitions=[super_record('essentials-main','Основная проверка',base+'/loaded'),
                     super_record('essentials-sleeping','Спящая проверка',base+'/sleeping-super'),
                     super_record('pvt-essentials','Приватная проверка',base+'/private-super',private=True)]
        for index,definition in enumerate(definitions): definition['poryadok']=index
        write_json(device.data/'vkladki.json',definitions)
        write_json(device.data/'sohranennye.json',[super_record('essentials-saved','Сохранённая проверка','about:blank')])
        def tab(identifier,path,title,route,private=False):
            return {'id':identifier,'adres':base+path,'zagolovok':title,'route':route,'privatnaya':private,'otlozhena':True}
        write_json(device.data/'profili/essentials-main/obychnye.json',{
            'vkladki':[tab(1,'/loaded','Главная проверка',{'kind':'inherit'}),
                       tab(2,'/lazy-target','Ленивая цель',{'kind':'direct'})],
            'aktivnaya':1,'sleduyushchaya':3,'zakrytye':[]})
        write_json(device.data/'profili/essentials-sleeping/obychnye.json',{
            'vkladki':[tab(1,'/sleeping-super','Спящий движок',{'kind':'inherit'})],
            'aktivnaya':1,'sleduyushchaya':2,'zakrytye':[]})
        write_json(device.data/'windows-recovery.json',{'schema':1,'windows':[{
            'key':'essentials-cold-window','active_super':'essentials-main','views':[{
                'super_id':'essentials-main','session':{
                    'vkladki':[tab(901,'/cold-secondary-old','Старую активную не загружать',{'kind':'inherit'}),
                               tab(902,'/cold-secondary-target','Холодная цель окна',{'kind':'direct'})],
                    'aktivnaya':901,'sleduyushchaya':903,'zakrytye':[]}}]}]})
        unrelated=subprocess.Popen([sys.executable,'-c','import time; time.sleep(180)'],
                                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        seed_legacy_window_state(device,report)
        initial_client=device.start()
        if sys.platform=='linux':
            wm=OwnedWindowManager(device,out/'wm');device.player_wm=wm
        # Device's bootstrap connection has no recorded endpoint. Close it
        # explicitly before creating the fixture-owned, route-cached observers.
        initial_client.close();device.client=None
        client=wait_for(lambda:connect_window(device,'main'),'Main native inspector unavailable',30)
        device.client=client
        client.js(CEF_FOCUS_HISTORY)
        js_wait(client,'window.__cefFocusHistory.ready||window.__cefFocusHistory.failed','Initial CEF focus observer did not settle',5)
        require(client.js('window.__cefFocusHistory.ready') is True,'Initial CEF focus observer registration failed')
        initial_rows=main_rows(client)['vkladki']
        require(initial_rows and all(row.get('browser_id',0)==0 and row.get('otlozhena') for row in initial_rows),
                'CEF focus history must begin before the first actual browser activation')
        report['cef_focus_history_armed_while_all_main_rows_cold']=True
        focus_initial_shell(client)
        activate_saved(client,'essentials-main')
        loaded(client,base+'/loaded')
        history_engine_pid=next(engine['pid'] for engine in call(client,'super_lifecycle_snapshot')['engines'] if engine['id']=='essentials-main')
        history_engine_birth=psutil.Process(history_engine_pid).create_time()
        with count_lock:
            require(counts['/lazy-target']==0 and counts['/sleeping-super']==0,'Cold startup eagerly visited inactive tabs')
        report['native_header']=native_header(client)
        if report['legacy_window_state']['seeded']:
            actual_size=call(client,'plugin:window|inner_size',label='main')
            require(actual_size==report['legacy_window_state']['expected_restored_size'],
                    'Window-state migration did not consume the real legacy geometry')
            report['legacy_window_state']['actual_restored_size']=actual_size
            report['checks'].append('legacy_decorated_true_restores_geometry_without_system_title_bar')
        report['native_window_controls']=native_window_controls(client,device,report)
        report['checks'].append('physical_native_window_buttons_and_header_double_click_maximize_restore')
        pixel=search_page_pixel(client,device)
        snapshot=call(client,'tab_search_snapshot')
        require(any(r['address']==base+'/lazy-target' and r['sleeping'] for r in snapshot),'Lazy tab absent from search')
        require(any(r['super_id']=='essentials-saved' and r['tab_id'] is None for r in snapshot),'Saved Super absent from search')
        require(all(not r['super_id'].startswith('pvt-') and '/private' not in r['address'] for r in snapshot),'Private Super leaked into global search')
        foreground(client);keys(device,'ctrl','shift','a')
        popup=attach_search_popup(client,device,pixel)
        popup_snapshot=call(popup,'popup_tab_search_snapshot')
        require(any(r['address']==base+'/lazy-target' for r in popup_snapshot),'Actual popup IPC omitted the lazy target')
        require(all(not r['super_id'].startswith('pvt-') and '/private' not in r['address'] for r in popup_snapshot),'Private Super leaked into actual popup snapshot')
        with count_lock:
            require(counts['/lazy-target']==0 and counts['/sleeping-super']==0,'Search snapshot launched a lazy tab or engine')
        fill_search(popup,'lazy-target')
        js_wait(popup,'document.querySelectorAll("#tab-search-results [role=option]").length===1','Search did not filter exact lazy target')
        keys(device,'enter');client=release_search_popup(popup,device)
        lazy=loaded(client,base+'/lazy-target')
        require(lazy['route']=={'kind':'direct'},'Search changed the lazy target route')
        require(not next(r for r in call(client,'spisok') if r['id']=='essentials-sleeping')['zapushchena'],'Search launched an unrelated sleeping Super engine')
        report['checks'].append('physical_shell_owned_popup_search_lazy_exact_row_route_no_background_engine_start')
        # Two actual native closes prove that a chosen older closed result is
        # restored, rather than blindly popping the newest closed row.
        click_control(client,'.obychnaya[data-id="'+str(lazy['id'])+'"] .zakryt-obychnuyu',10)
        wait_for(lambda:all(t['id']!=lazy['id'] for t in main_rows(client)['vkladki']),'Native target close did not complete',15)
        call(client,'obychnaya_komanda',id='essentials-main',komanda={'deystvie':'novaya','adres':base+'/closed-other'})
        other=loaded(client,base+'/closed-other')
        click_control(client,'.obychnaya[data-id="'+str(other['id'])+'"] .zakryt-obychnuyu',10)
        wait_for(lambda:all(t['id']!=other['id'] for t in main_rows(client)['vkladki']),'Native newer close did not complete',15)
        loaded(client,base+'/loaded')
        closed=call(client,'tab_search_snapshot')
        require(any(r.get('closed') and r['address']==base+'/lazy-target' for r in closed),'Actual closed target absent from search')
        require(any(r.get('closed') and r['address']==base+'/closed-other' for r in closed),'Newer closed fixture absent from search')
        # Open through the actual top-left button as well as the shortcut.
        click_control(client,'button[aria-label="Поиск по вкладкам"]',10)
        popup=attach_search_popup(client,device,pixel)
        fill_search(popup,'lazy-target')
        closed_group='[role=group][aria-label="Недавно закрытые"]'
        js_wait(popup,'document.querySelectorAll("#tab-search-results [role=option]").length===1&&!!document.querySelector('+json.dumps(closed_group)+')',
                'Closed search did not expose the exact older closed row')
        keys(device,'enter');client=release_search_popup(popup,device)
        previous_lazy=lazy;lazy=loaded(client,base+'/lazy-target')
        require(lazy['id']!=previous_lazy['id'] and lazy['route']=={'kind':'direct'},'Closed result did not get a fresh ID with its exact route')
        require(any(r.get('closed') and r['address']==base+'/closed-other' for r in call(client,'tab_search_snapshot')),
                'Restoring the older chosen row consumed the newest unrelated closed row')
        report['checks'].append('physical_top_left_dropdown_restores_exact_older_closed_row_with_original_route')
        # An explicit cross-Super choice must load only that selected Super.
        foreground(client);keys(device,'ctrl','shift','a')
        popup=attach_search_popup(client,device,pixel);fill_search(popup,'sleeping-super')
        js_wait(popup,'document.querySelectorAll("#tab-search-results [role=option]").length===1','Cross-Super search target was not unique')
        keys(device,'enter');client=release_search_popup(popup,device)
        wait_for(lambda:counts['/sleeping-super']>0,'Explicit search did not activate the selected Super',35)
        chosen=call(client,'obychnye_spisok',id='essentials-sleeping')
        require(next(t for t in chosen['vkladki'] if t['id']==chosen['aktivnaya'])['adres']==base+'/sleeping-super','Search selected the wrong Super page')
        activate_saved(client,'essentials-main');loaded(client,base+'/lazy-target')
        report['checks'].append('owned_dropdown_activates_selected_super_and_preserves_previous_super_tab')
        # A private ordinary tab is visible in its native view, never in global search.
        call(client,'obychnaya_komanda',id='essentials-main',komanda={'deystvie':'novaya_privatnaya','adres':base+'/private-ordinary'})
        wait_for(lambda:any(t.get('privatnaya') and t['adres']==base+'/private-ordinary' and not t['zagruzka'] for t in main_rows(client)['vkladki']),
                 'Actual private ordinary fixture did not load')
        require(all('/private' not in r['address'] for r in call(client,'tab_search_snapshot')),'Private ordinary page leaked into search')
        private_row=next(t for t in main_rows(client)['vkladki'] if t.get('privatnaya') and t['adres']==base+'/private-ordinary')
        click_control(client,'.obychnaya[data-id="'+str(private_row['id'])+'"] .zakryt-obychnuyu',10)
        wait_for(lambda:all(t['id']!=private_row['id'] for t in main_rows(client)['vkladki']),'Private native close did not complete',15)
        require(all('/private' not in r['address'] for r in call(client,'tab_search_snapshot')),'Closed private page leaked into recently closed search')
        call(client,'obychnaya_komanda',id='essentials-main',komanda={'deystvie':'vybrat','id':lazy['id']})
        loaded(client,base+'/lazy-target')
        # Keyboard event starts in CEF, not a shell input.
        call(client,'pokazat_dvizhki',vidno=True)
        point=js_wait(client,'(()=>{const e=document.querySelector(".pole");if(!e)return null;const r=e.getBoundingClientRect();return r.width>300&&r.height>200?[r.x+200,r.y+150]:null})()',
                      'Native CEF area unavailable')
        client.mouse(*point);keys(device,'ctrl','shift','a')
        popup=attach_search_popup(client,device,pixel)
        require(all('/private' not in row['address'] for row in call(popup,'popup_tab_search_snapshot')),'Private open/closed page leaked through actual popup IPC')
        click_control(popup,'input[aria-label="Найти вкладку или супервкладку"]',10)
        js_wait(popup,'document.hasFocus()','Actual search popup did not own keyboard focus before Escape',5)
        keys(device,'esc');client=release_search_popup(popup,device)
        report['checks'].append('physical_cef_owned_popup_shortcut_escape_and_open_closed_private_exclusion')
        # Select the SECOND row of a cold recovered window via real search.
        # The first row was active on disk and must never make a request.
        def cold_entry():
            return next((r for r in call(client,'tab_search_snapshot')
                         if r['window']!='main' and r['address']==base+'/cold-secondary-target'),None)
        entry=wait_for(cold_entry,'Cold recovered window absent from search snapshot',30)
        require(entry['cold'] and entry['tab_id']==902,'Recovered window unexpectedly attached before user selection')
        with count_lock:
            require(counts['/cold-secondary-old']==0 and counts['/cold-secondary-target']==0,
                    'Cold recovered window eagerly navigated before search')
        before=main_rows(client)['aktivnaya']
        foreground(client);keys(device,'ctrl','shift','a')
        popup=attach_search_popup(client,device,pixel)
        fill_search(popup,'cold-secondary-target')
        js_wait(popup,'document.querySelectorAll("#tab-search-results [role=option]").length===1','Cold-window result was not unique')
        keys(device,'enter');client=release_search_popup(popup,device)
        extra_client=wait_for(lambda:connect_window(device,entry['window']),'Recovered secondary inspector unavailable',30)
        def cold_selected():
            session=call(extra_client,'obychnye_spisok',id='essentials-main')
            active=next((t for t in session['vkladki'] if t['id']==session['aktivnaya']),None)
            return active if active and active['adres']==base+'/cold-secondary-target' and active.get('browser_id',0)>0 and not active['zagruzka'] else None
        restored=wait_for(cold_selected,'Actual cold secondary target did not become selected/loaded',35)
        require(restored['id']!=902 and restored['route']=={'kind':'direct'},'Search did not remap the old ID with its exact route')
        time.sleep(.3)
        with count_lock:
            require(counts['/cold-secondary-target']>0 and counts['/cold-secondary-old']==0,
                    'Cold search loaded the previous active page before its intended target')
        report['secondary_native_header']=native_header(extra_client)
        client=wait_for(lambda:connect_window(device,'main'),'Main inspector did not reconnect after secondary verification',15);device.client=client
        require(main_rows(client)['aktivnaya']==before,'Cold secondary search changed main-window selection')
        report['checks'].append('cold_secondary_search_second_row_native_ID_remap_no_previous_active_HTTP')
        # The same extra window is now warm and reuses this one Super engine.
        extra_client=wait_for(lambda:connect_window(device,entry['window']),'Warm secondary inspector unavailable',15)
        extra=call(extra_client,'obychnye_spisok',id='essentials-main')
        call(extra_client,'obychnaya_komanda',id='essentials-main',komanda={'deystvie':'pereyti','id':extra['aktivnaya'],'adres':base+'/window-target'})
        client=wait_for(lambda:connect_window(device,'main'),'Main inspector did not reconnect for cross-window search',15);device.client=client
        wait_for(lambda:any(r['window']==entry['window'] and r['address']==base+'/window-target' for r in call(client,'tab_search_snapshot')),
                 'Actual extra-window navigation absent from global search')
        foreground(client);keys(device,'ctrl','shift','a')
        popup=attach_search_popup(client,device,pixel)
        fill_search(popup,'window-target')
        js_wait(popup,'document.querySelectorAll("#tab-search-results [role=option]").length===1','Cross-window result was not unique')
        keys(device,'enter');client=release_search_popup(popup,device)
        require(main_rows(client)['aktivnaya']==before,'Cross-window search selected a different main-window tab')
        extra_client=wait_for(lambda:connect_window(device,entry['window']),'Activated secondary inspector unavailable',15)
        require(call(extra_client,'plugin:window|is_focused',label=entry['window']),'Search did not focus the actual target window')
        extra=call(extra_client,'obychnye_spisok',id='essentials-main')
        require(next(t for t in extra['vkladki'] if t['id']==extra['aktivnaya'])['adres']==base+'/window-target','Wrong extra-window tab activated')
        client=wait_for(lambda:connect_window(device,'main'),'Main inspector did not reconnect for remaining essentials',15);device.client=client
        report['checks'].append('search_targets_actual_other_window_without_changing_main_selection')
        report['coverage']['search']='passed'
        # This scenario requires CEF keyboard focus, not an address-input focus.
        # Raise the owning shell and prove a physical click reached its real page
        # by a trusted-pointer HTTP witness before sending the CEF shortcut.
        call(client,'fokus_obolochke')
        call(client,'pokazat_dvizhki',vidno=True)
        point=js_wait(client,'(()=>{const r=document.querySelector(".pole")?.getBoundingClientRect();return r&&r.width>300&&r.height>200?[r.x+200,r.y+150]:null})()',
                      'Native CEF area unavailable for task-manager shortcut')
        task='[role="dialog"][aria-label="Диспетчер задач NexusBro"]'
        task_trace={'native_before_pointer':task_native_focus_snapshot(device)}
        key_http_before=counts['/physical-shift-escape/lazy-target']
        try:
            try:
                client.js(TASK_INPUT_OBSERVER.replace('__EXPECTED__',json.dumps(lazy['id'])))
                js_wait(client,'window.__taskInputObservation.listener_ready||window.__taskInputObservation.listener_failed',
                        'Task-input event observer did not settle',3)
            except Exception as error:task_trace['observer_error_type']=type(error).__name__
            if sys.platform!='win32':
                def main_activated():
                    sample=task_native_focus_snapshot(device,client)
                    task_trace['wm_before_pointer']=sample
                    return sample if sample.get('wm_main_active') is True else None
                wait_for(main_activated,'WM did not acknowledge the exact owned main window before the single CEF click',5)
            task_trace['cef_history_before_pointer']=client.js('window.__cefFocusHistory.snapshot('+json.dumps(lazy['id'])+')')
            pointer_before=counts['/physical-pointer/lazy-target']
            client.mouse(*point)
            wait_for(lambda:counts['/physical-pointer/lazy-target']>pointer_before,
                     'Physical task-manager click did not reach the owning main CEF page',15)
            report['task_cef_trusted_pointer_http_witness']=True
            task_trace['native_before']=task_native_focus_snapshot(device)
            task_trace['native_immediately_before_key']=task_native_focus_snapshot(device)
            task_trace['cef_history_before_key']=client.js('window.__cefFocusHistory.snapshot('+json.dumps(lazy['id'])+')')
            keys(device,'shift','esc')
            js_wait(client,'!!document.querySelector('+json.dumps(task)+')&&!!document.querySelector('+json.dumps(task+' tbody tr')+')',
                    'Physical CEF Shift+Escape did not open measured task manager')
        finally:
            task_trace['native_after']=task_native_focus_snapshot(device)
            task_trace['cef_trusted_shift_escape_http_seen']=counts['/physical-shift-escape/lazy-target']>key_http_before
            try:task_trace['shell']=client.js('window.__taskInputObservation?.stop()')
            except Exception as error:task_trace['capture_error_type']=type(error).__name__
            try:
                task_trace['cef_history_after']=client.js('window.__cefFocusHistory.snapshot('+json.dumps(lazy['id'])+')')
                current_pid=next(engine['pid'] for engine in call(client,'super_lifecycle_snapshot')['engines'] if engine['id']=='essentials-main')
                task_trace['cef_history_engine_identity_stable']=current_pid==history_engine_pid and psutil.Process(current_pid).create_time()==history_engine_birth
            except Exception as error:task_trace['cef_history_error_type']=type(error).__name__
            report['task_input_observation']=task_trace
            try:print('NEXUSBRO_TASK_INPUT_OBSERVATION '+json.dumps(task_trace),flush=True)
            except OSError:pass
        js_wait(client,'document.hasFocus()&&document.activeElement?.getAttribute("aria-label")==="Закрыть диспетчер задач"','CEF-opened task manager did not own keyboard focus')
        task_layout=client.js('(()=>{const t=document.querySelector(".browser-task-table"),p=t?.parentElement;if(!t||!p)return null;const r=p.getBoundingClientRect();return {width:document.querySelector(".browser-tasks").getBoundingClientRect().width,overflow:p.scrollWidth>p.clientWidth+1,cells:[...t.querySelectorAll("th,td")].every(c=>{const q=c.getBoundingClientRect();return q.left>=r.left-1&&q.right<=r.right+1;})};})()')
        require(task_layout and not task_layout['overflow'] and task_layout['cells'],'Native task table clipped a column or required horizontal scrolling')
        report['task_layout']=task_layout
        image(device,out/'native-task-manager.png')
        measured=call(client,'browser_tasks_snapshot')
        samples=measured['totals']['cpu_samples'];pids={s['pid'] for s in samples}
        require(len(pids)==len(samples) and measured['totals']['processes']==len(samples),'Process snapshot duplicates ownership')
        require(unrelated.pid not in pids,'Unrelated sibling process entered browser task metrics')
        wrapper=psutil.Process(device.app.pid)
        permitted={wrapper.pid}|{p.pid for p in wrapper.children(recursive=True)}
        require(pids and pids<=permitted,'Task metrics include a process outside the launched app tree')
        roots=[]
        for pid in pids:
            try:
                process=psutil.Process(pid)
                if process.ppid() not in pids: roots.append(process)
            except psutil.NoSuchProcess:
                pass
        require(len(roots)==1 and pathlib.Path(roots[0].exe()).resolve()==exe,'Measured process root is not the actual app binary')
        shell=roots[0];before_os=shell.memory_info().rss
        measured=call(client,'browser_tasks_snapshot')
        after_os=shell.memory_info().rss
        own=next(p for p in measured['totals']['cpu_samples'] if p['pid']==shell.pid)
        require(isinstance(own['working_set_bytes'],int) and own['working_set_bytes']>0,'Native own-process working set unavailable')
        require(min(before_os,after_os)-8*1048576<=own['working_set_bytes']<=max(before_os,after_os)+8*1048576,
                'Actual OS RSS differs materially from the backend working-set measurement')
        require(all(s['identity'].startswith(str(s['pid'])+':') and s['cpu_time_ms']>=0 for s in measured['totals']['cpu_samples']),
                'Native CPU counters lack process creation identities')
        groups=measured['groups']
        require(any(g['super_id']=='essentials-main' and g['processes']>0 for g in groups),'Live Super process group absent')
        require(sum(g['processes'] for g in groups)==measured['totals']['processes'],'Group process counts double count shared processes')
        require(measured['scope']=='verified_descendants_of_this_instance','Process snapshot did not enforce instance ancestry')
        time.sleep(2.2)
        js_wait(client,'Array.from(document.querySelectorAll('+json.dumps(task+' tbody td')+')).some(e=>e.textContent.includes("%"))',
                'Second real task-manager sample did not display CPU deltas')
        report['native_metrics']={'owned_processes':measured['totals']['processes'],
            'working_set_bytes':measured['totals']['working_set_bytes'],'private_bytes':measured['totals']['private_bytes'],
            'complete':measured['complete'],'unrelated_sibling_excluded':True,'root_rss_bracket_matches':True}
        keys(device,'esc');js_wait(client,'!document.querySelector('+json.dumps(task)+')','Escape did not close task manager')
        report['checks'].append('physical_task_shortcut_real_owned_OS_metrics_other_process_excluded')
        report['coverage']['tasks']='passed'
        # Observe real backend events; no application event or IPC response is replaced.
        foreground(client)
        client.js('window.__essentialsErrors=[];window.__essentialsListenReady=false;'
            'window.__essentialsHandler=window.__TAURI_INTERNALS__.transformCallback(e=>{if(e.payload?.data?.tip==="navigation-error")window.__essentialsErrors.push(e.payload);});'
            'window.__TAURI_INTERNALS__.invoke("plugin:event|listen",{event:"stranica-ui",target:{kind:"Window",label:"main"},handler:window.__essentialsHandler}).then(id=>{window.__essentialsListener=id;window.__essentialsListenReady=true;});true')
        js_wait(client,'window.__essentialsListenReady','Real network event observer did not register')
        blocked=socket.socket();blocked.bind(('127.0.0.1',0))
        failed_url=f'http://127.0.0.1:{blocked.getsockname()[1]}/real-refused'
        active=main_rows(client)['aktivnaya']
        call(client,'obychnaya_komanda',id='essentials-main',komanda={'deystvie':'pereyti','id':active,'adres':failed_url})
        error=js_wait(client,'window.__essentialsErrors.find(e=>e.super_id==="essentials-main"&&e.data.id==='+str(active)+')',
                      'Real CEF failed connection did not emit a native network error',35)
        require(isinstance(error['data']['code'],int) and error['data']['code']<0,'Network witness was not a Chromium failure')
        banner=js_wait(client,'(()=>{const e=document.querySelector(".oshibka-navigacii[role=alert]");return e&&e.getBoundingClientRect().height>0?e.textContent:null})()',
                       'Real failed navigation did not display the network error banner')
        require('Путь: Прямое соединение' in banner and 'Путь не менялся' in banner,
                'Network failure lost the effective direct route or promised automatic fallback')
        current=next(t for t in main_rows(client)['vkladki'] if t['id']==active)
        require(current['route']=={'kind':'direct'} and current['adres']==failed_url,'Failed navigation changed route or logical target')
        network_layout=client.js('(()=>{const e=document.querySelector(".network-error"),b=e?.querySelector(".network-error-retry");if(!e||!b)return null;const r=e.getBoundingClientRect(),n=document.querySelector(".navigaciya").getBoundingClientRect(),p=document.querySelector(".pole").getBoundingClientRect(),q=b.getBoundingClientRect();return {outsideForm:!e.closest("form"),top:r.top,bottom:r.bottom,navBottom:n.bottom,pageTop:p.top,noHorizontalClip:e.scrollWidth<=e.clientWidth+1,retryType:b.type,retryLeft:q.left,retryRight:q.right,width:innerWidth,x:q.x+12,y:q.y+5,k:devicePixelRatio||1,rgb:getComputedStyle(b).backgroundColor.match(/\\d+/g).slice(0,3).map(Number)};})()')
        require(network_layout and network_layout['outsideForm'] and network_layout['top']>=network_layout['navBottom']-1 and network_layout['bottom']<=network_layout['pageTop']+1 and network_layout['noHorizontalClip'] and network_layout['retryType']=='button' and 0<=network_layout['retryLeft']<network_layout['retryRight']<=network_layout['width'],'Native error banner or Retry was clipped/inside the address form')
        # Actual screen pixels must show the accent Retry above native CEF, not merely DOM visibility.
        from PIL import ImageGrab
        origin=client.command('plugin:window|inner_position',label='main')
        point=(round(origin['x']+network_layout['x']*network_layout['k']),round(origin['y']+network_layout['y']*network_layout['k']))
        def retry_painted():
            screen=ImageGrab.grab() if sys.platform=='win32' else ImageGrab.grab(xdisplay=device.display)
            rgb=screen.convert('RGB').getpixel(point)
            return list(rgb) if max(abs(rgb[i]-network_layout['rgb'][i]) for i in range(3))<24 else None
        report['network_retry_painted_rgb']=wait_for(retry_painted,'Native CEF covered the visible Retry control',8)
        report['network_layout']=network_layout
        image(device,out/'native-real-network-error.png')
        retry_port=blocked.getsockname()[1];blocked.close();blocked=None
        recovered_server=http.server.ThreadingHTTPServer(('127.0.0.1',retry_port),Page)
        threading.Thread(target=recovered_server.serve_forever,daemon=True).start()
        # Physical Retry activates the same failed URL, now served by a real HTTP listener.
        client.js('(()=>{const e=Array.from(document.querySelectorAll(".oshibka-navigacii[role=alert] button")).find(e=>e.textContent==="Повторить");if(!e)return false;e.setAttribute("data-native-retry","true");return true})()')
        click_control(client,'[data-native-retry="true"]',15)
        loaded(client,failed_url)
        js_wait(client,'!document.querySelector(".oshibka-navigacii[role=alert]")','Recovered navigation retained stale network warning')
        with count_lock: require(counts['/real-refused']>0,'Retry did not reach the recovered real HTTP server')
        report['network_witness']={'native_code':error['data']['code'],'route_preserved':True,'same_url_retry_reached_real_server':True}
        report['checks'].append('real_connection_refusal_native_event_visible_route_and_physical_retry_recovery')
        report['coverage']['network_error']='passed'
        report['completed']=True
    except Exception as error:
        report['failure_type']=type(error).__name__
        report['failure']=str(error)[:1200]
        if device and device.app:
            report['app_exit_code_at_failure']=device.app.poll()
            try:
                process=psutil.Process(device.app.pid)
                report['owned_tree_alive_at_failure']=len(process.children(recursive=True))
            except psutil.NoSuchProcess:
                report['owned_tree_alive_at_failure']=0
        with count_lock:
            expected_paths=('/loaded','/lazy-target','/sleeping-super','/private-super','/private-ordinary','/cold-secondary-old','/cold-secondary-target','/window-target','/real-refused')
            report['failure_http_counts']={path:counts[path] for path in expected_paths}
            report['failure_other_http_requests']=sum(count for path,count in counts.items() if path not in expected_paths)
        failure_diagnostics(device,out,report)
        raise
    finally:
        write_json(out/'results.json',report)
        if extra_client:
            try: extra_client.close()
            except Exception: pass
        if device:
            for observed in getattr(device,'essentials_clients',{}).values():
                try: observed.close()
                except Exception: pass
            device.close()
            if report.get('failure_type'):
                copy_failure_logs(device,out,report)
                write_json(out/'results.json',report)
        if wm:wm.close()
        if blocked: blocked.close()
        for fixture in (server,recovered_server):
            if fixture: fixture.shutdown();fixture.server_close()
        if unrelated:
            if unrelated.poll() is None: unrelated.terminate()
            unrelated.wait(timeout=5)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe',required=True)
    parser.add_argument('--cef',required=True)
    parser.add_argument('--out',required=True)
    run(parser.parse_args())


if __name__=='__main__':
    main()
