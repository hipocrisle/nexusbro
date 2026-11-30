#!/usr/bin/env python3
"""GHA-only REAL CEF button -> native SaveAs -> route-bound local WebM download.
No direct download IPC/path injection, JS click, renderer fetch or fallback.
Output contains only fixed stages/numeric receipts; disposable media stays local.
Native source preparation is not itself a passing native acceptance run.
"""
import argparse
import hashlib
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

import psutil
from security_native import Device, call, js_wait, require, super_record, wait_for
from tab_routes import WindowsDevice, switch_super, rows, click_control
from youtube_player_native import Fixture, Trust, certificates, observe, physical, foreground
from hibernation_cookie_probe import tls_proxy_preflight

SUPER='download-a'


def keys(device,*sequence):
    if sys.platform=='win32':
        import pyautogui as gui
        for key in sequence:
            if '+' in key:gui.hotkey(*key.lower().split('+'))
            else:gui.press(key.lower())
    else:
        for key in sequence:subprocess.run(['xdotool','key','--clearmodifiers',key],env={**os.environ,'DISPLAY':device.display},check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)


def owned_pids(device):
    require(device.app is not None and device.app.poll() is None,'Owned application not alive')
    root=psutil.Process(device.app.pid)
    return {root.pid,*[p.pid for p in root.children(recursive=True)]}



def windows_native_dialog_handles():
    """Private HWNDs from native enumeration; never serialize handles or titles."""
    import ctypes
    from ctypes import wintypes
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.GetClassNameW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int];user.GetClassNameW.restype=ctypes.c_int
    handles=[];scanned=0;complete=True
    callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    @callback_type
    def collect(handle,_):
        nonlocal scanned,complete
        scanned+=1
        if scanned>512:complete=False;return False
        name=ctypes.create_unicode_buffer(64)
        if user.GetClassNameW(handle,name,len(name)) and name.value=='#32770':
            if len(handles)>=8:complete=False;return False
            handles.append(handle)
        return True
    user.EnumWindows.argtypes=[callback_type,wintypes.LPARAM];user.EnumWindows.restype=wintypes.BOOL
    if not user.EnumWindows(collect,0) and complete:complete=False
    return handles,complete


def dialogs(device):
    owned=owned_pids(device)
    if sys.platform=='win32':
        import ctypes
        from ctypes import wintypes
        from youtube_player_native import native_owner
        user=ctypes.WinDLL('user32',use_last_error=True)
        user.GetWindow.argtypes=[wintypes.HWND,wintypes.UINT];user.GetWindow.restype=wintypes.HWND
        user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)];user.GetWindowThreadProcessId.restype=wintypes.DWORD
        user.IsWindowVisible.argtypes=[wintypes.HWND];user.IsWindowVisible.restype=wintypes.BOOL
        user.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)];user.GetWindowRect.restype=wintypes.BOOL
        root=native_owner(device).handle
        handles,complete=windows_native_dialog_handles()
        require(complete,'Native Windows dialog enumeration bound exceeded')
        left,top,sw,sh=(user.GetSystemMetrics(index) for index in (76,77,78,79))
        actual=set()
        for handle in handles:
            pid=wintypes.DWORD();user.GetWindowThreadProcessId(handle,ctypes.byref(pid))
            if pid.value not in owned or not user.IsWindowVisible(handle):continue
            rect=wintypes.RECT()
            if not user.GetWindowRect(handle,ctypes.byref(rect)):continue
            width,height=rect.right-rect.left,rect.bottom-rect.top
            if not (0<width<=16384 and 0<height<=16384 and sw>0 and sh>0
                    and rect.right>left and rect.bottom>top and rect.left<left+sw and rect.top<top+sh):continue
            cursor=handle;seen=set()
            for _ in range(8):
                if not cursor or cursor in seen:break
                if cursor==root:actual.add(handle);break
                seen.add(cursor);cursor=user.GetWindow(cursor,4)
        return actual
    found=set()
    for pid in owned:
        result=subprocess.run(['xdotool','search','--onlyvisible','--pid',str(pid)],env={**os.environ,'DISPLAY':device.display},capture_output=True,text=True,timeout=4)
        if result.returncode==0:found.update(int(x) for x in result.stdout.splitlines() if x.isdecimal())
    # GTK maps owned child/tooltip windows while entering a filename. They are
    # not native file dialogs: accepting the first new arbitrary XID selected
    # a transient 1021x48 non-dialog in the real no-overwrite checkpoint.
    require(len(found)<=64,'Native dialog observation bound exceeded')
    actual=set()
    for window in found:
        properties=subprocess.run(['xprop','-id',str(window),'_NET_WM_WINDOW_TYPE'],
            env={**os.environ,'DISPLAY':device.display},capture_output=True,text=True,timeout=3)
        if properties.returncode==0 and len(properties.stdout)<=4096 and '_NET_WM_WINDOW_TYPE_DIALOG' in properties.stdout:
            actual.add(window)
    return actual




def classify_windows_edit_label(label):
    if not isinstance(label,str) or len(label)>80:return 'other'
    label=label.strip().rstrip(':').strip().lower()
    if label in {'file name','имя файла'}:return 'file_name'
    if label in {'address','адрес'}:return 'folder_address'
    if label in {'search','search box','поиск'}:return 'search'
    return 'other'


def windows_dialog_observation(device,*,inspect_default=False):
    """Best-effort evidence must never replace the real native test outcome."""
    try:return _windows_dialog_observation(device,inspect_default=inspect_default)
    except Exception:return {'dialogs':[],'complete':False,'observation_unavailable':True}


def _windows_dialog_observation(device,*,inspect_default=False):
    """Read-only bounded metadata, including foreign dialogs; never authorize input."""
    if sys.platform!='win32':return None
    import ctypes
    from ctypes import wintypes
    from pywinauto import Desktop
    from youtube_player_native import native_owner
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.GetWindow.argtypes=[wintypes.HWND,wintypes.UINT];user.GetWindow.restype=wintypes.HWND
    user.GetClassNameW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int];user.GetClassNameW.restype=ctypes.c_int
    user.IsWindowVisible.argtypes=[wintypes.HWND];user.IsWindowVisible.restype=wintypes.BOOL
    user.IsIconic.argtypes=[wintypes.HWND];user.IsIconic.restype=wintypes.BOOL
    user.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)];user.GetWindowRect.restype=wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)];user.GetWindowThreadProcessId.restype=wintypes.DWORD
    user.GetWindowTextW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int];user.GetWindowTextW.restype=ctypes.c_int
    root=native_owner(device).handle;owned=owned_pids(device)
    result={'dialogs':[],'complete':True}
    handles,result['complete']=windows_native_dialog_handles()
    left,top,sw,sh=(user.GetSystemMetrics(index) for index in (76,77,78,79))
    expected='YouTube-BaW_jenozKc-fixture-video.webm'
    known_titles={'Save As','Save as','Сохранить как','Сохранение','Speichern unter'}
    for handle in handles:
        item={'owned_process':False,'process':'other','root_owner_match':False,
              'root_owner_depth':None,'owner_chain_complete':False,'known_save_as_title':False,
              'filename_edit_1001':False,'selected_edit_label':'other','filename_value_checked':False,
              'expected_fixture_filename':False,'expected_video_prefix':False,'webm_suffix':False,
              'save_button':False,'cancel_button':False,'controls_complete':True}
        result['dialogs'].append(item)
        try:
            pid=wintypes.DWORD();user.GetWindowThreadProcessId(handle,ctypes.byref(pid));pid=pid.value
            item['owned_process']=pid in owned
            item['native_visible']=bool(user.IsWindowVisible(handle));item['native_iconic']=bool(user.IsIconic(handle))
            rect=wintypes.RECT();read=bool(user.GetWindowRect(handle,ctypes.byref(rect)))
            width,height=rect.right-rect.left,rect.bottom-rect.top
            valid=read and 0<width<=16384 and 0<height<=16384
            item['native_rect_valid']=valid
            item['native_width']=width if valid else None;item['native_height']=height if valid else None
            item['native_intersects_screen']=bool(valid and sw>0 and sh>0 and rect.right>left and rect.bottom>top and rect.left<left+sw and rect.top<top+sh)
            name=psutil.Process(pid).name().lower()
            item['process']={'nexusbro.exe':'nexusbro','msedgewebview2.exe':'msedgewebview2',
                             'explorer.exe':'explorer','dllhost.exe':'dllhost'}.get(name,'other')
            cursor=handle;seen=set()
            for depth in range(8):
                if not cursor: item['owner_chain_complete']=True;break
                if cursor in seen:break
                if cursor==root:
                    item['root_owner_match']=True;item['root_owner_depth']=depth
                    item['owner_chain_complete']=True;break
                seen.add(cursor);cursor=user.GetWindow(cursor,4)
            title=ctypes.create_unicode_buffer(128)
            user.GetWindowTextW(handle,title,len(title));item['known_save_as_title']=title.value in known_titles
            window=Desktop(backend='uia').window(handle=handle)
            item['uia_offscreen']=not window.is_visible()
            pending=list(window.children())[:33];inspected=0
            while pending and inspected<32:
                control=pending.pop(0);inspected+=1
                info=control.element_info;identity=info.automation_id;kind=info.control_type
                if kind=='Edit' and identity=='1001':
                    item['filename_edit_1001']=True
                    item['selected_edit_label']=classify_windows_edit_label(info.name)
                    if inspect_default:
                        value=control.get_value();item['filename_value_checked']=True
                        item['expected_fixture_filename']=isinstance(value,str) and len(value)<=256 and value==expected
                        item['expected_video_prefix']=isinstance(value,str) and len(value)<=256 and value.startswith('YouTube-BaW_jenozKc-')
                        item['webm_suffix']=isinstance(value,str) and len(value)<=256 and value.endswith('.webm')
                if kind=='Button':
                    item['save_button'] |= identity=='1' or info.name in {'Save','Сохранить','Speichern'}
                    item['cancel_button'] |= identity=='2' or info.name in {'Cancel','Отмена','Abbrechen'}
                remaining=33-inspected-len(pending)
                if remaining>0:pending.extend(list(control.children())[:remaining])
            item['controls_complete']=not pending
        except Exception:
            item['observation_unavailable']=True;result['complete']=False
    return result


def capture_owned_linux_dialog(device,out,report):
    """Best-effort evidence only; no input and no full-screen capture."""
    receipt={'saved':False,'incomplete':True}
    report['native_dialog_capture']=receipt
    if sys.platform=='win32':return
    try:
        from PIL import ImageGrab
        root=psutil.Process(device.app.pid)
        birth=root.create_time()
        require(device.app.poll() is None,'Capture owner exited')
        owned={p.pid:p.create_time() for p in [root,*root.children(recursive=True)]}
        candidates=dialogs(device)
        require(len(candidates)==1,'Capture dialog ambiguous')
        window=next(iter(candidates))
        env={**os.environ,'DISPLAY':device.display}
        def identity():
            require(device.app.poll() is None and root.is_running() and root.create_time()==birth,'Capture owner changed')
            result=subprocess.run(['xprop','-id',str(window),'_NET_WM_PID','_NET_WM_WINDOW_TYPE'],env=env,capture_output=True,text=True,timeout=3)
            require(result.returncode==0 and len(result.stdout)<=4096,'Capture metadata unavailable')
            import re
            match=re.search(r'_NET_WM_PID[^=]*=\s*(\d+)',result.stdout)
            require(match is not None and '_NET_WM_WINDOW_TYPE_DIALOG' in result.stdout,'Capture dialog identity missing')
            pid=int(match[1]);require(pid in owned and psutil.Process(pid).create_time()==owned[pid],'Capture dialog owner changed')
            require(dialogs(device)=={window},'Capture dialog changed')
            return pid
        pid=identity()
        result=subprocess.run(['xdotool','getwindowgeometry','--shell',str(window)],env=env,capture_output=True,text=True,timeout=3)
        require(result.returncode==0 and len(result.stdout)<=4096,'Capture geometry unavailable')
        values={}
        for line in result.stdout.splitlines():
            key,_,value=line.partition('=')
            if key in {'X','Y','WIDTH','HEIGHT'} and value.lstrip('-').isdecimal():values[key]=int(value)
        require(set(values)=={'X','Y','WIDTH','HEIGHT'},'Capture geometry invalid')
        x,y,w,h=(values[k] for k in ('X','Y','WIDTH','HEIGHT'))
        screen=subprocess.check_output(['xdotool','getdisplaygeometry'],env=env,text=True,timeout=3).split()
        require(len(screen)==2 and all(v.isdecimal() for v in screen),'Capture screen invalid')
        sw,sh=map(int,screen)
        require(80<=w<=1600 and 80<=h<=1200 and x>=0 and y>=0 and x+w<=sw and y+h<=sh,'Capture bounds invalid')
        image=ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=device.display)
        require(identity()==pid,'Capture identity changed')
        # Commit evidence only after the same live owner and dialog recheck.
        image.save(out/'native-save-dialog.png')
        receipt.update(saved=True,incomplete=False,width=w,height=h)
    except Exception:
        pass  # Preserve the original native test failure, never substitute it.


def backtabs(*,busy=False,audio=False):
    # Offline assertion against the SHIPPED HTML, after removal of the optional service links.
    # Actual key delivery remains physical; no CEF DOM actions are injected.
    class Focus(HTMLParser):
        def __init__(self):super().__init__();self.order=[]
        def handle_starttag(self,tag,attrs):
            attrs=dict(attrs);identifier=attrs.get('id')
            if identifier in {'download-video','download-audio','download-cancel','sponsor','play'}:self.order.append(identifier)
            elif tag=='a' and attrs.get('href') in ('https://sponsor.ajay.app/','https://returnyoutubedislike.com/'):
                self.order.append('sponsor-link' if 'sponsor.ajay' in attrs['href'] else 'ratings-link')
    parser=Focus();parser.feed((Path(__file__).resolve().parents[2]/'desktop/src-tauri/src/youtube_player/player.html').read_text(encoding='utf-8'))
    require(parser.order==['download-video','download-audio','download-cancel','sponsor','play'],'Shipped player focus order changed')
    active=[name for name in parser.order if name not in ({'download-video','download-audio'} if busy else {'download-cancel'})]
    target='download-cancel' if busy else 'download-audio' if audio else 'download-video'
    return active.index('play')-active.index(target)


def focus_download(client,device,tab,target,diagnostics):
    navigation=diagnostics.setdefault('control_navigation',[])
    require(len(navigation)<16,'Native download focus diagnostic bound exceeded')
    receipt={'target':target,'observed_controls':[],'reached':False};navigation.append(receipt)
    for step in range(17):
        state=observe(client,SUPER,tab);active=state.get('active_control')
        require(type(active)is int and 0<=active<=11,'Native download focus feedback unavailable')
        receipt['observed_controls'].append(active)
        if active==target:receipt['reached']=True;return
        require(step<16,'Native download control focus bound exceeded')
        keys(device,'shift+Tab')


def start_chooser(client,device,diagnostics,*,audio=False):
    if sys.platform=='win32':
        observed=diagnostics.setdefault('windows_dialog_observations',[])
        if len(observed)<8:
            observed.append({'phase':'before_activation','state':windows_dialog_observation(device,inspect_default=not observed)})
    before=dialogs(device)
    # Painted native Play establishes genuine CEF focus; derive the complete
    # shipped native tab order, including footer links, before physical input.
    physical(client,device,'play',diagnostics)
    backtabs(audio=audio)  # Keep the shipped control-order contract checked.
    focus_download(client,device,rows(client,SUPER)['aktivnaya'],8 if audio else 7,diagnostics)
    keys(device,'enter' if sys.platform=='win32' else 'Return')
    appeared=wait_for(lambda:dialogs(device)-before,'Native SaveAs did not appear',15)
    require(len(appeared)==1,'Native SaveAs ambiguous')
    return next(iter(appeared))


def linux_modal_observation(device,original,candidate):
    """Bounded read-only X11 metadata; never return titles, XIDs or paths."""
    env={**os.environ,'DISPLAY':device.display}
    def properties(window):
        result=subprocess.run(['xprop','-id',str(window),'_NET_WM_WINDOW_TYPE','_NET_WM_STATE','WM_TRANSIENT_FOR'],env=env,capture_output=True,text=True,timeout=3)
        text=result.stdout if len(result.stdout)<=8192 else ''
        transient=None
        import re
        match=re.search(r'WM_TRANSIENT_FOR[^\n]*?(0x[0-9a-fA-F]+)',text)
        if match:transient=int(match[1],16)
        geometry=subprocess.run(['xdotool','getwindowgeometry','--shell',str(window)],env=env,capture_output=True,text=True,timeout=3)
        numbers={}
        for line in geometry.stdout.splitlines()[:8]:
            key,_,value=line.partition('=')
            if key in {'WIDTH','HEIGHT'} and value.isdecimal():numbers[key.lower()]=int(value)
        return {'properties_read':result.returncode==0,'type_dialog':'_NET_WM_WINDOW_TYPE_DIALOG' in text,
                'modal':'_NET_WM_STATE_MODAL' in text,'hidden':'_NET_WM_STATE_HIDDEN' in text,
                'transient_matches_original':transient==original,**numbers}
    focused=subprocess.run(['xdotool','getwindowfocus'],env=env,capture_output=True,text=True,timeout=3)
    focus=focused.stdout.strip()
    visible=dialogs(device)
    return {'owned_visible_count':len(visible),'original_visible':original in visible,
            'candidate_visible':candidate in visible,'focus_read':focused.returncode==0 and focus.isdecimal(),
            'focus_is_original':focus==str(original),'focus_is_candidate':focus==str(candidate),
            'original':properties(original),'candidate':properties(candidate)}



def windows_read_control_text(handle):
    """WM_GETTEXT marshals cross-process controls into a fixed local buffer."""
    import ctypes
    from ctypes import wintypes
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.SendMessageTimeoutW.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM,
                                      wintypes.UINT,wintypes.UINT,ctypes.POINTER(ctypes.c_size_t)]
    user.SendMessageTimeoutW.restype=ctypes.c_size_t
    text=ctypes.create_unicode_buffer(514);size=ctypes.c_size_t()
    ok=user.SendMessageTimeoutW(handle,0x000D,len(text),ctypes.cast(text,ctypes.c_void_p).value,
                               0x0002,500,ctypes.byref(size))
    if not ok:return None,False
    if size.value>512:return None,False
    return text.value,True


def windows_foreground_layout():
    import ctypes
    from ctypes import wintypes
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.GetForegroundWindow.restype=wintypes.HWND
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)];user.GetWindowThreadProcessId.restype=wintypes.DWORD
    user.GetKeyboardLayout.argtypes=[wintypes.DWORD];user.GetKeyboardLayout.restype=wintypes.HANDLE
    thread=user.GetWindowThreadProcessId(user.GetForegroundWindow(),None)
    if not thread:return 'other'
    language=(user.GetKeyboardLayout(thread) or 0)&0xffff
    return {0x0409:'US',0x0419:'RU'}.get(language,'other')



def windows_path_focus(device,dialog,target):
    """Read native foreground/focus roles only; no handles or process IDs escape."""
    result={'observed':False,'foreground':'other','focus':'other'}
    try:
        import ctypes
        from ctypes import wintypes
        class GuiThreadInfo(ctypes.Structure):
            _fields_=[('size',wintypes.DWORD),('flags',wintypes.DWORD),
                      ('active',wintypes.HWND),('focus',wintypes.HWND),('capture',wintypes.HWND),
                      ('menu_owner',wintypes.HWND),('move_size',wintypes.HWND),('caret',wintypes.HWND),
                      ('caret_rect',wintypes.RECT)]
        user=ctypes.WinDLL('user32',use_last_error=True)
        user.GetForegroundWindow.restype=wintypes.HWND
        user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)];user.GetWindowThreadProcessId.restype=wintypes.DWORD
        user.GetGUIThreadInfo.argtypes=[wintypes.DWORD,ctypes.POINTER(GuiThreadInfo)];user.GetGUIThreadInfo.restype=wintypes.BOOL
        user.IsChild.argtypes=[wintypes.HWND,wintypes.HWND];user.IsChild.restype=wintypes.BOOL
        owned=owned_pids(device);edit=target.handle;pid=wintypes.DWORD()
        user.GetWindowThreadProcessId(edit,ctypes.byref(pid))
        if not edit or pid.value not in owned or not user.IsChild(dialog,edit):return result
        foreground=user.GetForegroundWindow();thread=user.GetWindowThreadProcessId(foreground,None)
        state=GuiThreadInfo();state.size=ctypes.sizeof(state)
        if not foreground or not thread or not user.GetGUIThreadInfo(thread,ctypes.byref(state)):return result
        def role(handle):
            if handle==edit:return 'same_edit'
            if handle==dialog or handle and user.IsChild(dialog,handle):return 'same_dialog'
            return 'other'
        result.update(observed=True,foreground=role(foreground),focus=role(state.focus))
    except Exception:
        pass  # Best-effort diagnostic, never change physical input or acceptance.
    return result


def full_native_selection(value,bounded,start,end):
    return (bounded and isinstance(value,str) and type(start) is int and type(end) is int
            and start==0 and end==len(value.encode('utf-16-le'))//2 and 0<=end<=512)


def windows_read_selection(handle):
    """Bounded standard Edit EM_GETSEL; no text mutation or selection command."""
    import ctypes
    from ctypes import wintypes
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.SendMessageTimeoutW.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM,
                                      wintypes.UINT,wintypes.UINT,ctypes.POINTER(ctypes.c_size_t)]
    user.SendMessageTimeoutW.restype=ctypes.c_size_t
    result=ctypes.c_size_t()
    ok=user.SendMessageTimeoutW(handle,0x00B0,0,0,0x0003,200,ctypes.byref(result))
    if not ok or result.value==0xffffffff:return None
    start,end=result.value&0xffff,(result.value>>16)&0xffff
    if not 0<=start<=end<=512:return None
    return start,end


def windows_focus_ready(device,dialog,target):
    def ready():
        state=windows_path_focus(device,dialog,target)
        return state if state.get('observed') and state.get('foreground')=='same_dialog' and state.get('focus')=='same_edit' else None
    return wait_for(ready,'Native SaveAs filename focus not ready',2)


def windows_selection_ready(device,dialog,target,diagnostics):
    receipt={'focus_ready':True,'selection_observed':False,'selection_full':False}
    if diagnostics is not None:
        items=diagnostics.setdefault('windows_selection',[])
        require(len(items)<8,'Native SaveAs selection diagnostic bound exceeded')
        items.append(receipt)
    deadline=time.monotonic()+2
    while True:
        state=windows_path_focus(device,dialog,target)
        focused=state.get('observed') and state.get('foreground')=='same_dialog' and state.get('focus')=='same_edit'
        selection=windows_read_selection(target.handle) if focused else None
        value,bounded=windows_read_control_text(target.handle) if focused else (None,False)
        receipt['focus_ready']=bool(focused)
        receipt['selection_observed']=selection is not None
        if selection is not None:
            receipt.update(selection_start=selection[0],selection_end=selection[1],
                           initial_empty=bool(bounded and value==''),
                           initial_utf16_length=len(value.encode('utf-16-le'))//2 if bounded and isinstance(value,str) else None,
                           selection_full=full_native_selection(value,bounded,*selection))
            if receipt['selection_full']:return state
        if time.monotonic()>=deadline:break
        time.sleep(.05) # Observe the single Ctrl+A; never send it again.
    require(False,'Native SaveAs filename selection not ready')


def unicode_input_types(bits):
    import ctypes as c
    require(bits in (32,64),'Native Unicode input ABI invalid')
    pointer=c.c_uint64 if bits==64 else c.c_uint32
    class Mouse(c.Structure):
        _fields_=[('dx',c.c_int32),('dy',c.c_int32),('mouseData',c.c_uint32),('flags',c.c_uint32),('time',c.c_uint32),('extra',pointer)]
    class Keyboard(c.Structure):
        _fields_=[('vk',c.c_uint16),('scan',c.c_uint16),('flags',c.c_uint32),('time',c.c_uint32),('extra',pointer)]
    class Hardware(c.Structure):
        _fields_=[('message',c.c_uint32),('low',c.c_uint16),('high',c.c_uint16)]
    class Payload(c.Union):_fields_=[('mouse',Mouse),('keyboard',Keyboard),('hardware',Hardware)]
    class Input(c.Structure):_fields_=[('kind',c.c_uint32),('payload',Payload)]
    require(c.sizeof(Input)==(40 if bits==64 else 28) and Input.payload.offset==(8 if bits==64 else 4),'Native Unicode input ABI invalid')
    return Input


def unicode_input_events(text,bits):
    require(isinstance(text,str) and '\0' not in text,'Native Unicode input text invalid')
    raw=text.encode('utf-16-le');require(0<len(raw)<=2048,'Native Unicode input text invalid')
    units=[int.from_bytes(raw[i:i+2],'little') for i in range(0,len(raw),2)]
    Input=unicode_input_types(bits);events=(Input*(2*len(units)))()
    for index,unit in enumerate(units):
        for offset,flags in ((0,0x0004),(1,0x0004|0x0002)):
            event=events[2*index+offset];event.kind=1;event.payload.keyboard.vk=0
            event.payload.keyboard.scan=unit;event.payload.keyboard.flags=flags
    return Input,events


def insert_unicode_events_once(send,events,size,receipt):
    receipt['inserted_events']=int(send(len(events),events,size))
    require(receipt['inserted_events']==len(events),'Native Unicode input insertion incomplete')


def windows_unicode_write(device,dialog,target,text,diagnostics):
    # Actual foreground text input, not an Edit-control setter or clipboard.
    # https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput
    # https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-keybdinput
    import ctypes as c
    user=c.WinDLL('user32',use_last_error=True)
    user.GetAsyncKeyState.argtypes=[c.c_int];user.GetAsyncKeyState.restype=c.c_int16
    deadline=time.monotonic()+1
    while any(user.GetAsyncKeyState(key)&0x8000 for key in (0x11,0x10,0x12,0x5b,0x5c)):
        require(time.monotonic()<deadline,'Native Unicode input modifiers not released')
        time.sleep(.025) # Observation only; never synthesize a modifier release.
    focus=windows_path_focus(device,dialog,target)
    require(focus.get('observed') and focus.get('foreground')=='same_dialog' and focus.get('focus')=='same_edit','Native SaveAs filename focus not ready')
    Input,events=unicode_input_events(text,c.sizeof(c.c_void_p)*8)
    receipt={'unicode_stream':True,'modifiers_released':True,'expected_events':len(events),'inserted_events':0,'input_bytes':c.sizeof(Input)}
    if diagnostics is not None:
        items=diagnostics.setdefault('windows_unicode_input',[])
        require(len(items)<8,'Native Unicode input diagnostic bound exceeded');items.append(receipt)
    user.SendInput.argtypes=[c.c_uint32,c.POINTER(Input),c.c_int];user.SendInput.restype=c.c_uint32
    insert_unicode_events_once(user.SendInput,events,c.sizeof(Input),receipt)


def single_deletion_diagnostic(value,expected):
    result={'single_deletion_index':None,'single_deletion_charclass':None,'single_deletion_ambiguous':False}
    if not isinstance(value,str) or not isinstance(expected,str) or len(expected)>512 or len(value)!=len(expected)-1:return result
    positions=[i for i in range(len(expected)) if expected[:i]+expected[i+1:]==value]
    if not positions:return result
    result['single_deletion_ambiguous']=len(positions)>1
    if len(positions)==1:result['single_deletion_index']=positions[0]
    char=expected[positions[0]]
    result['single_deletion_charclass']=('path_separator' if char in '/\\' else 'drive_separator' if char==':' else
        'ascii_letter' if char.isascii() and char.isalpha() else 'digit' if char.isascii() and char.isdigit() else
        'space' if char==' ' else 'non_ascii' if not char.isascii() else 'punctuation' if char.isprintable() else 'control')
    return result


def path_entry_comparison(value,bounded,expected):
    checked=isinstance(value,str)
    valid=bool(bounded and checked)
    result={'filename_checked':checked,'filename_bounded':bool(bounded),
            'filename_equals_expected_target':valid and value==expected,
            'filename_empty':valid and not value,
            'filename_length_equal':valid and len(value)==len(expected),
            'filename_casefold_equal':valid and value.casefold()==expected.casefold(),
            'filename_basename_suffix':valid and value.endswith(Path(expected).name),
            'filename_full_path_suffix':valid and value.endswith(expected),
            'filename_length_delta':max(-512,min(512,len(value)-len(expected))) if valid else None,
            'filename_extra_prefix_single_a':valid and value=='a'+expected}
    result.update(single_deletion_diagnostic(value if valid else None,expected))
    return result


def verify_windows_path_entry(device,dialog,target,expected,diagnostics,*,focus_before=None):
    import ctypes
    from ctypes import wintypes
    receipt={'filename_checked':False,'filename_bounded':False,'filename_equals_expected_target':False,
             'foreground_layout':windows_foreground_layout(),
             'selected_edit_label':classify_windows_edit_label(target.element_info.name),
             'focus_before_write':focus_before,
             'focus_after_write':windows_path_focus(device,dialog,target)}
    if diagnostics is not None:
        entries=diagnostics.setdefault('windows_path_entry',[])
        if len(entries)<8:entries.append(receipt)
    require(len(expected)<=512,'Native SaveAs path entry mismatch')
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.IsChild.argtypes=[wintypes.HWND,wintypes.HWND];user.IsChild.restype=wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)];user.GetWindowThreadProcessId.restype=wintypes.DWORD
    handle=target.handle;pid=wintypes.DWORD();user.GetWindowThreadProcessId(handle,ctypes.byref(pid))
    require(bool(handle) and bool(user.IsChild(dialog,handle)) and pid.value in owned_pids(device),
            'Native SaveAs path entry mismatch')
    deadline=time.monotonic()+2
    while True:
        value,bounded=windows_read_control_text(handle)
        receipt.update(path_entry_comparison(value,bounded,expected))
        if receipt['filename_equals_expected_target']:return
        if time.monotonic()>=deadline:break
        time.sleep(.05)  # Read-only input-delivery wait; never type again.
    require(False,'Native SaveAs path entry mismatch')


def classify_windows_modal_text(texts):
    """Return fixed categories only; synthetic paths and system text stay in RAM."""
    if len(texts)>8 or any(not isinstance(t,str) or len(t)>512 for t in texts):return 'other'
    text=' '.join(texts).lower()
    if any(p in text for p in ('file name is not valid','filename is not valid','invalid file name','not a valid file name')):return 'invalid_name'
    if any(p in text for p in ('path does not exist','path not found','cannot find the path','could not find the path','cannot find this file')):return 'path_missing'
    if any(p in text for p in ('access is denied','permission denied','do not have permission',"don't have permission")):return 'permission_denied'
    if 'already exists' in text and any(p in text for p in ('replace','overwrite')):return 'overwrite_confirmation'
    return 'other'


def windows_owned_modal_classification(device):
    import ctypes
    from ctypes import wintypes
    from youtube_player_native import native_owner
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.GetWindow.argtypes=[wintypes.HWND,wintypes.UINT];user.GetWindow.restype=wintypes.HWND
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)];user.GetWindowThreadProcessId.restype=wintypes.DWORD
    user.IsWindowVisible.argtypes=[wintypes.HWND];user.IsWindowVisible.restype=wintypes.BOOL
    user.GetClassNameW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int];user.GetClassNameW.restype=ctypes.c_int
    root=native_owner(device).handle;owned=owned_pids(device);handles,complete=windows_native_dialog_handles()
    result={'modals':[],'complete':complete}
    callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    user.EnumChildWindows.argtypes=[wintypes.HWND,callback_type,wintypes.LPARAM];user.EnumChildWindows.restype=wintypes.BOOL
    for handle in handles:
        pid=wintypes.DWORD();user.GetWindowThreadProcessId(handle,ctypes.byref(pid))
        if pid.value not in owned or not user.IsWindowVisible(handle):continue
        first=user.GetWindow(handle,4)
        if not first or user.GetWindow(first,4)!=root:continue
        texts=[];scanned=0;bounded=True
        @callback_type
        def collect(child,_):
            nonlocal scanned,bounded
            scanned+=1
            if scanned>32:bounded=False;return False
            name=ctypes.create_unicode_buffer(64);user.GetClassNameW(child,name,len(name))
            if name.value=='Static':
                if len(texts)>=8:bounded=False;return False
                text,ok=windows_read_control_text(child)
                if not ok or text is None:bounded=False;return False
                texts.append(text)
            return True
        user.EnumChildWindows(handle,collect,0)
        result['modals'].append({'kind':classify_windows_modal_text(texts) if bounded else 'other',
                                 'bounded':bounded,'text_controls':len(texts)})
    return result


def choose(device,dialog,path=None,*,replace=False,diagnostics=None):
    # A replacement confirmation is a distinct native modal. Do not send its
    # acceptance key before it exists or to the underlying file chooser.
    before_confirmation=dialogs(device) if replace else set()
    if sys.platform=='win32':
        from pywinauto import Desktop
        window=Desktop(backend='uia').window(handle=dialog);window.set_focus()
        if path is None:keys(device,'escape')
        else:
            edits=window.descendants(control_type='Edit')
            target=next((e for e in edits if e.element_info.automation_id=='1001'),None)
            require(target is not None,'Native SaveAs filename edit missing')
            target.click_input()
            windows_focus_ready(device,dialog,target)
            import pyautogui as gui
            # One human-paced chord and one write; the native guards still
            # reject any missed selection or queued input. No corrective input.
            gui.hotkey('ctrl','a',interval=.05)
            focus_before=windows_selection_ready(device,dialog,target,diagnostics)
            windows_unicode_write(device,dialog,target,str(path),diagnostics)
            verify_windows_path_entry(device,dialog,target,str(path),diagnostics,focus_before=focus_before)
            keys(device,'enter')
    else:
        env={**os.environ,'DISPLAY':device.display}
        subprocess.run(['xdotool','windowfocus','--sync',str(dialog)],env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
        if path is None:keys(device,'Escape')
        else:
            keys(device,'ctrl+l','ctrl+a')
            subprocess.run(['xdotool','type','--clearmodifiers','--delay','2','--',str(path)],env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
            keys(device,'Return')
            time.sleep(.4)
            if dialog in dialogs(device):
                if replace:
                    # GTK Name completion may consume Return. Dismiss that popup
                    # once, then prove the same owned chooser still owns input.
                    keys(device,'Escape')
                    require(dialog in dialogs(device),'Native completion dismissal closed SaveAs')
                keys(device,'alt+s')
    if replace:
        # Explicit physical confirmation is part of this synthetic user's choice;
        # backend must still refuse replacing any already-existing target.
        try:
            confirmations=wait_for(lambda:dialogs(device)-before_confirmation,
                                   'Native replacement confirmation did not appear',15)
        except Exception:
            if sys.platform!='win32' and diagnostics is not None:
                try:diagnostics['replacement_missing']=linux_modal_observation(device,dialog,dialog)
                except Exception:diagnostics['replacement_missing']={'observation_incomplete':True}
            raise
        require(len(confirmations)==1,'Native replacement confirmation ambiguous')
        confirmation=next(iter(confirmations))
        if sys.platform=='win32':
            Desktop(backend='uia').window(handle=confirmation).set_focus()
        else:
            subprocess.run(['xdotool','windowfocus','--sync',str(confirmation)],
                           env={**os.environ,'DISPLAY':device.display},check=True,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
        if sys.platform=='win32':
            buttons=[b for b in Desktop(backend='uia').window(handle=confirmation).descendants(control_type='Button') if b.window_text().replace('&','') in ('Yes','Replace')]
            require(len(buttons)==1,'Native replacement accept button ambiguous')
            buttons[0].click_input()
        else:
            # GTK's actual overwrite dialog exposes the _Replace mnemonic.
            if diagnostics is not None:
                try:diagnostics['replacement_before']=linux_modal_observation(device,dialog,confirmation)
                except Exception:diagnostics['replacement_before']={'observation_incomplete':True}
            keys(device,'alt+r')
            if diagnostics is not None:
                try:diagnostics['replacement_after']=linux_modal_observation(device,dialog,confirmation)
                except Exception:diagnostics['replacement_after']={'observation_incomplete':True}
    wait_for(lambda:dialog not in dialogs(device),'Native SaveAs did not close',15)


def states(client,tab):
    values=client.js('window.__downloadObserved') or []
    return [v['data']['state'] for v in values if v.get('super_id')==SUPER and v.get('data',{}).get('id')==tab and isinstance(v.get('data',{}).get('state'),dict)]


def terminal(client,tab,kind,timeout=65):
    def result():
        values=states(client,tab)
        for state in reversed(values):
            if state.get('done') or state.get('cancelled') or 'error' in state:
                require(state.get(kind) is True if kind!='error' else isinstance(state.get('error'),str),'Wrong native download terminal state')
                return state
    return wait_for(result,'Native download terminal missing',timeout)


def clear_states(client):client.js('window.__downloadObserved=[];true')


def ffprobe(args,output,*,audio_only=False):
    directory=Path(args.components).resolve();manifest=json.loads((directory/'components.json').read_text(encoding='utf-8'));record=manifest['components']['ffmpeg']
    for item in record['files']:
        relative=Path(item['filename']);require(not relative.is_absolute() and '..' not in relative.parts,'Component path invalid')
        path=directory/relative
        require(all(not ancestor.is_symlink() for ancestor in (path,*path.parents) if ancestor!=directory.parent),'Component symlink')
        require(type(item['bytes']) is int and 0<item['bytes']<=256*1024*1024,'Component byte bound')
        require(not path.is_symlink() and path.is_file() and path.stat().st_size==item['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest()==item['sha256'],'Component hash changed')
    binary=directory/record['ffprobe_filename']
    env={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP') if k in os.environ}
    env['PATH' if sys.platform=='win32' else 'LD_LIBRARY_PATH']=str(binary.parent if sys.platform=='win32' else directory/'ffmpeg'/'lib')
    result=subprocess.run([str(binary),'-v','error','-protocol_whitelist','file,pipe','-f','matroska','-show_entries','stream=codec_name,codec_type:format=duration','-of','json',str(output)],env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=15)
    require(result.returncode==0 and len(result.stdout)+len(result.stderr)<=65536,'Native ffprobe failed')
    data=json.loads(result.stdout);require(sorted((s['codec_type'],s['codec_name']) for s in data['streams'])==([('audio','opus')] if audio_only else [('audio','opus'),('video','vp9')]),'Output stream mismatch')
    duration=float(data['format']['duration']);require(math.isfinite(duration) and 118<=duration<=122,'Output duration mismatch')
    return {'streams':1 if audio_only else 2,'vp9':not audio_only,'opus':True,'duration':round(duration,3),'actual_ffprobe':True}


def clean_output(directory):
    return not any(p.name.startswith('.nexusbro-download-') or p.name.endswith('.part') for p in directory.iterdir())


# The controlled fixture in cef_youtube.rs declares these validated
# extractor headers; the native reqwest downloader applies them to every
# ranged request (youtube_light_download.rs), so since 5c81aea its requests
# CARRY this User-Agent instead of none. Chromium media fetches may carry
# the same UA (playback transport override) but always send Fetch Metadata
# headers, which reqwest never does - that is the discriminator now.
FIXTURE_DOWNLOADER_UA='NexusBro-Playback-Fixture/1'


def native_downloader_request(get_header):
    """True only for the fixture's native downloader: no Chromium Fetch
    Metadata marker and either no User-Agent at all or exactly the
    validated fixture UA. The witness is not weakened: any Chromium marker
    or foreign UA keeps the request excluded."""
    ua=get_header('User-Agent')
    return (not ua or ua==FIXTURE_DOWNLOADER_UA) and not get_header('Sec-Fetch-Dest')


def run(args):
    require(os.environ.get('GITHUB_ACTIONS')=='true','Disposable GHA runner required')
    out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False)
    root=Path(tempfile.mkdtemp(prefix='nb-player-'));device=fixture=trust=None
    report={'schema':1,'completed':False,'stage':'setup','checks':[],'extractor_acceptance':False}
    names=('NEXUSBRO_TEST_YOUTUBE_DNS_GUARD','NEXUSBRO_TEST_YOUTUBE_DOWNLOAD_CA','NEXUSBRO_TEST_YOUTUBE_DOWNLOAD_CA_SHA256');old={k:os.environ.get(k) for k in names}
    code=1
    try:
        thumb=certificates(root/'tls');trust=Trust(root,root/'tls'/'ca.crt',thumb);trust.install()
        fixture=Fixture(root/'tls'/'server.crt',root/'tls'/'server.key',Path(args.video_webm),Path(args.audio_webm))
        # Instrument this owned HTTP fixture, not production code: distinguish
        # the fixture's native downloader (validated fixture UA or none, never
        # Fetch Metadata) from Chromium's media requests (always Sec-Fetch-*).
        native=[];origin=fixture.servers[0].RequestHandlerClass;original=origin.do_GET
        def instrument(handler):
            is_native=native_downloader_request(handler.headers.get)
            if is_native:
                track=urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query).get('track',[''])[0]
                with fixture.lock:native.append({'lane':getattr(handler,'connection_lane','Direct'),'ranged':bool(handler.headers.get('Range')),'track':track if track in ('video','audio') else 'unknown'})
            writer=handler.wfile
            class PacedWriter:
                # This owned HTTP origin paces genuine response bytes so at
                # least one nonzero native worker progress sample is observable.
                def write(self,data):
                    if is_native and len(data)>65536:
                        writer.write(data[:65536]);writer.flush()
                        fixture.closing.wait(.6)
                        writer.write(data[65536:]);return len(data)
                    return writer.write(data)
                def __getattr__(self,name):return getattr(writer,name)
            handler.wfile=PacedWriter()
            try:return original(handler)
            finally:handler.wfile=writer
        origin.do_GET=instrument
        report['tls_preflight']=tls_proxy_preflight(fixture.proxies['A'],'fixture.googlevideo.com',443,root/'tls'/'ca.crt',root/'tls'/'server.crt')
        os.environ[names[0]]='1';os.environ[names[1]]=str(root/'tls'/'ca.crt');os.environ[names[2]]=hashlib.sha256((root/'tls'/'ca.crt').read_bytes()).hexdigest()
        exe,cef=Path(args.exe).resolve(),Path(args.cef).resolve();device=WindowsDevice(root/'device',exe,cef) if sys.platform=='win32' else Device('download',root/'device',exe,cef)
        item=super_record(SUPER,'Download fixture','about:blank',proxy='http://127.0.0.1:'+str(fixture.proxies['A']))
        folder=device.data/'profili'/SUPER;folder.mkdir(parents=True)
        (folder/'obychnye.json').write_text(json.dumps({'vkladki':[{'id':1,'adres':'about:blank','zagolovok':'Fixture','otlozhena':True}],'aktivnaya':1,'sleduyushchaya':2}))
        for filename in ('vkladki.json','sohranennye.json'):(device.data/filename).write_text(json.dumps([item]))
        (device.data/'nastrojki.json').write_text(json.dumps({'avtoobnovleniya':False,'apparatnoe_uskorenie':False}))
        client=device.start();foreground(device)
        client.js('window.__playerObserved=[];window.__downloadObserved=[];window.__downloadTrace=[];window.__downloadReady=false;const h=window.__TAURI_INTERNALS__.transformCallback(e=>{const t=e.payload?.data?.tip;if(t==="youtube-state")window.__playerObserved.push(e.payload);if(t==="youtube-download-state")window.__downloadObserved.push(e.payload);if(t==="youtube-download-trace"){window.__downloadTrace.push(e.payload);if(window.__downloadTrace.length>64)window.__downloadTrace.shift()}});window.__TAURI_INTERNALS__.invoke("plugin:event|listen",{event:"stranica-ui",target:{kind:"Window",label:"main"},handler:h}).then(()=>window.__downloadReady=true);true')
        js_wait(client,'window.__downloadReady','Native event listener missing')
        switch_super(client,SUPER)
        # A saved about:blank tab is deferred until the visible Open action.
        # Exercise that native UI action before waiting for a real CEF browser.
        if client.js('!!document.querySelector(".pusto button")'):
            click_control(client,'.pusto button',20)
        session=wait_for(lambda:rows(client,SUPER) if any(t.get('browser_id',0)>0 and not t.get('zagruzka') for t in rows(client,SUPER)['vkladki']) else None,'Native browser missing',40);tab=session['aktivnaya']
        call(client,'obychnaya_komanda',id=SUPER,komanda={'deystvie':'youtube_fixture','id':tab})
        wait_for(lambda:(lambda s:s if s.get('configured') and not s.get('disposed') else None)(observe(client,SUPER,tab,admitting=True)),'Native player not configured',30)
        output=root/'downloads';output.mkdir();diagnostics={};report['player_diagnostics']=diagnostics
        report['stage']='save-dialog-cancel';clear_states(client);dialog=start_chooser(client,device,diagnostics);choose(device,dialog,diagnostics=diagnostics)
        terminal(client,tab,'cancelled',20)
        require(not list(output.iterdir()),'Save cancel created output')
        report['checks'].append({'name':'physical-save-cancel','no_output':True})
        report['stage']='download-success';clear_states(client);dialog=start_chooser(client,device,diagnostics);target=output/'complete.webm';choose(device,dialog,target,diagnostics=diagnostics)
        done=terminal(client,tab,'done');require(target.is_file() and target.stat().st_size==done.get('bytes'),'Native completed file missing')
        require(any(isinstance(s.get('progress'),dict) and s['progress'].get('phase') in ('downloading','muxing','verifying','publishing') and type(s['progress'].get('bytes')) is int and s['progress']['bytes']>0 for s in states(client,tab)),'Actual nonzero worker progress missing')
        require(native and all(r['lane']=='A' and r['ranged'] for r in native),'Native download route witness missing')
        report['checks'].append(dict(name='actual-dual-stream-download',**ffprobe(args,target),native_route_requests=len(native)))
        report['stage']='audio-only-download';clear_states(client)
        with fixture.lock:audio_start=len(native)
        audio_target=output/'audio-only.webm';dialog=start_chooser(client,device,diagnostics,audio=True);choose(device,dialog,audio_target,diagnostics=diagnostics)
        audio_done=terminal(client,tab,'done')
        require(audio_target.is_file() and audio_target.stat().st_size==audio_done.get('bytes'),'Native audio file missing')
        with fixture.lock:audio_requests=list(native[audio_start:])
        require(audio_requests and all(r['lane']=='A' and r['ranged'] and r['track']=='audio' for r in audio_requests),'Audio-only native route witness missing')
        report['checks'].append(dict(name='actual-audio-only-download',**ffprobe(args,audio_target,audio_only=True),native_route_requests=len(audio_requests)))
        for attempt in range(2):
            report['stage']='cancel-'+str(attempt);clear_states(client)
            policy=fixture.stall_policy('A','video');policy['gate'].clear()
            dialog=start_chooser(client,device,diagnostics);cancelled=output/('cancel-'+str(attempt)+'.webm');choose(device,dialog,cancelled,diagnostics=diagnostics)
            wait_for(lambda:any(isinstance(s.get('progress'),dict) for s in states(client,tab)),'Native cancellation progress missing',15)
            physical(client,device,'play',diagnostics);backtabs(busy=True)
            focus_download(client,device,tab,9,diagnostics);keys(device,'space')
            terminal(client,tab,'cancelled',20);fixture.retire_stall('A','video',policy)
            require(not cancelled.exists() and clean_output(output),'Cancellation left files')
            report['checks'].append({'name':'physical-cancel-'+str(attempt),'bounded_terminal':True,'no_output':True})
        report['stage']='no-overwrite';immutable=output/'existing.webm';immutable.write_bytes(b'owned immutable fixture');before=immutable.read_bytes();clear_states(client)
        dialog=start_chooser(client,device,diagnostics);choose(device,dialog,immutable,replace=True,diagnostics=diagnostics);refused=terminal(client,tab,'error',20)
        require(refused.get('error')=='Файл назначения уже существует','Overwrite refusal not specific')
        require(immutable.read_bytes()==before and clean_output(output),'Existing target changed')
        report['checks'].append({'name':'no-overwrite','unchanged':True})
        report['stage']='route-error';direct_before=fixture.direct;fixture.fail_proxies();clear_states(client)
        failed=output/'failed.webm';dialog=start_chooser(client,device,diagnostics);choose(device,dialog,failed,diagnostics=diagnostics);terminal(client,tab,'error',60)
        require(not failed.exists() and clean_output(output),'Failed download left files')
        require(fixture.direct==direct_before==0,'Native download attempted a direct route fallback')
        report['checks'].append({'name':'bounded-route-error','no_output':True,'direct_connections':fixture.direct})
        owned=[psutil.Process(pid) for pid in owned_pids(device)]
        device.stop_app()
        wait_for(lambda:all(not process.is_running() for process in owned),'Owned processes remain',15)
        require(clean_output(output),'Temporary leftovers after owned exit')
        report['completed']=True;report['stage']='complete';code=0
    except Exception as error:
        if device is not None and sys.platform!='win32':
            capture_owned_linux_dialog(device,out,report)
        report['failure_class']=type(error).__name__
        report['failure_code']={
            'Native replacement confirmation did not appear':'replacement_confirmation_missing',
            'Native replacement confirmation ambiguous':'replacement_confirmation_ambiguous',
            'Native replacement accept button ambiguous':'replacement_accept_ambiguous',
            'Native SaveAs did not close':'save_dialog_did_not_close',
            'Native SaveAs did not appear':'save_dialog_did_not_appear',
            'Native SaveAs ambiguous':'save_dialog_ambiguous',
            'Native SaveAs path entry mismatch':'path_entry_mismatch',
            'Native Unicode input insertion incomplete':'unicode_input_incomplete',
            'Native Unicode input modifiers not released':'unicode_modifiers_held',
            'Native Unicode input ABI invalid':'unicode_input_abi',
            'Native Unicode input text invalid':'unicode_input_text',
            'Native SaveAs filename focus not ready':'filename_focus_not_ready',
            'Native SaveAs filename selection not ready':'filename_selection_not_ready',
            'Native completion dismissal closed SaveAs':'completion_closed_save_dialog',
        }.get(str(error),'unclassified')
        if device is not None and 'client' in locals() and 'tab' in locals():
            try:
                trace=client.js('window.__downloadTrace??[]') or []
                stages={'marker_observed','marker_admitted','request_received','request_admitted','parent_received','parent_admitted','dialog_dispatch','dialog_returned','target_received','worker_started'}
                reasons={'none','media_not_admitted','not_selected','locked_or_closing','route_missing','format_unsupported','job_limit','invalid_request','current_engine_mismatch','selected_session_mismatch','owner_missing','cancelled','picked','channel_missing','channel_sent','random_unavailable','state_unavailable','worker_spawn_failed'}
                report['download_pipeline']=[{'stage':event['data']['stage'],'reason':event['data']['reason']} for event in trace[-32:] if isinstance(event,dict) and event.get('super_id')==SUPER and isinstance(event.get('data'),dict) and event['data'].get('id')==tab and event['data'].get('stage') in stages and event['data'].get('reason') in reasons]
                recent=states(client,tab)[-8:]
                report['native_download_receipts']=[{name:state.get(name) is True for name in ('cancelled','done','choosing')}|{'has_error':bool(state.get('error')),'has_progress':isinstance(state.get('progress'),dict)} for state in recent]
                if sys.platform=='win32':
                    import ctypes
                    from ctypes import wintypes
                    from pywinauto import Desktop
                    from youtube_player_native import native_owner
                    root_handle=native_owner(device).handle;owned=owned_pids(device)
                    user=ctypes.WinDLL('user32',use_last_error=True)
                    user.GetWindow.argtypes=[wintypes.HWND,wintypes.UINT];user.GetWindow.restype=wintypes.HWND
                    counts={'owned_process':0,'owned_window_chain':0,'other':0}
                    for window in Desktop(backend='uia').windows():
                        if window.class_name()!='#32770' or not window.is_visible():continue
                        cursor=window.handle;seen=set();owner_match=False
                        for depth in range(8):
                            if not cursor or cursor in seen:break
                            if cursor==root_handle:owner_match=True;break
                            seen.add(cursor);cursor=user.GetWindow(cursor,4)
                        counts['owned_process' if window.process_id() in owned else 'owned_window_chain' if owner_match else 'other']+=1
                    report['native_dialog_counts']=counts
                    report['windows_dialog_observation_after_failure']=windows_dialog_observation(device,inspect_default=report.get('stage')=='save-dialog-cancel')
                    report['windows_owned_modal_classification']=windows_owned_modal_classification(device)
            except Exception:
                report['native_download_diagnostic_unavailable']=True
        trace=error.__traceback__
        while trace:
            if Path(trace.tb_frame.f_code.co_filename).name==Path(__file__).name:
                report['failure_location']={'function':trace.tb_frame.f_code.co_name,'line':trace.tb_lineno}
            trace=trace.tb_next
    finally:
        cleanup=True
        for obj in (device,fixture,trust):
            if obj:
                try:obj.close()
                except Exception:cleanup=False
        for name,value in old.items():
            if value is None:os.environ.pop(name,None)
            else:os.environ[name]=value
        try:shutil.rmtree(root)
        except OSError:cleanup=False
        report['cleanup_completed']=cleanup
        if not cleanup:code=1;report['completed']=False
        (out/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    return code


def self_test():
    import inspect
    inspect.signature(Fixture).bind(Path("cert"),Path("key"),Path("video"),Path("audio"))
    def headers(values):
        lowered={k.lower():v for k,v in values.items()}
        return lambda name:lowered.get(name.lower())
    require(native_downloader_request(headers({})),'UA-less native downloader rejected')
    require(native_downloader_request(headers({'User-Agent':FIXTURE_DOWNLOADER_UA})),'Fixture-UA native downloader rejected')
    require(native_downloader_request(headers({'user-agent':FIXTURE_DOWNLOADER_UA,'Range':'bytes=0-1'})),'Ranged fixture downloader rejected')
    require(not native_downloader_request(headers({'User-Agent':FIXTURE_DOWNLOADER_UA,'Sec-Fetch-Dest':'video'})),'Chromium media fetch with fixture UA misclassified')
    require(not native_downloader_request(headers({'User-Agent':'Mozilla/5.0 (Windows NT 10.0) Chrome/156'})),'Chromium UA misclassified')
    require(not native_downloader_request(headers({'Sec-Fetch-Dest':'audio'})),'UA-less Chromium fetch misclassified')
    require(not native_downloader_request(headers({'User-Agent':'curl/8.0'})),'Foreign UA misclassified')
    require(backtabs()==3 and backtabs(audio=True)==2 and backtabs(busy=True)==2,'Shipped physical focus sequence mismatch')
    require(full_native_selection('file.webm',True,0,9),'Full native selection rejected')
    require(full_native_selection('a😀',True,0,3),'UTF16 selection length mismatch')
    require(not full_native_selection('a😀',True,0,2),'Partial UTF16 selection accepted')
    require(not full_native_selection('file.webm',True,1,9),'Partial initial selection accepted')
    require(not full_native_selection('file.webm',False,0,9),'Unknown initial value accepted')
    comparison=path_entry_comparison('Example.webm',True,'Example.webm')
    require(comparison['filename_equals_expected_target'] and comparison['filename_basename_suffix'],'Exact path diagnostic mismatch')
    comparison=path_entry_comparison('example.webm',True,'Example.webm')
    require(not comparison['filename_equals_expected_target'] and comparison['filename_casefold_equal'],'Casefold diagnostic mismatch')
    import ctypes
    for bits,size in ((32,28),(64,40)):
        Input,events=unicode_input_events('a😀',bits)
        require(ctypes.sizeof(Input)==size and len(events)==6,'Unicode input ABI/pair mismatch')
        require([e.payload.keyboard.scan for e in events]==[97,97,0xd83d,0xd83d,0xde00,0xde00],'Unicode unit order mismatch')
        require([e.payload.keyboard.flags for e in events]==[4,6,4,6,4,6],'Unicode balanced flags mismatch')
        for inserted in (0,len(events)-1,len(events)):
            calls=[];receipt={}
            def send(count,array,input_size):calls.append(count);return inserted
            failed=False
            try:insert_unicode_events_once(send,events,size,receipt)
            except Exception:failed=True
            require(len(calls)==1 and failed==(inserted!=len(events)),'Unicode partial insertion resent or accepted')
    require(single_deletion_diagnostic('ac','abc')['single_deletion_index']==1,'Single deletion index mismatch')
    require(single_deletion_diagnostic('ac','abc')['single_deletion_charclass']=='ascii_letter','Deletion class mismatch')
    require(single_deletion_diagnostic('a','aa')['single_deletion_ambiguous'],'Repeated deletion ambiguity lost')
    prefixed=path_entry_comparison('aExample.webm',True,'Example.webm')
    require(prefixed['filename_full_path_suffix'] and prefixed['filename_length_delta']==1 and prefixed['filename_extra_prefix_single_a'],'Single queued-character diagnostic mismatch')
    require(not path_entry_comparison('aaExample.webm',True,'Example.webm')['filename_extra_prefix_single_a'],'Multiple prefix misclassified')
    require(path_entry_comparison('',True,'Example.webm')['filename_empty'],'Empty path diagnostic mismatch')
    require(not any(path_entry_comparison(None,False,'Example.webm').values()),'Unobserved path diagnostic accepted')
    for label,kind in [('File name:','file_name'),('Имя файла','file_name'),('Address','folder_address'),('Search','search'),('unknown','other'),('x'*81,'other')]:
        require(classify_windows_edit_label(label)==kind,'Edit label classification mismatch')
    for texts,kind in [(['The file name is not valid.'],'invalid_name'),
                       (['The path does not exist.'],'path_missing'),
                       (['Access is denied.'],'permission_denied'),
                       (['File already exists. Replace it?'],'overwrite_confirmation'),
                       (['unrecognized system text'],'other'),(['x'*513],'other')]:
        require(classify_windows_modal_text(texts)==kind,'Modal classification mismatch')
    class Client:
        def js(self,_):return [{'super_id':SUPER,'data':{'id':1,'state':{'done':True,'bytes':123}}}]
    require(terminal(Client(),1,'done')['bytes']==123,'Native receipt parsing mismatch')
    try:terminal(Client(),1,'cancelled')
    except Exception:pass
    else:raise AssertionError('wrong terminal accepted')
    with tempfile.TemporaryDirectory() as directory:
        path=Path(directory);require(clean_output(path),'Empty output not clean')
        (path/'.nexusbro-download-owned').mkdir();require(not clean_output(path),'Stage leftovers ignored')
    return {'self_test':True,'source_only':True,'native_execution':False}


if __name__=='__main__':
    if sys.argv[1:]==['--self-test']:
        print(json.dumps(self_test()));raise SystemExit(0)
    parser=argparse.ArgumentParser();parser.add_argument('--exe',required=True);parser.add_argument('--cef',required=True);parser.add_argument('--components',required=True);parser.add_argument('--video-webm',required=True);parser.add_argument('--audio-webm',required=True);parser.add_argument('--out',required=True)
    raise SystemExit(run(parser.parse_args()))
