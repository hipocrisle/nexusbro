#!/usr/bin/env python3
"""CI-only, real Alloy popup acceptance; no external login/payment endpoints.

The shell inspector performs ordinary navigation and reads state. It NEVER
opens a popup, dispatches DOM input, inspects CEF JS, or fabricates receipts.
A physical desktop click invokes window.open / document.write / form POST.
First inline popup JS and its real opener independently report to owned HTTP.
Actual adopted Chromium browser identities prove these are original native
popup pages, displayed as ordinary tabs by the owner's chosen UI policy.
No new OS window is permitted; opener, POST and first-script proof remain mandatory.
HTTP suffices for opener/POST/context semantics; TLS/certificate policy remains
covered by the existing independent native routes/security gates.
"""
import argparse
import http.cookies
import http.server
import json
import os
import pathlib
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse

import psutil
from security_native import Device, call, require, settings, super_record, wait_for
from tab_routes import WindowsDevice, rows, switch_super, painted_interaction_point
from route_socks_fixture import SocksFixture
from youtube_player_native import OwnedWindowManager, close_for_privacy, foreground

OWNER = 'popup-native'
COOKIE = 'nb_popup_fixture'
SCENARIOS = ('blank', 'reuse', 'post', 'payment', 'cross', 'offline')
SNAPSHOT = ('({zone:Intl.DateTimeFormat().resolvedOptions().timeZone,'
            'offset:new Date("2026-12-01T12:00:00Z").getTimezoneOffset(),'
            'width:innerWidth,height:innerHeight,opener:!!opener})')


class Fixture:
    def __init__(self, system_timezone=False):
        self.system_timezone=system_timezone
        self.lock = threading.RLock()
        self.tokens = {}
        self.peers = {}
        self.events = []
        self.cases = {}
        fixture = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *_):
                pass

            def do_GET(self):
                self.serve(False)

            def do_POST(self):
                self.serve(True)

            def serve(self, post):
                parsed = urllib.parse.urlsplit(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                nonce = query.get('case', [''])[0]
                with fixture.lock:
                    case = fixture.cases.get(nonce)
                if case is None:
                    self.send_error(404)
                    return
                lane = fixture.lane(self.client_address[1])
                host = self.headers.get('Host', '').split(':')[0]
                if host not in ('127.0.0.1', 'localhost'):
                    self.send_error(400)
                    return
                length = int(self.headers.get('Content-Length', '0'))
                if length > 16384:
                    self.send_error(413)
                    return
                body = self.rfile.read(length) if length else b''
                jar = http.cookies.SimpleCookie()
                jar.load(self.headers.get('Cookie', ''))
                cookie = jar[COOKIE].value if COOKIE in jar else None
                if parsed.path == '/receipt' and post:
                    try:
                        observation = json.loads(body)
                    except (ValueError, UnicodeDecodeError):
                        self.send_error(400)
                        return
                    if not isinstance(observation, dict) or observation.get('case') != nonce:
                        self.send_error(400)
                        return
                    with fixture.lock:
                        fixture.events.append({'case': nonce, 'kind': observation.get('kind'),
                                               'lane': lane, 'cookie': cookie, 'value': observation,
                                               'host': host})
                    self.reply(b'{}', 'application/json')
                    return
                if parsed.path == '/popup':
                    fields = urllib.parse.parse_qs(body.decode('ascii')) if post else {}
                    with fixture.lock:
                        fixture.events.append({'case': nonce, 'kind': 'request', 'lane': lane,
                                               'cookie': cookie, 'host': host,
                                               'post_valid': post and fields == {'proof': [case['post']]}})
                    self.reply(fixture.popup(nonce).encode(), 'text/html')
                    return
                if parsed.path == '/parent' and not post:
                    marker = cookie or secrets.token_hex(16)
                    with fixture.lock:
                        fixture.events.append({'case': nonce, 'kind': 'parent', 'lane': lane,
                                               'cookie': marker, 'host': host})
                    self.reply(fixture.parent(nonce).encode(), 'text/html',
                               COOKIE + '=' + marker + '; Path=/; SameSite=Lax')
                    return
                self.send_error(404)

            def reply(self, body, mime, cookie=None):
                self.send_response(200)
                self.send_header('Content-Type', mime + '; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                if cookie:
                    self.send_header('Set-Cookie', cookie)
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.ports = (self.port,)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def lane(self, peer):
        with self.lock:
            entry = self.peers.get(peer)
            # SocksFixture registers (label, token); the token remains private.
            if isinstance(entry, tuple):
                return entry[0]
            return entry or 'Direct'

    def new(self, scenario):
        require(scenario in SCENARIOS, 'Unknown owned popup fixture scenario')
        nonce = secrets.token_hex(16)
        with self.lock:
            self.cases[nonce] = {'scenario': scenario, 'post': secrets.token_hex(16),
                                 'color': tuple(30 + int(nonce[i:i + 2], 16) % 200 for i in (0, 2, 4))}
        return nonce

    def url(self, nonce, path='/parent', cross=False):
        return 'http://' + ('localhost' if cross else '127.0.0.1') + ':' + str(self.port) + path + '?case=' + nonce

    def popup(self, nonce):
        # SNAPSHOT MUST precede all other JS, including fetch/listener setup.
        receipt = self.url(nonce, '/receipt', cross=self.cases[nonce]['scenario'] == 'cross')
        script = ('const first=' + SNAPSHOT + ';const nonce=' + json.dumps(nonce) + ';'
                  'window.popupIdentity=nonce;fetch(' + json.dumps(receipt) + ',{method:"POST",headers:{"Content-Type":"application/json"},'
                  'body:JSON.stringify({case:nonce,kind:"child",first})});'
                  'if(opener)opener.postMessage({case:nonce,kind:"popup-first",first},'
                  + json.dumps('http://127.0.0.1:' + str(self.port)) + ');'
                  'addEventListener("message",e=>{if(e.source===opener&&e.data?.close===nonce){'
                  'fetch(' + json.dumps(receipt) + ',{method:"POST",headers:{"Content-Type":"application/json"},'
                  'body:JSON.stringify({case:nonce,kind:"closing",source_matches:true})}).then(()=>window.close());}});')
        return '<!doctype html><title>PopupNative:' + nonce + '</title><script>' + script + '</script><p>Owned popup fixture</p>'

    def parent(self, nonce):
        case = self.cases[nonce]
        scenario = case['scenario']
        child = self.popup(nonce)
        receipt = json.dumps(self.url(nonce, '/receipt'))
        form = ('const f=document.createElement("form");f.method="POST";f.target=name;f.action='
                + json.dumps(self.url(nonce, '/popup')) + ';'
                'const i=document.createElement("input");i.name="proof";i.value=' + json.dumps(case['post'])
                + ';f.append(i);document.body.append(f);f.submit();')
        if scenario == 'payment':
            action = ('opened=window.open("",name,features);original=opened;'
                      'report({kind:"opened",trusted:e.isTrusted,nonnull:!!opened});')
        elif scenario == 'post':
            # NO preliminary window.open: a new named form target exercises
            # Chromium's genuine popup POST creation, not an existing window's
            # later navigation. HTMLFormElement.submit has no WindowProxy result.
            action = 'trustedForm=e.isTrusted;' + form
        else:
            action = ('opened=window.open("",name,features);'
                      'report({kind:"opened",trusted:e.isTrusted,nonnull:!!opened});'
                      'if(!opened)return;original=opened;'
                      + ('opened.location=' + json.dumps(self.url(nonce, '/popup', cross=True)) + ';'
                         if scenario == 'cross' else
                         'opened.document.open();opened.document.write(' + json.dumps(child) + ');opened.document.close();'))
        # Same named WindowProxy is reused with exactly one additional trusted
        # click. The adopted row and native browser MUST remain unchanged in the driver.
        second = (form + 'report({kind:"payment_submitted",trusted:e.isTrusted,same:opened===original});'
                  if scenario == 'payment' else
                  'const again=window.open("",name,features);'
                  'report({kind:"reused",trusted:e.isTrusted,same:again===original,same_document:again?.popupIdentity===nonce,'
                  'original_closed:!!original?.closed,again_nonnull:!!again,again_closed:!!again?.closed,again_named:again?.name===name,original_named:original?.name===name});'
                  'opened=again;' if scenario == 'reuse' else
                  'opened.postMessage({close:nonce},"*");report({kind:"close_requested",trusted:e.isTrusted});')
        third = 'opened.postMessage({close:nonce},"*");report({kind:"close_requested",trusted:e.isTrusted});'
        script = ('const parentFirst=' + SNAPSHOT + ';const nonce=' + json.dumps(nonce) + ',name="nb-popup-"+nonce,features="popup,width=420,height=320,left=330,top=180";'
                  'let opened=null,original=null,clicks=0,trustedForm=false;'
                  'const report=value=>fetch(' + receipt + ',{method:"POST",headers:{"Content-Type":"application/json"},'
                  'body:JSON.stringify({case:nonce,...value})});'
                  'report({kind:"parent_first",first:parentFirst});'
                  'addEventListener("message",e=>{if(e.data?.case!==nonce||e.data.kind!=="popup-first")return;'
                  + ('if(!original){original=e.source;opened=e.source;report({kind:"opened",trusted:trustedForm,nonnull:!!opened,form_target:true});}'
                     if scenario == 'post' else '') +
                  'report({kind:"opener_message",source_matches:e.source===original,origin_matches:e.origin==='
                  + json.dumps('http://' + ('localhost' if scenario == 'cross' else '127.0.0.1') + ':' + str(self.port))
                  + ',first:e.data.first})});'
                  'document.querySelector("button").addEventListener("click",e=>{clicks++;'
                  'if(clicks===1){' + action + '}else if(clicks===2){' + second + '}else{' + third + '}});')
        # 200,160 in CEF content hits a large button, matching security_native's
        # established trusted physical content click (not a shell DOM button).
        return ('<!doctype html><title>PopupNativeParent</title><style>body{margin:0}button{position:absolute;'
                'left:40px;top:80px;width:340px;height:180px;background:rgb(' + ','.join(map(str, case['color'])) + ');border:0}</style><button>Owned popup action</button><script>'
                + script.replace('</script', '<\\/script') + '</script>')

    def seen(self, nonce, kind=None):
        with self.lock:
            return [e.copy() for e in self.events if e['case'] == nonce and (kind is None or e['kind'] == kind)]

    def witness(self, nonce, lane, cookie=None):
        def ready():
            children, messages, opened = (self.seen(nonce, kind) for kind in ('child', 'opener_message', 'opened'))
            return (children[-1], messages[-1], opened[-1]) if children and messages and opened else None
        child, message, opened = wait_for(ready, 'Actual popup first-script/opener witnesses missing', 20)
        require(opened['value'].get('trusted') is True and opened['value'].get('nonnull') is True,
                'Popup was not opened by real trusted input')
        require(message['value'].get('source_matches') is True and message['value'].get('origin_matches') is True,
                'Popup lost its actual original opener/WindowProxy/origin')
        for item in (child, message, opened):
            require(item['lane'] == lane, 'Popup/opener bypassed the selected real route')
        snap = child['value'].get('first', {})
        expected={'zone':'Asia/Almaty','offset':-300}
        if self.system_timezone:
            parent=wait_for(lambda:self.seen(nonce,'parent_first'),'Actual parent first-script timezone missing',10)[-1]['value'].get('first',{})
            require(isinstance(parent.get('zone'),str) and parent.get('zone') and isinstance(parent.get('offset'),int),'Parent first-script timezone malformed')
            expected=parent
        require(snap.get('zone') == expected['zone'] and snap.get('offset') == expected['offset'] and snap.get('opener') is True,
                'Popup first script lost selected timezone or opener')
        require(200 <= snap.get('width', 0) <= 1920 and 150 <= snap.get('height', 0) <= 1080,
                'Adopted native tab has no actual viewport')
        require(message['value'].get('first') == snap, 'Popup and opener received different first-script facts')
        if cookie is not None:
            require(child['cookie'] == cookie and message['cookie'] == cookie,
                    'Same-origin popup lost its actual cookie profile')
        return child

    def close(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=3)


WINDOW_FACT_FIELDS=('pid','x','y','width','height','style','exstyle','parent','root','root_owner','owner','class')


def safe_window_metadata(value):
    result={}
    for key in WINDOW_FACT_FIELDS:
        item=value.get(key)
        if key=='class' and isinstance(item,str):
            result[key]=''.join(c if c.isascii() and (c.isalnum() or c in '_-.:#') else '?' for c in item[:128])
        elif key!='class' and type(item) is int:
            require(-(1<<63)<=item<(1<<64),'Native window metadata integer bound exceeded')
            result[key]=item
    return result


def native_window_delta(baseline,current):
    require(len(baseline)<=128 and len(current)<=128,'Native window diagnostic count bound exceeded')
    added=set(current)-set(baseline);missing=set(baseline)-set(current)
    require(len(added)<=64 and len(missing)<=64,'Native window delta count bound exceeded')
    return {'baseline_count':len(baseline),'current_count':len(current),
            'added':[safe_window_metadata(current[key]) for key in sorted(added)],
            'missing':[safe_window_metadata(baseline[key]) for key in sorted(missing)]}


def require_no_new_native_windows(delta,message):
    # Top-level auxiliary windows may disappear (for example a native tooltip).
    # Every newly visible owned top-level window still rejects, regardless of class.
    require(not delta['added'],message)


def native_windows(device):
    """Enumerate ONLY visible top-level windows owned by launched descendants."""
    owned = {device.app.pid} | {p.pid for p in psutil.Process(device.app.pid).children(recursive=True)}
    require(len(owned) <= 128, 'Owned popup process family outside bounds')
    result = {}
    if sys.platform == 'win32':
        from pywinauto import Desktop
        for window in Desktop(backend='win32').windows():
            if window.process_id() not in owned or not window.is_visible():
                continue
            rect = window.rectangle()
            import ctypes
            from ctypes import wintypes
            user32=ctypes.WinDLL('user32',use_last_error=True)
            getlong=getattr(user32,'GetWindowLongPtrW',user32.GetWindowLongW)
            getlong.argtypes=[wintypes.HWND,ctypes.c_int];getlong.restype=ctypes.c_ssize_t
            user32.GetParent.argtypes=[wintypes.HWND];user32.GetParent.restype=wintypes.HWND
            user32.GetAncestor.argtypes=[wintypes.HWND,wintypes.UINT];user32.GetAncestor.restype=wintypes.HWND
            user32.GetWindow.argtypes=[wintypes.HWND,wintypes.UINT];user32.GetWindow.restype=wintypes.HWND
            user32.GetClassNameA.argtypes=[wintypes.HWND,ctypes.c_void_p,ctypes.c_int];user32.GetClassNameA.restype=ctypes.c_int
            buffer=ctypes.create_string_buffer(129)
            count=user32.GetClassNameA(window.handle,buffer,len(buffer))
            facts={'pid':window.process_id(),'x':rect.left,'y':rect.top,'width':rect.width(),'height':rect.height(),
                   'class':buffer.raw[:max(0,count)].decode('ascii',errors='replace'),
                   'style':int(getlong(window.handle,-16))&0xffffffff,'exstyle':int(getlong(window.handle,-20))&0xffffffff,
                   'parent':int(user32.GetParent(window.handle) or 0),'root':int(user32.GetAncestor(window.handle,2) or 0),
                   'root_owner':int(user32.GetAncestor(window.handle,3) or 0),'owner':int(user32.GetWindow(window.handle,4) or 0)}
            require(len(result)<128,'Native window count bound exceeded')
            result[str(window.handle)] = safe_window_metadata(facts)
    else:
        env = {**os.environ, 'DISPLAY': device.display}
        listing = subprocess.run(['xprop', '-root', '_NET_CLIENT_LIST'], env=env,
                                 capture_output=True, text=True, timeout=3, check=True)
        for xid in re.findall(r'0x[0-9a-fA-F]+', listing.stdout):
            pid = subprocess.run(['xdotool', 'getwindowpid', xid], env=env,
                                 capture_output=True, text=True, timeout=3)
            require(pid.returncode == 0 and pid.stdout.strip().isdigit(), 'Native popup PID lookup failed')
            if int(pid.stdout.strip()) not in owned:
                continue
            mapped = subprocess.run(['xwininfo', '-id', xid, '-stats'], env=env,
                                    capture_output=True, text=True, timeout=3, check=True)
            if not re.search(r'Map State:\s+IsViewable', mapped.stdout):
                continue
            geometry = subprocess.run(['xdotool', 'getwindowgeometry', '--shell', xid], env=env,
                                     capture_output=True, text=True, timeout=3, check=True)
            fields = dict(line.split('=', 1) for line in geometry.stdout.splitlines() if '=' in line)
            result[xid] = {'pid': int(pid.stdout.strip()), 'width': int(fields['WIDTH']), 'height': int(fields['HEIGHT'])}
    return result


def physical_action(device, color):
    call(device.client, 'pokazat_dvizhki', vidno=True)
    foreground(device)
    point = painted_interaction_point(device.client, offset=(200, 160), color=color)
    device.client.mouse(*point)


def ordinary_parent_ready(session,url,private,expected_id=None,expected_browser=None):
    if expected_id is not None and session['aktivnaya']!=expected_id:return None
    active=next((tab for tab in session['vkladki'] if tab['id']==session['aktivnaya']),None)
    if not active or active.get('browser_id',0)<=0 or active.get('otlozhena') or active.get('zagruzka'):return None
    if active.get('adres')!=url or active.get('zagolovok')!='PopupNativeParent' or bool(active.get('privatnaya'))!=private:return None
    if expected_browser is not None and active.get('browser_id')!=expected_browser:return None
    return active


def normal_parent_after_private_close(session, private_id, normal_id, browser_id):
    """Readonly barrier: commands are delivered once, then observe their result."""
    tabs=session['vkladki']
    if any(tab['id']==private_id for tab in tabs) or session['aktivnaya']!=normal_id:
        return None
    return next((tab for tab in tabs if tab['id']==normal_id and not tab.get('privatnaya')
                 and tab.get('browser_id')==browser_id),None)


def run(args):
    require(os.environ.get('GITHUB_ACTIONS') == 'true', 'Native popup acceptance requires disposable GitHub runner')
    out = pathlib.Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=False)
    report = {'schema': 1, 'completed': False, 'stage': 'setup', 'checks': [],
              'diagnostic_only':bool(args.system_timezone),'system_timezone':bool(args.system_timezone),
              'custom_timezone_acceptance':not args.system_timezone}
    fixture = socks = device = wm = None
    try:
        fixture = Fixture(system_timezone=args.system_timezone); socks = SocksFixture(fixture)
        exe, cef = pathlib.Path(args.exe).resolve(), pathlib.Path(args.cef).resolve()
        device = WindowsDevice(out / 'device', exe, cef) if sys.platform == 'win32' else Device('popup', out / 'device', exe, cef)
        first = fixture.new('blank')
        config = settings('temnaya', 'unused-popup'); config.update(memory_saver=False,
            vyhody=[{'id': 'popup-socks', 'nazvanie': 'Owned popup SOCKS', 'adres': socks.url, 'proxy_uzel': ''}])
        definition = dict(super_record(OWNER, 'Popup native', fixture.url(first)), timezone='' if args.system_timezone else 'Asia/Almaty')
        def write(path, value):
            path.parent.mkdir(parents=True, exist_ok=True); path.write_text(json.dumps(value), encoding='utf-8')
        write(device.data / 'nastrojki.json', config)
        write(device.data / 'vkladki.json', [definition]); write(device.data / 'sohranennye.json', [definition])
        write(device.data / 'profili' / OWNER / 'obychnye.json', {'vkladki': [
            {'id': 1, 'adres': definition['adres'], 'zagolovok': 'PopupNativeParent', 'route': {'kind': 'inherit'},
             'zakreplena': False, 'otlozhena': True, 'privatnaya': False}],
            'aktivnaya': 1, 'sleduyushchaya': 2, 'zakrytye': []})
        client = device.start()
        if sys.platform.startswith('linux'):
            wm = OwnedWindowManager(device, out / 'owned-wm'); device.player_wm = wm
        switch_super(client, OWNER)
        call(client, 'obychnaya_komanda', id=OWNER, komanda={'deystvie': 'vybrat', 'id': 1})
        def loaded(url, private=False, expected_id=None, expected_browser=None, message='Actual ordinary popup parent did not finish loading'):
            return wait_for(lambda:ordinary_parent_ready(rows(client,OWNER),url,private,expected_id,expected_browser),message,30)
        loaded(fixture.url(first),expected_id=1)
        if args.system_timezone:
            parent_first=wait_for(lambda:fixture.seen(first,'parent_first'),'Actual system timezone snapshot missing',10)[-1]['value']['first']
            report['actual_parent_timezone']={key:parent_first.get(key) for key in ('zone','offset')}
        def navigate(nonce, private=False):
            current = rows(client, OWNER)
            active = next(t for t in current['vkladki'] if t['id'] == current['aktivnaya'])
            if active.get('adres') != fixture.url(nonce):
                call(client, 'obychnaya_komanda', id=OWNER, komanda={'deystvie': 'pereyti', 'id': current['aktivnaya'], 'adres': fixture.url(nonce)})
            return loaded(fixture.url(nonce), private,expected_id=current['aktivnaya'])
        def assert_native_windows(baseline,message):
            current=native_windows(device)
            delta=native_window_delta(baseline,current)
            observations=report.setdefault('native_window_observations',[])
            observations.append({'stage':report['stage'],'no_new_owned_top_level':not delta['added'],**delta})
            if len(observations)>64:del observations[0]
            if delta['added']:
                report['native_window_failure_delta']=delta
                report['native_window_failure_stage']=report['stage']
            require_no_new_native_windows(delta,message)
        def adopted_tab(before, parent, baseline, *, title=None):
            old_ids = {t['id'] for t in before['vkladki']}
            def ready():
                current = rows(client, OWNER)
                added = [t for t in current['vkladki'] if t['id'] not in old_ids]
                require(len(added) <= 1, 'Popup created multiple adopted ordinary rows')
                if not added: return None
                tab = added[0]
                if tab.get('browser_id', 0) <= 0: return None
                if title is not None and (tab.get('zagruzka') or tab.get('zagolovok') != title): return None
                require(tab['browser_id'] != parent['browser_id'], 'Popup did not adopt an actual distinct Chromium browser')
                require(bool(tab.get('privatnaya')) == bool(parent.get('privatnaya'))
                        and tab.get('route', {'kind': 'inherit'}) == parent.get('route', {'kind': 'inherit'}),
                        'Adopted popup lost opener route/privacy')
                assert_native_windows(baseline,'Adopted popup unexpectedly created another OS window')
                return tab
            return wait_for(ready, 'Popup was not adopted as one actual native Chromium tab', 20)
        def select_parent(parent, nonce, private):
            # Select the SAME original browser. Never re-navigate: doing so
            # would destroy the original JS-held WindowProxy and falsify reuse.
            require(parent.get('browser_id',0)>0,'Original opener native Chromium browser identity missing')
            call(client, 'obychnaya_komanda', id=OWNER, komanda={'deystvie': 'vybrat', 'id': parent['id']})
            selected = loaded(fixture.url(nonce),private,expected_id=parent['id'],expected_browser=parent['browser_id'],message='Returning to opener replaced its original Chromium browser')
            require(selected['browser_id'] == parent['browser_id'], 'Returning to opener replaced its original Chromium browser')
        def same_child(child, before, baseline):
            current = rows(client, OWNER)
            require(len(current['vkladki']) == len(before['vkladki']) + 1, 'Named reuse created an extra native tab')
            actual = next((t for t in current['vkladki'] if t['id'] == child['id']), None)
            require(actual is not None and actual.get('browser_id') == child['browser_id'],
                    'Named reuse replaced the original adopted tab/browser identity')
            assert_native_windows(baseline,'Named reuse created another OS window')
        def scenario(kind, lane='Direct', private=False, nonce=None):
            nonce = nonce or fixture.new(kind)
            report['stage'] = kind + '-' + lane + ('-private' if private else '')
            parent = navigate(nonce, private)
            before = rows(client, OWNER); baseline = native_windows(device)
            cookie = wait_for(lambda: fixture.seen(nonce, 'parent'), 'Parent HTTP cookie witness missing')[-1]['cookie']
            physical_action(device, fixture.cases[nonce]['color'])
            child = adopted_tab(before, parent, baseline, title=None if kind == 'payment' else 'PopupNative:' + nonce)
            select_parent(parent, nonce, private)
            if kind == 'payment':
                # Blank preopened WindowProxy/native browser MUST survive the
                # later form target POST even though its UI is an ordinary tab.
                physical_action(device, fixture.cases[nonce]['color'])
                submitted = wait_for(lambda: fixture.seen(nonce, 'payment_submitted'), 'Trusted payment POST submission missing')[-1]
                require(submitted['value'].get('trusted') is True and submitted['value'].get('same') is True,
                        'Payment POST lost its preopened original WindowProxy')
                same_child(child, before, baseline)
                select_parent(parent, nonce, private)
            fixture.witness(nonce, lane, cookie if kind != 'cross' else None)
            if kind in ('post', 'payment'):
                request = wait_for(lambda: fixture.seen(nonce, 'request'), 'Actual popup POST request missing')[-1]
                require(request['post_valid'] and request['cookie'] == cookie and request['lane'] == lane,
                        'Popup form target lost POST body, route or cookie context')
            if kind == 'reuse':
                physical_action(device, fixture.cases[nonce]['color'])
                reused = wait_for(lambda: fixture.seen(nonce, 'reused'), 'Named WindowProxy reuse witness missing')[-1]
                facts = reused['value']
                require(facts.get('same') is True and facts.get('same_document') is True and facts.get('trusted') is True,
                        'Named popup did not reuse its actual original WindowProxy/document')
                require(facts.get('original_closed') is False and facts.get('again_closed') is False
                        and facts.get('again_nonnull') is True and facts.get('again_named') is True and facts.get('original_named') is True,
                        'Named popup reused a closed, unnamed or missing browsing context')
                same_child(child, before, baseline)
                select_parent(parent, nonce, private)
            same_child(child, before, baseline)
            physical_action(device, fixture.cases[nonce]['color'])
            closing = wait_for(lambda: fixture.seen(nonce, 'closing'), 'Original popup did not receive its close message from opener')[-1]
            require(closing['value'].get('source_matches') is True and closing['lane'] == lane,
                    'Popup close did not originate from its original opener and route')
            wait_for(lambda: all(t['id'] != child['id'] for t in rows(client, OWNER)['vkladki']),
                     'window.close did not remove the actual adopted Chromium tab', 15)
            closed = rows(client, OWNER)
            require(len(closed['vkladki']) == len(before['vkladki']) and closed['aktivnaya'] == parent['id'],
                    'Popup close changed ordinary tabs or their selection')
            assert_native_windows(baseline,'Closing adopted popup changed actual OS windows')
            report['checks'].append({'scenario': kind, 'lane': lane, 'private': private,
                                     'native_surface': 'adopted_native_tab', 'distinct_browser': True,
                                     'first_script_and_opener': True, 'new_os_windows': 0,
                                     'ordinary_tab_count_restored': True, 'closed_by_original_script': True})
            return cookie
        direct_cookie = scenario('blank', nonce=first)
        for kind in ('reuse', 'post', 'payment', 'cross'):
            scenario(kind)
        report['stage'] = 'route-setup'
        active = rows(client, OWNER)['aktivnaya']; old = next(t for t in rows(client, OWNER)['vkladki'] if t['id'] == active)
        route = {'kind': 'connection', 'id': 'popup-socks'}
        call(client, 'tab_route_set', id=OWNER, tabId=active, route=route, expectedGeneration=old.get('route_generation', 0))
        wait_for(lambda: next((t for t in rows(client, OWNER)['vkladki'] if t['id'] == active and t.get('route') == route and not t.get('route_pending')), None),
                 'Real per-tab SOCKS route did not apply', 30)
        route_cookie = scenario('blank', lane='Socks')
        require(route_cookie != direct_cookie, 'Separate route unexpectedly copied the direct profile cookie')
        normal_before_private=next(t for t in rows(client,OWNER)['vkladki'] if t['id']==active)
        require(normal_before_private.get('browser_id',0)>0,'Normal parent native browser identity missing before private case')
        private = fixture.new('blank')
        call(client, 'obychnaya_komanda', id=OWNER, komanda={'deystvie': 'novaya_privatnaya', 'adres': fixture.url(private)})
        loaded(fixture.url(private), True)
        # A new ordinary private tab initially inherits the Super route; apply
        # the same explicit SOCKS connection before testing its actual popup.
        priv = next(t for t in rows(client, OWNER)['vkladki'] if t['id'] == rows(client, OWNER)['aktivnaya'])
        call(client, 'tab_route_set', id=OWNER, tabId=priv['id'], route=route, expectedGeneration=priv.get('route_generation', 0))
        wait_for(lambda: next((t for t in rows(client, OWNER)['vkladki'] if t['id'] == priv['id'] and t.get('route') == route and not t.get('route_pending')), None), 'Private route did not apply', 30)
        private_cookie = scenario('blank', lane='Socks', private=True)
        require(private_cookie not in (direct_cookie, route_cookie), 'Private popup leaked an existing normal profile cookie')
        call(client, 'obychnaya_komanda', id=OWNER, komanda={'deystvie': 'zakryt', 'id': priv['id']})
        call(client, 'obychnaya_komanda', id=OWNER, komanda={'deystvie': 'vybrat', 'id': active})
        report['stage']='restore-normal-parent-after-private-close'
        wait_for(lambda:normal_parent_after_private_close(rows(client,OWNER),priv['id'],active,normal_before_private['browser_id']),
                 'Private close and original normal parent selection did not settle',20)
        report['stage']='offline-parent-navigation'
        offline = fixture.new('offline'); offline_parent = navigate(offline)
        baseline = native_windows(device); before = rows(client, OWNER)
        socks.close(); socks = None
        report['stage'] = 'socks-unavailable-no-direct-fallback'
        physical_action(device, fixture.cases[offline]['color'])
        offline_child = adopted_tab(before, offline_parent, baseline)
        # Bounded negative network witness; no opener/child fetch may escape the
        # now unavailable proxy. This is not a hidden command retry.
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            require(not fixture.seen(offline, 'child') and not fixture.seen(offline, 'opened'),
                    'Popup fell back to direct when the configured SOCKS path was unavailable')
            same_child(offline_child, before, baseline)
            time.sleep(.1)
        report['checks'].append({'unavailable_proxy_no_direct_fallback': True, 'observation_seconds': 3,
                                 'native_tab_still_owned': any(t['id'] == offline_child['id'] and t.get('browser_id') == offline_child['browser_id'] for t in rows(client, OWNER)['vkladki']),
                                 'new_os_windows': 0})
        # Normal application close must close the still-open popup and reap
        # actual descendants; fixture cleanup/kill is never acceptance proof.
        close_for_privacy(client, device, report)
        report['completed'] = True
        return 0
    except Exception as error:
        report['failure'] = {'type': type(error).__name__, 'message': str(error) if isinstance(error, AssertionError) else 'Owned popup harness exception'}
        import traceback
        report['failure']['frames'] = [{'file': pathlib.Path(frame.filename).name, 'line': frame.lineno, 'function': frame.name} for frame in traceback.extract_tb(error.__traceback__)[-12:]]
        return 1
    finally:
        # Only own fixture facts: never cookies, tokens, POST bodies or URLs.
        if fixture:
            with fixture.lock:
                report['first_script_facts'] = [
                    {'scenario': fixture.cases.get(event.get('case'), {}).get('scenario'),
                     'lane': event.get('lane'),
                     'first': {key: event.get('value', {}).get('first', {}).get(key)
                               for key in ('zone', 'offset', 'opener', 'width', 'height')}}
                    for event in fixture.events if event.get('kind') == 'child'][-32:]
        if fixture:
            with fixture.lock:
                report['window_proxy_facts'] = [
                    {'scenario': fixture.cases.get(event.get('case'), {}).get('scenario'),
                     'kind': event.get('kind'),
                     'value': {key: event.get('value', {}).get(key)
                               for key in ('trusted', 'nonnull', 'same', 'same_document', 'source_matches', 'origin_matches', 'original_closed', 'again_nonnull', 'again_closed', 'again_named', 'original_named')}}
                    for event in fixture.events
                    if event.get('kind') in ('opened', 'reused', 'payment_submitted', 'opener_message', 'closing')][-40:]
        if device:
            report['native_lifecycle'] = [
                {'profile': log.parent.name,
                 'lines': [line[:512] for line in log.read_text(errors='replace').splitlines()
                           if line.startswith(('NEXUSBRO_POPUP', 'NEXUSBRO_TIMEZONE', 'NEXUSBRO_MEMORY_BOOTSTRAP', 'cef: initialize'))][-160:]}
                for log in device.data.rglob('cef.log')][:16]
        (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        if device: device.close()
        if wm: wm.close()
        if socks: socks.close()
        if fixture: fixture.close()


def fixture_http_probe(fixture):
    """Real loopback protocol probe, explicitly NOT a native/browser result."""
    import http.client
    import socket
    import urllib.request
    socks = SocksFixture(fixture)
    connection = None
    try:
        nonce = fixture.new('post')
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(fixture.url(nonce), timeout=3) as reply:
            require(reply.status == 200, 'Own direct HTTP fixture failed')
        require(fixture.seen(nonce, 'parent')[-1]['lane'] == 'Direct', 'Direct fixture lane mislabeled')
        target = urllib.parse.urlsplit(socks.url)
        connection = socket.create_connection(('127.0.0.1', socks.port), timeout=3)
        def read(count):
            value = b''
            while len(value) < count:
                chunk = connection.recv(count - len(value))
                require(bool(chunk), 'Own SOCKS fixture handshake ended early')
                value += chunk
            return value
        connection.sendall(bytes([5, 1, 2])); require(read(2) == bytes([5, 2]), 'Own SOCKS auth negotiation failed')
        user, password = target.username.encode(), target.password.encode()
        connection.sendall(bytes([1, len(user)]) + user + bytes([len(password)]) + password)
        require(read(2) == bytes([1, 0]), 'Own SOCKS authentication failed')
        host = b'127.0.0.1'
        connection.sendall(bytes([5, 1, 0, 3, len(host)]) + host + fixture.port.to_bytes(2, 'big'))
        require(read(10)[:2] == bytes([5, 0]), 'Own SOCKS allowlisted CONNECT failed')
        body = urllib.parse.urlencode({'proof': fixture.cases[nonce]['post']}).encode()
        connection.sendall(('POST /popup?case=' + nonce + ' HTTP/1.1\r\nHost: 127.0.0.1:' + str(fixture.port)
                            + '\r\nContent-Type: application/x-www-form-urlencoded\r\nContent-Length: ' + str(len(body))
                            + '\r\nConnection: close\r\n\r\n').encode() + body)
        response = http.client.HTTPResponse(connection); response.begin()
        require(response.status == 200, 'Own HTTP POST over SOCKS failed'); response.read()
        request = fixture.seen(nonce, 'request')[-1]
        require(request['post_valid'] and request['lane'] == 'Socks', 'Own fixture lost real POST body/SOCKS lane')
    finally:
        if connection: connection.close()
        socks.close()


def self_test():
    delta=native_window_delta({'1':{'pid':1,'width':100,'class':'Old','title':'MUST_NOT_LOG'}},
                              {'2':{'pid':2,'width':300,'style':0x80000000,'class':'Chrome_WidgetWin_0','url':'MUST_NOT_LOG'}})
    require(delta['added']==[{'pid':2,'width':300,'style':0x80000000,'class':'Chrome_WidgetWin_0'}] and delta['missing']==[{'pid':1,'width':100,'class':'Old'}],'Native window delta leaked unapproved metadata')
    require(len(safe_window_metadata({'class':'x'*200})['class'])==128,'Native class diagnostic bound missing')
    missing_only=native_window_delta({'main':{'class':'Main','width':1000},'tooltip':{'class':'Chrome_WidgetWin_1','width':86,'height':25}}, {'main':{'class':'Main','width':1000}})
    require_no_new_native_windows(missing_only,'Missing-only auxiliary window must be allowed')
    require(len(missing_only['missing'])==1 and not missing_only['added'],'Missing auxiliary window facts lost')
    for new_class in ('Chrome_WidgetWin_1','Chrome_WidgetWin_0','AnyOtherClass'):
        added=native_window_delta({'main':{'class':'Main'}},{'main':{'class':'Main'},'new':{'class':new_class,'width':420,'height':320}})
        try:require_no_new_native_windows(added,'New native top-level must reject')
        except Exception:pass
        else:raise AssertionError('New owned top-level window accepted by class')

    import copy
    normal={'id':1,'browser_id':71,'privatnaya':False}
    settled={'aktivnaya':1,'vkladki':[normal]}
    require(normal_parent_after_private_close(settled,2,1,71)==normal,'Settled original normal parent not recognized')
    stale_private=copy.deepcopy(settled);stale_private['vkladki'].append({'id':2,'browser_id':72,'privatnaya':True})
    stale_active=copy.deepcopy(settled);stale_active['aktivnaya']=2
    changed_browser=copy.deepcopy(settled);changed_browser['vkladki'][0]['browser_id']=73
    for state in (stale_private,stale_active,changed_browser):
        require(normal_parent_after_private_close(state,2,1,71) is None,'Private close barrier accepted stale or replaced normal state')
    parent={'id':1,'browser_id':71,'adres':'owned-parent','zagolovok':'PopupNativeParent','privatnaya':False,'otlozhena':False,'zagruzka':False}
    session={'aktivnaya':1,'vkladki':[parent]}
    require(ordinary_parent_ready(session,'owned-parent',False,1,71)==parent,'Live original ordinary parent rejected')
    for key,value in (('browser_id',0),('otlozhena',True),('zagruzka',True)):
        bad=copy.deepcopy(session);bad['vkladki'][0][key]=value
        require(ordinary_parent_ready(bad,'owned-parent',False,1,71) is None,'Seeded or unready ordinary parent accepted')
    wrong_active=copy.deepcopy(session);wrong_active['aktivnaya']=2
    require(ordinary_parent_ready(wrong_active,'owned-parent',False,1,71) is None,'Wrong active row accepted')
    require(ordinary_parent_ready(session,'owned-parent',False,1,72) is None,'Replaced ordinary parent accepted')
    fixture = Fixture()
    try:
        for scenario in SCENARIOS:
            nonce = fixture.new(scenario)
            parent, popup = fixture.parent(nonce), fixture.popup(nonce)
            require('e.isTrusted' in parent, 'Fixture lost its physical input witness')
            if scenario == 'post':
                require('f.submit()' in parent and 'window.open(' not in parent,
                        'POST fixture stopped exercising a genuinely new form target')
            else:
                require('window.open(' in parent, 'Fixture lost its actual window.open operation')
            if scenario == 'payment':
                require('payment_submitted' in parent and 'f.submit()' in parent,
                        'Payment fixture lost its preopened-window POST reuse')
            require(popup.index('const first=') < popup.index('fetch('), 'Popup first-script sample moved after network work')
            require('opener.postMessage' in popup and 'window.close()' in popup, 'Fixture lost opener/close operations')
        require(fixture.lane(123) == 'Direct', 'Unknown peer mislabeled as SOCKS')
        with fixture.lock: fixture.peers[123] = ('Socks', 'private-token')
        require(fixture.lane(123) == 'Socks', 'SOCKS peer mapping lost')
        fixture_http_probe(fixture)
        print('popup fixture self-test PASS: pure contracts + real owned HTTP/SOCKS POST (no native browser claim)')
    finally:
        fixture.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe'); parser.add_argument('--cef'); parser.add_argument('--out')
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--system-timezone',action='store_true',help='Diagnostic only: native semantics with empty timezone and actual parent JS reference')
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        parser.error('--exe, --cef and --out are required') if not all((args.exe, args.cef, args.out)) else None
        raise SystemExit(run(args))
