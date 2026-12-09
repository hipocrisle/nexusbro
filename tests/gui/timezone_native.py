#!/usr/bin/env python3
"""CI-only native per-Super timezone acceptance on an owned HTTP origin.

The first inline script in each real document reports Intl/Date observations to
our server. Same-origin and two nested cross-origin iframes plus a dedicated
worker independently sample their own first script. Shell inspector access drives real IPC and reads native state;
it never evaluates timezone getters in CEF, replaces IPC, changes OS timezone,
or installs a JS timezone shim. Picker styling/physical selection is a separate
frontend criterion. Shared/service worker first-script proofs are mandatory only
in the initial Almaty document; its unique service registration is unregistered
before proceeding. Later navigations retain the five original probes.
"""
import argparse
import datetime
import hashlib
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

from security_native import Device, NativeFailure, call, js_wait, require, settings, super_record, wait_for
from tab_routes import WindowsDevice, rows, switch_super
from route_socks_fixture import SocksFixture
from download_fixture_target import fixture_target
from youtube_player_native import OwnedWindowManager, close_for_privacy, native_app_identity

DATES = ('2026-01-01T12:00:00Z', '2026-12-01T12:00:00Z')
OWNERS = ('timezone-almaty', 'timezone-utc', 'timezone-system')
PRIVATE_OWNER = 'pvt-timezone-private'
FIXTURE_OWNERS = (*OWNERS, PRIVATE_OWNER)
EXPECTED = {'Asia/Almaty': [-300, -300], 'UTC': [0, 0], 'Asia/Tokyo': [-540, -540]}
SNAPSHOT = ('({zone:Intl.DateTimeFormat().resolvedOptions().timeZone,offsets:'
            + json.dumps(DATES) + '.map(date=>new Date(date).getTimezoneOffset())})')
COOKIE = 'nb_timezone_fixture'
SESSION_COOKIE = 'nb_timezone_session_fixture'
KINDS = ('window', 'iframe', 'cross_iframe_1', 'cross_iframe_2', 'worker')
EXTENDED_KINDS = ('shared_worker', 'service_worker')
WORKER_PATHS = {'/worker.js': 'worker', '/shared-worker.js': 'shared_worker', '/service-worker.js': 'service_worker'}
WORKER_EVENTS = ('constructed', 'message', 'constructor_error', 'load_or_script_error', 'message_error',
                 'shared_constructed', 'shared_message', 'shared_error', 'shared_constructor_error',
                 'service_registered', 'service_unregistered', 'service_cleanup_failed', 'service_registration_error')


def system_policy():
    dates = [datetime.datetime.fromisoformat(value.replace('Z', '+00:00')) for value in DATES]
    # Read the actual OS policy as well: Python's timezone globals alone may be
    # cached and would miss a machine-wide change made by another process.
    if sys.platform == 'win32':
        current = subprocess.run(['tzutil', '/g'], capture_output=True, text=True, timeout=5)
        require(current.returncode == 0 and bool(current.stdout.strip()), 'Actual Windows timezone policy unavailable')
        policy = current.stdout.strip()
    else:
        policy = hashlib.sha256(pathlib.Path('/etc/localtime').read_bytes()).hexdigest()
    return {'os_policy': policy, 'tz_environment': os.environ.get('TZ'), 'tzname': list(time.tzname),
            'offsets': [-int(value.astimezone().utcoffset().total_seconds() // 60) for value in dates]}


def check_snapshot(observation, zone, offsets):
    require(isinstance(observation, dict) and observation.get('zone') == zone,
            'First-script Intl timezone differs from the selected Super')
    values = observation.get('offsets')
    require(isinstance(values, list) and len(values) == 2
            and all(type(value) is int for value in values) and values == offsets,
            'First-script Date offsets differ from the selected Super')


def cookie_markers(family):
    window = family.get('window', {})
    markers = (window.get('cookie'), window.get('window_session_cookie'))
    require(all(isinstance(value, str) and len(value) == 32 for value in markers),
            'Actual document persistent/session cookie witnesses missing')
    return markers


def cookie_continuity(before, after):
    old, new = cookie_markers(before), cookie_markers(after)
    return {'persistent': old[0] == new[0], 'session': old[1] == new[1]}


def private_cookie_policy(before, after, normal_families):
    old, new = cookie_markers(before), cookie_markers(after)
    normal = [cookie_markers(family) for family in normal_families]
    return {'persistent_reset': old[0] != new[0], 'session_reset': old[1] != new[1],
            'normal_cookie_copy_absent': all(values[index] != family[index]
                                           for values in (old, new) for family in normal for index in (0, 1))}


def restart_failure_category(message):
    if not isinstance(message, str):
        return 'malformed_reply'
    known = (
        ('Не удалось подтвердить сохранение входов.', 'cookie_custody_unconfirmed'),
        ('Сохранение профиля не подтверждено.', 'cookie_custody_timeout'),
        ('Не удалось начать сохранение входов.', 'cookie_custody_begin_failed'),
        ('Не удалось отправить сохранение входов.', 'cookie_custody_send_failed'),
        ('Нет канала сохранения профиля', 'cookie_custody_channel_missing'),
        ('Дождитесь завершения запуска супервкладки', 'engine_start_pending'),
        ('Не удалось проверить завершение движка', 'owned_exit_probe_failed'),
        ('Завершение сетевых ресурсов не подтверждено', 'network_cleanup_unconfirmed'),
        ('Новый движок не подтвердил восстановление', 'new_engine_restore_unconfirmed'),
        ('Восстановление входов ещё не подтверждено', 'restore_ack_pending'),
        ('Прежние настройки сохранены; восстановление входов не подтверждено', 'rollback_restore_unconfirmed'),
        ('Новый выход не запустился.', 'new_engine_start_failed'),
        ('Браузер завершает работу', 'app_draining'),
        ('Не удалось безопасно сохранить входы', 'restart_aborted_recovered'),
        ('Изменение этой супервкладки уже выполняется.', 'edit_busy'),
        ('Неизвестный часовой пояс', 'invalid_timezone'),
        ('Супервкладка не найдена', 'super_missing'),
        ('такой супер-вкладки нет', 'super_missing'),
    )
    return next((category for prefix, category in known if message.startswith(prefix)), 'unclassified_failure')


def restart_log_events(cef_text, parent_text, owner):
    """Strict structured allowlist: never retain raw IPC frames, keys or jars."""
    require(owner in FIXTURE_OWNERS, 'Restart trace owner is not a fixture Super')
    cef = []
    pattern = (r'^NEXUSBRO_SUPER_RESTART phase=(carriers_ready|carriers_loaded|preflight_accepted|final_cookie_custody|all_normal_jars_verified)'
               r' engine=(\d{1,20})(?!\d)(?: normal_contexts=(\d{1,3})(?!\d))?')
    for phase, engine, contexts in re.findall(pattern, cef_text, re.M):
        if int(engine) >= 2 ** 64 or contexts and int(contexts) > 256:
            continue
        item = {'phase': phase, 'engine': int(engine)}
        if contexts:
            item['normal_contexts'] = int(contexts)
        cef.append(item)
    for engine, stage, success in re.findall(
            r'^NEXUSBRO_SUPER_RESTART phase=service_worker_ack engine=(\d{1,20})(?!\d) stage=(enable|stop) success=(true|false)\s*$', cef_text, re.M):
        if int(engine) < 2 ** 64:
            cef.append({'phase': 'service_worker_ack', 'engine': int(engine), 'stage': stage, 'success': success == 'true'})
    for engine, stage, ordinal in re.findall(
            r'^NEXUSBRO_SUPER_RESTART phase=capture_refused engine=(\d{1,20})(?!\d) stage=(preflight_anchor|preflight_cookie_request|preflight_cookie_reply|preflight_cookie_schema|drain|anchor_load|shared_workers|service_workers|cookie_request|cookie_reply|cookie_schema|cookie_seal|cookie_flush|cookie_flush_wait|snapshot_export|parent_custody_ack|carrier_close) context_ordinal=(\d{1,3})(?!\d)\s*$', cef_text, re.M):
        if int(engine) < 2 ** 64 and int(ordinal) <= 256:
            cef.append({'phase': 'capture_refused', 'engine': int(engine), 'stage': stage, 'context_ordinal': int(ordinal)})
    for phase, engine, ordinal, legacy, total, session, persistent in re.findall(
            r'^NEXUSBRO_SUPER_RESTART phase=(preflight_jar|final_jar|restore_readback_jar) engine=(\d{1,20})(?!\d) context_ordinal=(\d{1,3})(?!\d) legacy=(true|false) total=(\d{1,5})(?!\d) session=(\d{1,5})(?!\d) persistent=(\d{1,5})(?!\d)\s*$', cef_text, re.M):
        if int(engine) < 2 ** 64 and int(ordinal) <= 256 and max(int(total), int(session), int(persistent)) <= 4096:
            cef.append({'phase': phase, 'engine': int(engine), 'context_ordinal': int(ordinal), 'legacy': legacy == 'true',
                        'total': int(total), 'session': int(session), 'persistent': int(persistent)})
    for engine, ordinal, legacy, exp_total, exp_session, total, session, persistent in re.findall(
            r'^NEXUSBRO_SUPER_RESTART phase=restore_pre_jar engine=(\d{1,20})(?!\d) context_ordinal=(\d{1,3})(?!\d) legacy=(true|false) expected_total=(\d{1,5})(?!\d) expected_session=(\d{1,5})(?!\d) total=(\d{1,5})(?!\d) session=(\d{1,5})(?!\d) persistent=(\d{1,5})(?!\d)\s*$', cef_text, re.M):
        if int(engine) < 2 ** 64 and int(ordinal) <= 256 and max(int(exp_total), int(exp_session), int(total), int(session), int(persistent)) <= 4096:
            cef.append({'phase': 'restore_pre_jar', 'engine': int(engine), 'context_ordinal': int(ordinal), 'legacy': legacy == 'true',
                        'expected_total': int(exp_total), 'expected_session': int(exp_session),
                        'total': int(total), 'session': int(session), 'persistent': int(persistent)})
    parent = []
    for marker, name in (('сохранение входов перед изменением', 'cookie_custody_begin'),
                         ('входы сохранены, CEF завершён и дерево процессов освобождено', 'owned_exit_and_custody_confirmed')):
        for generation in re.findall(r'^\d{1,20} ' + re.escape(owner + ': ' + marker)
                                     + r', поколение (\d{1,20})(?!\d)', parent_text, re.M):
            if int(generation) < 2 ** 64:
                parent.append({'marker': name, 'engine': int(generation)})
    return {'cef': cef[-64:], 'parent': parent[-32:]}


class RestartTrace:
    """Retain sanitized observations while the next child truncates cef.log."""
    def __init__(self, data, owner, cef_path):
        self.data, self.owner, self.cef_path = data, owner, cef_path
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.events = {'cef': [], 'parent': []}
        self.available = {'cef': False, 'parent': False}
        self.thread = None

    def sample(self):
        texts = {}
        for kind, path in (('cef', self.cef_path), ('parent', self.data / 'zhurnal.log')):
            try:
                with path.open('rb') as stream:
                    stream.seek(max(0, path.stat().st_size - 65536))
                    texts[kind] = stream.read(65536).decode('utf-8', errors='replace')
                self.available[kind] = True
            except OSError:
                texts[kind] = ''
        observed = restart_log_events(texts['cef'], texts['parent'], self.owner)
        with self.lock:
            for kind, events in observed.items():
                for item in events:
                    if item not in self.events[kind]:
                        self.events[kind].append(item)
                self.events[kind] = self.events[kind][-64:]

    def start(self):
        self.sample()
        def watch():
            while not self.stop.wait(.05):
                self.sample()
        self.thread = threading.Thread(target=watch, daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=1)
        self.sample()
        with self.lock:
            return {**self.events, 'sources_available': dict(self.available),
                    'sampling_interval_ms': 50, 'raw_log_lines_retained': False}


def matching_loaded_tab(session, *, address=None, private=None, tab_id=None,
                        new_ids=None, absent_ids=(), route=None, route_generation=None,
                        replaced_browser=None, browser_id=None):
    """An IPC send ACK does not mean the requested tab is the current snapshot."""
    tabs = session.get('vkladki', [])
    if any(item.get('id') in absent_ids for item in tabs):
        return None
    item = next((tab for tab in tabs if tab.get('id') == session.get('aktivnaya')), None)
    if not item or type(item.get('browser_id')) is not int or item['browser_id'] <= 0 \
            or item.get('zagruzka') or item.get('otlozhena') or item.get('route_pending') or item.get('route_error'):
        return None
    if address is not None and item.get('adres') != address:
        return None
    if private is not None and bool(item.get('privatnaya')) != private:
        return None
    if tab_id is not None and item.get('id') != tab_id:
        return None
    if new_ids is not None and item.get('id') in new_ids:
        return None
    if route is not None and item.get('route') != route:
        return None
    if route_generation is not None and item.get('route_generation') != route_generation:
        return None
    if replaced_browser is not None and item['browser_id'] == replaced_browser:
        return None
    if browser_id is not None and item['browser_id'] != browser_id:
        return None
    return item


def iframe_target_trace(text, browser_id):
    counts = dict.fromkeys(('timezone', 'autoattach', 'resume'), 0)
    for browser, command in re.findall(
            r'^NEXUSBRO_TIMEZONE stage=target_command browser=(\d+) command=(timezone|autoattach|resume)\s*$', text, re.M):
        if int(browser) == browser_id:
            counts[command] += 1
    return {'source': 'owned_super_cef_stderr', 'commands': counts,
            'blocked': bool(re.search(r'^NEXUSBRO_TIMEZONE stage=target_blocked browser='
                                      + str(browser_id) + r'\b', text, re.M)),
            'two_iframe_sequences_observed': all(value >= 2 for value in counts.values())}


def minimal_timezone_trace(data):
    result = {}
    for owner in OWNERS:
        path = data / 'profili' / owner / 'cef.log'
        if not path.is_file():
            continue
        events = []
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 512 * 1024))
            text = stream.read().decode('utf-8', errors='replace')
        for stage, rest in re.findall(r'NEXUSBRO_TIMEZONE stage=([a-z_]+)([^\n]*)', text):
            item = {'stage': stage[:40]}
            for key, pattern in (('browser', r'\bbrowser=(\d+)'), ('command', r'\bcommand=(timezone|autoattach|resume|worker_autoattach|worker_resume)\b'),
                                 ('kind', r'\bkind=(iframe|worker|shared_worker|service_worker|page|other)\b'),
                                 ('success', r'\bsuccess=(true|false)\b'), ('waiting', r'\bwaiting=(true|false)\b'),
                                 ('reason', r'\breason=([a-z_]+)\b')):
                match = re.search(pattern, rest)
                if match:
                    item[key] = int(match[1]) if key == 'browser' else match[1]
            events.append(item)
        result[owner] = events[-48:]
    return result


class Fixture:
    def __init__(self):
        self.lock = threading.RLock()
        self.tokens = {}
        self.peers = {}
        self.receipts = []
        self.invalid_receipts = 0
        self.worker_requests = {'get': 0, 'served_200': 0, 'rejected_400': 0, 'rejected_404': 0}
        self.extended_worker_requests = {kind: dict.fromkeys(self.worker_requests, 0) for kind in EXTENDED_KINDS}
        self.worker_events = []
        self.extended_started = False
        self.nonce = secrets.token_hex(20)
        fixture = self

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True
            block_on_close = False

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def own_target(self):
                host = self.headers.get('Host', '')
                allowed = {name + ':' + str(self.server.server_port) for name in ('127.0.0.1', 'localhost')}
                if host not in allowed:
                    return None
                # The actual browser proxy may preserve absolute-form targets.
                # Accept only this same-origin fixture; never a foreign URL.
                return fixture_target(self.path, 'http://' + host)[0]

            def send(self, body, content_type='text/html; charset=utf-8', cookie=None, session_cookie=None):
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Connection', 'close')
                if cookie:
                    self.send_header('Set-Cookie', COOKIE + '=' + cookie + '; Path=/; Max-Age=86400; SameSite=Lax')
                if session_cookie:
                    self.send_header('Set-Cookie', SESSION_COOKIE + '=' + session_cookie + '; Path=/')
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                endpoint = urllib.parse.urlsplit(self.path)
                worker_kind = WORKER_PATHS.get(endpoint.path)
                worker = fixture.worker_requests if worker_kind == 'worker' else fixture.extended_worker_requests.get(worker_kind)
                if worker:
                    with fixture.lock:
                        worker['get'] += 1
                if self.own_target() is None:
                    if worker:
                        with fixture.lock:
                            worker['rejected_400'] += 1
                    self.send_error(400)
                    return
                if endpoint.path == '/favicon.ico':
                    self.send(b'', 'image/x-icon')
                    return
                query = urllib.parse.parse_qs(endpoint.query)
                owner = query.get('owner', [''])[0]
                phase = query.get('phase', [''])[0]
                if owner not in FIXTURE_OWNERS or query.get('nonce') != [fixture.nonce] or len(phase) > 40:
                    if worker:
                        with fixture.lock:
                            worker['rejected_404'] += 1
                    self.send_error(404)
                    return
                if worker_kind:
                    # Snapshot is the first executed statement in this worker.
                    # The worker itself owns the HTTP proof; the parent message
                    # handler is diagnostic only and never fabricates a receipt.
                    code = fixture.worker_document(worker_kind)
                    self.send(code.encode(), 'text/javascript; charset=utf-8')
                    with fixture.lock:
                        worker['served_200'] += 1
                    return
                if endpoint.path != '/page':
                    self.send_error(404)
                    return
                cookies = http.cookies.SimpleCookie()
                try:
                    cookies.load(self.headers.get('Cookie', ''))
                except http.cookies.CookieError:
                    pass
                token = cookies.get(COOKIE)
                cookie = token.value if token else secrets.token_hex(16)
                session_token = cookies.get(SESSION_COOKIE)
                session_cookie = session_token.value if session_token else secrets.token_hex(16)
                frame = query.get('frame', [''])[0]
                if frame not in ('', 'same', 'cross1', 'cross2'):
                    self.send_error(404)
                    return
                with fixture.lock:
                    extended = owner == OWNERS[0] and phase == 'initial' and not frame and not fixture.extended_started
                    if extended:
                        fixture.extended_started = True
                body = fixture.document(owner, phase, frame, query.get('family', [''])[0], extended=extended)
                self.send(body.encode(), cookie=None if token else cookie,
                          session_cookie=None if session_token or frame else session_cookie)

            def do_POST(self):
                target = self.own_target()
                if target not in ('/receipt', '/worker-event') or urllib.parse.urlsplit(self.path).query:
                    self.send_error(404)
                    return
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 4096:
                        raise ValueError()
                    item = json.loads(self.rfile.read(size))
                    if not isinstance(item, dict) or item.get('nonce') != fixture.nonce \
                            or item.get('owner') not in FIXTURE_OWNERS \
                            or not isinstance(item.get('family'), str) or not 1 <= len(item['family']) <= 80 \
                            or not isinstance(item.get('phase'), str) or len(item['phase']) > 40:
                        raise ValueError()
                    if target == '/worker-event':
                        if item.get('event') not in WORKER_EVENTS:
                            raise ValueError()
                        info = item.get('info', {})
                        info = info if isinstance(info, dict) else {}
                        safe = {key: value for key, value in info.items() if key in ('name', 'category', 'script')
                                and value in ('SecurityError', 'TypeError', 'ReferenceError', 'SyntaxError', 'Error', 'Other',
                                              'security_or_origin', 'network_or_load', 'syntax', 'reference', 'type', 'other', 'worker', 'unknown')}
                        safe.update({key: value for key, value in info.items() if key in ('line', 'column')
                                     and type(value) is int and 0 <= value <= 100000})
                        with fixture.lock:
                            fixture.worker_events.append({'owner': item['owner'], 'phase': item['phase'],
                                                          'event': item['event'], 'info': safe})
                        self.send(b'{}', 'application/json')
                        return
                    if item.get('kind') not in KINDS + EXTENDED_KINDS:
                        raise ValueError()
                    if item['kind'] in ('worker', *EXTENDED_KINDS) and item.get('source') != 'worker_fetch':
                        raise ValueError()
                    with fixture.lock:
                        item['lane'] = fixture.peers.get(self.client_address[1], 'Direct')
                        item['origin_host'] = urllib.parse.urlsplit('http://' + self.headers.get('Host', '')).hostname
                        fixture.receipts.append(item)
                except (ValueError, TypeError, json.JSONDecodeError):
                    with fixture.lock:
                        fixture.invalid_receipts += 1
                    self.send_error(400)
                    return
                self.send(b'{}', 'application/json')

        self.server = Server(('127.0.0.1', 0), Handler)
        self.ports = [self.server.server_port]
        self.base = 'http://127.0.0.1:' + str(self.server.server_port)
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=.1), daemon=True)
        self.thread.start()

    def url(self, owner, phase, *, host='127.0.0.1', **extra):
        require(host in ('127.0.0.1', 'localhost'), 'Fixture origin must remain loopback')
        return self.base.replace('127.0.0.1', host, 1) + '/page?' + urllib.parse.urlencode({'owner': owner, 'phase': phase, 'nonce': self.nonce, **extra})

    def worker_document(self, kind):
        require(kind in ('worker', *EXTENDED_KINDS), 'Unknown owned worker fixture')
        code = ('const first=' + SNAPSHOT + ';const q=new URLSearchParams(self.location.search);'
                'const body={nonce:q.get("nonce"),owner:q.get("owner"),phase:q.get("phase"),family:q.get("family"),'
                'kind:' + json.dumps(kind) + ',source:"worker_fetch",snapshot:first};'
                'const proof=fetch("/receipt",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});')
        if kind == 'worker':
            code += 'proof.then(response=>{postMessage({reported:response.ok});close()},()=>{postMessage({reported:false});close()});'
        elif kind == 'shared_worker':
            code += ('onconnect=e=>{const port=e.ports[0];proof.then(response=>{port.postMessage({reported:response.ok});port.close();close()},'
                     '()=>{port.postMessage({reported:false});port.close();close()})};')
        else:
            code += ('self.addEventListener("install",event=>event.waitUntil(proof.then(response=>{if(!response.ok)throw Error("Fixture proof refused");return self.skipWaiting()})));')
        return code

    def document(self, owner, phase, frame='', parent='', *, extended=False):
        kind = {'same': 'iframe', 'cross1': 'cross_iframe_1', 'cross2': 'cross_iframe_2'}.get(frame, 'window')
        params = json.dumps({'nonce': self.nonce, 'owner': owner, 'phase': phase}, separators=(',', ':'))
        code = ('const first=' + SNAPSHOT + ';const load=crypto.randomUUID();const family='
                + (json.dumps(parent) if frame else 'load') + ';const common=' + params + ';'
                'const cookie=document.cookie.split("; ").find(x=>x.startsWith(' + json.dumps(COOKIE + '=') + '))?.split("=")[1]||"";'
                'const sessionCookie=document.cookie.split("; ").find(x=>x.startsWith(' + json.dumps(SESSION_COOKIE + '=') + '))?.split("=")[1]||"";'
                'const report=(kind,snapshot)=>fetch("/receipt",{method:"POST",headers:{"Content-Type":"application/json"},'
                'body:JSON.stringify({...common,kind,family,snapshot,cookie,...(kind==="window"?{window_session_cookie:sessionCookie}:{})})});'
                'report(' + json.dumps(kind) + ',first);')
        children = []
        if not frame:
            worker = self.base + '/worker.js?' + urllib.parse.urlencode({'owner': owner, 'phase': phase, 'nonce': self.nonce})
            code += ('const workerEvent=(event,info={})=>fetch("/worker-event",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...common,family,event,info})});'
                     'const workerError=e=>{const message=String(e?.message||"");let category=/security|origin|access/i.test(message)?"security_or_origin":'
                     '/load|network|fetch/i.test(message)?"network_or_load":/SyntaxError|Unexpected/i.test(message)?"syntax":'
                     '/ReferenceError|not defined/i.test(message)?"reference":/TypeError|not a function/i.test(message)?"type":"other";'
                     'const known=["SecurityError","TypeError","ReferenceError","SyntaxError","Error"];const name=known.includes(e?.name)?e.name:"Other";'
                     'let script="unknown";try{if(new URL(e?.filename||"",location.href).pathname==="/worker.js")script="worker"}catch{}'
                     'return {name,category,script,line:Number.isInteger(e?.lineno)?e.lineno:0,column:Number.isInteger(e?.colno)?e.colno:0}};'
                     'let worker;try{worker=new Worker(' + json.dumps(worker) + '+"&family="+encodeURIComponent(family));'
                     'worker.onmessage=()=>workerEvent("message");'
                     'worker.onerror=e=>workerEvent("load_or_script_error",workerError(e));'
                     'worker.onmessageerror=()=>workerEvent("message_error");workerEvent("constructed");'
                     '}catch(e){workerEvent("constructor_error",workerError(e))}')
            if extended:
                shared = self.base + '/shared-worker.js?' + urllib.parse.urlencode({'owner': owner, 'phase': phase, 'nonce': self.nonce})
                service = self.base + '/service-worker.js?' + urllib.parse.urlencode({'owner': owner, 'phase': phase, 'nonce': self.nonce})
                scope = self.base + '/timezone-sw/' + self.nonce + '/'
                code += ('let shared;try{shared=new SharedWorker(' + json.dumps(shared) + '+"&family="+encodeURIComponent(family),{name:"timezone-"+family});'
                         'shared.port.onmessage=()=>{workerEvent("shared_message");shared.port.close()};'
                         'shared.onerror=e=>workerEvent("shared_error",workerError(e));shared.port.start();workerEvent("shared_constructed");'
                         '}catch(e){workerEvent("shared_constructor_error",workerError(e))}'
                         'let serviceRegistration;navigator.serviceWorker.register(' + json.dumps(service) + '+"&family="+encodeURIComponent(family),'
                         '{scope:' + json.dumps(scope) + '+encodeURIComponent(family)+"/",updateViaCache:"none"}).then(async registration=>{'
                         'serviceRegistration=registration;workerEvent("service_registered");'
                         'try{await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error("Fixture activation timeout")),8000);'
                         'const check=()=>{if(registration.active?.state==="activated"){clearTimeout(timer);resolve();return}'
                         'const pending=registration.installing||registration.waiting||registration.active;'
                         'if(pending?.state==="redundant"){clearTimeout(timer);reject(Error("Fixture installation redundant"));return}'
                         'pending?.addEventListener("statechange",check,{once:true})};registration.addEventListener("updatefound",check);check()})}'
                         'finally{workerEvent(await registration.unregister()?"service_unregistered":"service_cleanup_failed")}'
                         '}).catch(e=>workerEvent("service_registration_error",workerError(e)));')
            children = [self.url(owner, phase, frame='same'), self.url(owner, phase, host='localhost', frame='cross1')]
        elif frame == 'cross1':
            # 127.0.0.1 -> localhost -> 127.0.0.1: both child edges cross origin.
            children = [self.url(owner, phase, frame='cross2')]
        if children:
            code += ('document.addEventListener("DOMContentLoaded",()=>{' + json.dumps(children)
                     + '.forEach(url=>{const f=document.createElement("iframe");'
                     'f.src=url+"&family="+encodeURIComponent(family);document.body.append(f)})});')
        return '<!doctype html><script>' + code + '</script><title>TimezoneFixture</title><body>Owned timezone fixture</body>'

    def count(self):
        with self.lock:
            return len(self.receipts)

    def observations(self):
        """Keep actual timezone facts, never fixture cookies, nonce or URLs."""
        with self.lock:
            items = [dict(item) for item in self.receipts[-96:]]
        families = {}
        result = []
        for item in items:
            family = families.setdefault(item['family'], len(families) + 1)
            snapshot = item.get('snapshot')
            snapshot = snapshot if isinstance(snapshot, dict) else {}
            zone, offsets = snapshot.get('zone'), snapshot.get('offsets')
            result.append({'owner': item['owner'], 'phase': item['phase'], 'kind': item['kind'],
                           'family': family, 'lane': item['lane'], 'origin_host': item['origin_host'],
                           'source': 'worker_fetch' if item.get('source') == 'worker_fetch' else 'document_fetch',
                           'zone': zone[:128] if isinstance(zone, str) else None,
                           'offsets': offsets if isinstance(offsets, list) and len(offsets) == 2
                           and all(type(value) is int and -1440 <= value <= 1440 for value in offsets) else None})
        return result

    def witness(self, owner, phase, zone, offsets, since, lane=None, timeout=30, extended=False):
        required = KINDS + EXTENDED_KINDS if extended else KINDS
        def ready():
            with self.lock:
                observed = [dict(item) for item in self.receipts[since:]
                            if item.get('owner') == owner and item.get('phase') == phase]
            # A later healthy navigation must not hide an earlier first-script
            # leak, even if the earlier document's worker never finished.
            for item in observed:
                check_snapshot(item.get('snapshot'), zone, offsets)
                if item['kind'] in ('worker', *EXTENDED_KINDS):
                    require(item.get('source') == 'worker_fetch', 'Worker first-script proof did not come from its own fetch')
                expected_host = 'localhost' if item['kind'] == 'cross_iframe_1' else '127.0.0.1'
                require(item['origin_host'] == expected_host, 'Iframe chain did not use the required distinct loopback origins')
                if lane:
                    require(item['lane'] == lane, 'Timezone fixture did not traverse the selected real route')
            for main in observed:
                if main['kind'] != 'window':
                    continue
                family = {item['kind']: item for item in observed if item['family'] == main['family']}
                if all(kind in family for kind in required):
                    return family
            return None
        family = wait_for(ready, 'Real first-script window/nested-cross-origin-iframe/dedicated-worker receipts incomplete', timeout)
        for kind, item in family.items():
            check_snapshot(item.get('snapshot'), zone, offsets)
            if lane:
                require(item['lane'] == lane, 'Timezone fixture did not traverse the selected real route')
        cookie_markers(family)
        return family

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


def run(args):
    require(os.environ.get('GITHUB_ACTIONS') == 'true', 'Timezone native acceptance requires a disposable CI runner')
    out = pathlib.Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    exe, cef = pathlib.Path(args.exe).resolve(), pathlib.Path(args.cef).resolve()
    require(exe.is_file() and cef.is_dir(), 'Supply actual built app and CEF resources')
    report = {'schema': 1, 'completed': False, 'platform': sys.platform, 'stage': 'setup', 'checks': [],
              'application_sha256': hashlib.sha256(exe.read_bytes()).hexdigest(),
              'coverage': {'window_first_inline': 'not_executed', 'iframe_first_inline': 'not_executed',
                           'cross_origin_iframe_level_1': 'not_executed', 'cross_origin_iframe_level_2': 'not_executed',
                           'owned_oopif_guard_sequences': 'not_executed',
                           'private_super_timezone_edit': 'not_executed',
                           'dedicated_worker_first_script': 'not_executed', 'shared_worker': 'not_executed',
                           'service_worker': 'not_executed', 'physical_picker': 'separate_frontend_criterion'}}
    fixture = device = socks = wm = None
    started = time.monotonic()
    original_system = system_policy()
    shutdowns = []
    try:
        fixture = Fixture()
        socks = SocksFixture(fixture)
        device = WindowsDevice(out / 'device', exe, cef) if sys.platform == 'win32' else Device('timezone', out / 'device', exe, cef)
        config = settings('temnaya', 'timezone-unused')
        config.update(memory_saver=False, vyhody=[{'id': 'timezone-socks', 'nazvanie': 'Owned timezone SOCKS', 'adres': socks.url, 'proxy_uzel': ''}])
        records = [dict(super_record(owner, owner, fixture.url(owner, 'initial')), timezone=zone, poryadok=index)
                   for index, (owner, zone) in enumerate(zip(OWNERS, ('Asia/Almaty', 'UTC', '')))]
        def write(path, value):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value), encoding='utf-8')
        write(device.data / 'nastrojki.json', config)
        write(device.data / 'vkladki.json', records)
        write(device.data / 'sohranennye.json', records)
        for record in records:
            write(device.data / 'profili' / record['id'] / 'obychnye.json',
                  {'vkladki': [{'id': 1, 'adres': record['adres'], 'zagolovok': 'TimezoneFixture', 'route': {'kind': 'inherit'},
                               'zakreplena': False, 'otlozhena': True, 'privatnaya': False}],
                   'aktivnaya': 1, 'sleduyushchaya': 2, 'zakrytye': []})
        client = device.start()
        if sys.platform.startswith('linux'):
            wm = OwnedWindowManager(device, out / 'owned-wm')
            device.player_wm = wm
        shell_zone = client.js('Intl.DateTimeFormat().resolvedOptions().timeZone')
        require(isinstance(shell_zone, str) and shell_zone, 'System timezone baseline unavailable')
        def remaining(cap=40):
            require(time.monotonic() - started < 240, 'Timezone native acceptance deadline exceeded')
            return min(cap, 240 - (time.monotonic() - started))
        def command(owner, action, **data):
            return call(client, 'obychnaya_komanda', id=owner, komanda={'deystvie': action, **data}, timeout=remaining())
        def edit_super(definition, accepted=True):
            owner = definition['id']
            cef_path = device.data / 'profili' / owner / 'cef.log'
            if owner == PRIVATE_OWNER:
                import tempfile
                parent_pid = native_app_identity(device)['pid']
                cef_path = pathlib.Path(tempfile.gettempdir()) / ('NexusBro-private-' + str(parent_pid)) / owner / 'cef.log'
            trace = RestartTrace(device.data, owner, cef_path)
            operation = {'owner': owner, 'stage': report['stage'], 'accepted': False}
            report.setdefault('super_restart_operations', []).append(operation)
            trace.start()
            try:
                # Exactly one real invocation. Capture only structured outcome
                # classification; arbitrary returned/error text stays in RAM.
                client.js('window.__timezoneRestartResult=null;window.__TAURI_INTERNALS__.invoke("izmenit",'
                          + json.dumps({'nastrojki': definition})
                          + ').then(value=>window.__timezoneRestartResult={value},()=>window.__timezoneRestartResult={ipc_rejected:true});true')
                reply = js_wait(client, 'window.__timezoneRestartResult', 'Single-Super restart IPC reply missing', remaining())
                value = reply.get('value')
                operation['category'] = ('ipc_rejected' if reply.get('ipc_rejected') else
                                         'accepted' if isinstance(value, dict) and value.get('ok') is True else
                                         restart_failure_category(value.get('soobshchenie') if isinstance(value, dict) else None))
                operation['accepted'] = operation['category'] == 'accepted'
                require(operation['accepted'] is accepted, 'Single-Super restart outcome mismatch: ' + operation['category'])
            finally:
                operation['trace'] = trace.close()
        def loaded(owner, *, evidence=None, **expected):
            def ready():
                session = rows(client, owner, timeout=remaining())
                item = matching_loaded_tab(session, **expected)
                if item and evidence:
                    since, phase, zone = evidence
                    with fixture.lock:
                        arrivals = [entry for entry in fixture.receipts[since:] if entry['owner'] == owner
                                    and entry['phase'] == phase and entry['kind'] == 'window']
                    if not arrivals:
                        return None
                    for arrival in arrivals:
                        check_snapshot(arrival.get('snapshot'), zone, EXPECTED.get(zone, original_system['offsets']))
                return item
            return wait_for(ready, 'Actual timezone CEF document did not load', remaining())
        def activate(owner, tab_id=1, *, evidence=None):
            switch_super(client, owner, timeout=remaining())
            command(owner, 'vybrat', id=tab_id)
            return loaded(owner, tab_id=tab_id, private=False, address=fixture.url(owner, 'initial'), evidence=evidence)
        def lifecycle():
            value = call(client, 'super_lifecycle_snapshot', timeout=remaining())
            require(value.get('schema') == 1, 'Native lifecycle witness unavailable')
            return {item['id']: item for item in value['engines']}
        def identity(item):
            require(item.get('phase') == 'Running' and type(item.get('pid')) is int and item['pid'] > 0,
                    'Expected Super engine is not concurrently running')
            return item['pid'], item['generation']
        def cookie(family):
            return family['window']['cookie']
        def normal_profile_identities(owner):
            root = device.data / 'profili' / owner
            return {path.name for path in root.iterdir() if path.is_dir()
                    and (path.name == 'Default' or re.fullmatch(r'route-[0-9a-f]{64}', path.name))}
        def observation(owner, phase, zone, since, lane=None, extended=False):
            report['last_known_probe'] = {'owner': owner, 'phase': phase, 'zone': zone}
            family = fixture.witness(owner, phase, zone, EXPECTED.get(zone, original_system['offsets']), since,
                                     lane=lane, timeout=remaining(30), extended=extended)
            report['checks'].append({'owner': owner, 'phase': phase, 'zone': zone,
                                     'first_script_kinds': list(KINDS + EXTENDED_KINDS if extended else KINDS), 'offsets_verified': True,
                                     'route': lane or 'inherited'})
            return family
        a, b, system = OWNERS
        # Include receipts emitted during application startup itself.
        initial_floor = 0
        # Same binary and first-script contract, without custom CDP emulation:
        # establish whether worker execution works before diagnosing overrides.
        report['stage'] = 'system-control-before-overrides'
        activate(system)
        observation(system, 'initial', shell_zone, initial_floor)
        report['stage'] = 'initial-almaty'
        initial_browser = activate(a)
        initial = observation(a, 'initial', 'Asia/Almaty', initial_floor, extended=True)
        def extended_cleanup():
            with fixture.lock:
                events = [event['event'] for event in fixture.worker_events if event['owner'] == a and event['phase'] == 'initial']
            require(not any(event in events for event in ('shared_error', 'shared_constructor_error', 'service_cleanup_failed', 'service_registration_error')),
                    'Shared/service worker fixture failed execution or unregister cleanup')
            return 'shared_message' in events and 'service_unregistered' in events
        wait_for(extended_cleanup, 'Shared worker closure and service worker unregister were not acknowledged', remaining(5))
        report['coverage'].update(shared_worker='passed_initial_almaty_only', service_worker='passed_initial_almaty_only')
        report['checks'].append({'initial_shared_service_worker_first_script_and_unregister_cleanup': True})
        # Cross-origin HTML alone may stay in one renderer. Require the actual
        # recursive iframe guard to execute in this owned initial Browser.
        # Its state machine sends each step once per attached iframe session;
        # timezone and recursive-autoattach ACKs precede each resume command.
        def guarded_iframes():
            path = device.data / 'profili' / a / 'cef.log'
            text = path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''
            trace = iframe_target_trace(text, initial_browser['browser_id'])
            report['oopif_trace'] = trace
            require(not trace['blocked'], 'Owned recursive iframe timezone guard failed closed')
            return trace if trace['two_iframe_sequences_observed'] else None
        wait_for(guarded_iframes, 'Two actual owned iframe timezone/autoattach/resume sequences not proven', remaining(5))
        report['coverage']['owned_oopif_guard_sequences'] = 'passed'
        report['stage'] = 'concurrent-utc'
        activate(b)
        neighbor = observation(b, 'initial', 'UTC', initial_floor)
        require(cookie(initial) != cookie(neighbor), 'Different Supers unexpectedly shared fixture cookies')
        concurrent = lifecycle()
        before_a, before_b = identity(concurrent[a]), identity(concurrent[b])
        require(before_a[0] != before_b[0], 'Different Supers did not run independent processes concurrently')
        report['checks'].append({'two_super_processes_concurrent_different_timezones': True})
        report['stage'] = 'default-system'
        activate(system)
        observation(system, 'initial', shell_zone, initial_floor)
        report['stage'] = 'new-ordinary'
        activate(a)
        before_ids = {item['id'] for item in rows(client, a)['vkladki']}
        new_url = fixture.url(a, 'new')
        floor = fixture.count(); command(a, 'novaya', adres=new_url)
        ordinary = loaded(a, address=new_url, private=False, new_ids=before_ids)
        new = observation(a, 'new', 'Asia/Almaty', floor)
        require(cookie(new) == cookie(initial), 'Ordinary tab unexpectedly changed the inherited profile')
        report['stage'] = 'private'
        before_ids = {item['id'] for item in rows(client, a)['vkladki']}
        private_url = fixture.url(a, 'private')
        floor = fixture.count(); command(a, 'novaya_privatnaya', adres=private_url)
        private = loaded(a, address=private_url, private=True, new_ids=before_ids)
        require(private.get('privatnaya') is True, 'Native command did not create an actual private tab')
        private_receipt = observation(a, 'private', 'Asia/Almaty', floor)
        require(cookie(private_receipt) != cookie(initial), 'Private tab reused normal profile cookies')
        require(cookie_markers(private_receipt)[1] != cookie_markers(initial)[1], 'Private tab reused the normal session cookie')
        command(a, 'zakryt', id=private['id'])
        command(a, 'vybrat', id=ordinary['id'])
        ordinary = loaded(a, tab_id=ordinary['id'], address=new_url, private=False, absent_ids=(private['id'],))
        report['stage'] = 'route-context'
        call(client, 'tab_route_set', id=a, tabId=ordinary['id'], route={'kind': 'connection', 'id': 'timezone-socks'},
             expectedGeneration=ordinary.get('route_generation', 0), timeout=remaining())
        routed = loaded(a, tab_id=ordinary['id'], address=new_url, private=False,
                        route={'kind': 'connection', 'id': 'timezone-socks'},
                        route_generation=ordinary.get('route_generation', 0) + 1,
                        replaced_browser=ordinary['browser_id'])
        require(routed.get('browser_id') != ordinary['browser_id'] and routed.get('route') == {'kind': 'connection', 'id': 'timezone-socks'}
                and not routed.get('route_pending') and not routed.get('route_error'), 'Real route context was not acknowledged')
        route_url = fixture.url(a, 'route')
        floor = fixture.count(); command(a, 'pereyti', id=routed['id'], adres=route_url)
        loaded(a, tab_id=routed['id'], address=route_url, private=False, browser_id=routed['browser_id'])
        route_receipt = observation(a, 'route', 'Asia/Almaty', floor, 'Socks')
        require(cookie(route_receipt) != cookie(initial), 'Separate route context reused inherited cookies')
        require(any(event.get('authenticated') for event in socks.events), 'Real SOCKS route was never used')
        route_profiles_before_edit = normal_profile_identities(a)
        require('Default' in route_profiles_before_edit and len(route_profiles_before_edit) == 2,
                'Expected two distinct normal profile identities before timezone edit')
        command(a, 'zakryt', id=routed['id']); command(a, 'vybrat', id=1)
        loaded(a, tab_id=1, address=fixture.url(a, 'initial'), private=False, absent_ids=(routed['id'], private['id']))
        # Control the closed-context lifetime BEFORE touching timezone/restart.
        # Each command is sent once; only exact native snapshots are polled.
        report['stage'] = 'closed-route-context-before-timezone-edit'
        control_ids = {item['id'] for item in rows(client, a)['vkladki']}
        control_prepare_url = fixture.url(a, 'route-before-edit-prepare')
        floor = fixture.count(); command(a, 'novaya', adres=control_prepare_url)
        control = loaded(a, address=control_prepare_url, private=False, new_ids=control_ids)
        observation(a, 'route-before-edit-prepare', 'Asia/Almaty', floor)
        same_control_route = {'kind': 'connection', 'id': 'timezone-socks'}
        call(client, 'tab_route_set', id=a, tabId=control['id'], route=same_control_route,
             expectedGeneration=control.get('route_generation', 0), timeout=remaining())
        control_routed = loaded(a, tab_id=control['id'], address=control_prepare_url, private=False,
                               route=same_control_route, route_generation=control.get('route_generation', 0) + 1,
                               replaced_browser=control['browser_id'])
        control_url = fixture.url(a, 'route-before-edit-control')
        floor = fixture.count(); command(a, 'pereyti', id=control_routed['id'], adres=control_url)
        loaded(a, tab_id=control_routed['id'], address=control_url, private=False,
               browser_id=control_routed['browser_id'], route=same_control_route)
        closed_route_control = observation(a, 'route-before-edit-control', 'Asia/Almaty', floor, 'Socks')
        control_cookie_state = cookie_continuity(route_receipt, closed_route_control)
        report.setdefault('cookie_continuity', {})['route_before_timezone_edit'] = control_cookie_state
        if not all(control_cookie_state.values()):
            report['cookie_failure_category'] = 'closed_route_cookie_loss_before_timezone_edit'
        require(all(control_cookie_state.values()),
                'Closed normal SOCKS context lost persistent/session cookies before any timezone edit')
        require(normal_profile_identities(a) == route_profiles_before_edit,
                'Closed route control changed its profile identity before timezone edit')
        report['checks'].append({'closed_route_cookie_lifetime_control_before_timezone_edit': True})
        command(a, 'zakryt', id=control_routed['id']); command(a, 'vybrat', id=1)
        loaded(a, tab_id=1, address=fixture.url(a, 'initial'), private=False, absent_ids=(control_routed['id'],))
        report['stage'] = 'normal-profile-before-timezone-edit'
        floor = fixture.count(); command(a, 'obnovit', id=1)
        loaded(a, tab_id=1, address=fixture.url(a, 'initial'), private=False,
               evidence=(floor, 'initial', 'Asia/Almaty'))
        before_edit = observation(a, 'initial', 'Asia/Almaty', floor)
        report['cookie_continuity']['before_timezone_edit'] = cookie_continuity(initial, before_edit)
        require(all(report['cookie_continuity']['before_timezone_edit'].values()),
                'Private close or route operations changed normal persistent/session cookies before timezone edit')
        if sys.platform == 'win32':
            # Close ONE owned 1x1 carrier while a real page is still visible.
            # No test-only app hook, injected cookie response, or command retry.
            import ctypes
            from ctypes import wintypes
            import psutil
            u=ctypes.WinDLL('user32', use_last_error=True)
            cbtype=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
            u.EnumChildWindows.argtypes=[wintypes.HWND,cbtype,wintypes.LPARAM]
            u.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
            u.GetClassNameW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
            u.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
            u.IsWindowVisible.argtypes=[wintypes.HWND]
            u.PostMessageW.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
            switch_super(client,a)
            original_session=rows(client,a);original_lifecycle=lifecycle();pid=identity(original_lifecycle[a])[0]
            birth=psutil.Process(pid).create_time();app_pid=native_app_identity(device)['pid']
            from pywinauto import Desktop
            roots=[w for w in Desktop(backend='win32').windows(process=app_pid,visible_only=True) if w.class_name()=='Tauri Window']
            require(len(roots)==1,'Owned main window for carrier fault is ambiguous')
            fault_root=roots[0].handle
            require(app_pid in [p.pid for p in psutil.Process(pid).parents()], 'Carrier fault engine is not an owned child')
            stop_fault=threading.Event();fault={'injected':False}
            def close_owned_carrier():
                deadline=time.monotonic()+8
                while not stop_fault.is_set() and time.monotonic()<deadline:
                    candidates=[];visible_pages=[]
                    @cbtype
                    def examine(hwnd,_):
                        owner=wintypes.DWORD();u.GetWindowThreadProcessId(hwnd,ctypes.byref(owner))
                        if owner.value!=pid:return True
                        name=ctypes.create_unicode_buffer(80);u.GetClassNameW(hwnd,name,80)
                        rect=wintypes.RECT();u.GetClientRect(hwnd,ctypes.byref(rect))
                        if name.value=='CefBrowserWindow' and (rect.right,rect.bottom)==(1,1):candidates.append(hwnd)
                        elif name.value in ('CefBrowserWindow','Chrome_WidgetWin_1') and rect.right>32 and rect.bottom>32 and u.IsWindowVisible(hwnd):visible_pages.append(hwnd)
                        return True
                    u.EnumChildWindows(wintypes.HWND(fault_root),examine,0)
                    if candidates and visible_pages:
                        if psutil.Process(pid).create_time()!=birth:return
                        fault['injected']=bool(u.PostMessageW(candidates[0],0x0010,0,0))
                        fault['real_page_visible_when_carrier_closed']=True
                        return
                    stop_fault.wait(.002)
            thread=threading.Thread(target=close_owned_carrier,daemon=True);thread.start()
            report['stage']='owned-carrier-failure-before-edit'
            try:edit_super(dict(records[0],timezone='Asia/Tokyo'),accepted=False)
            finally:stop_fault.set();thread.join(timeout=2)
            require(fault['injected'] and fault.get('real_page_visible_when_carrier_closed'), 'Owned carrier failure was not actually injected before page closure')
            require(identity(lifecycle()[a])==identity(original_lifecycle[a]), 'Rejected edit changed native engine ownership')
            after_refusal=rows(client,a)
            require(after_refusal==original_session, 'Rejected preflight changed existing ordinary tabs or page identities')
            report['checks'].append({'real_owned_carrier_failure_preflight_aborted':True,'existing_pages_and_engine_unchanged':True})
        report['stage'] = 'selected-super-edit'
        parent_before = native_app_identity(device)
        before = lifecycle()
        before_a, before_b = identity(before[a]), identity(before[b])
        floor = fixture.count()
        edited = dict(records[0], timezone='Asia/Tokyo')
        edit_super(edited)
        command(a, 'vybrat', id=1)
        loaded(a, tab_id=1, address=fixture.url(a, 'initial'), private=False,
               evidence=(floor, 'initial', 'Asia/Tokyo'))
        edited_receipt = observation(a, 'initial', 'Asia/Tokyo', floor)
        report['cookie_continuity']['after_timezone_edit'] = cookie_continuity(initial, edited_receipt)
        require(all(report['cookie_continuity']['after_timezone_edit'].values()),
                'Timezone edit replaced normal persistent/session cookies')
        after = lifecycle()
        require(identity(after[a])[1] != before_a[1] and identity(after[b]) == before_b,
                'Timezone edit did not restart only the selected Super')
        parent_after = native_app_identity(device)
        require((parent_after['pid'], parent_after['birth']) == (parent_before['pid'], parent_before['birth']),
                'Timezone edit restarted the whole application')
        report['stage'] = 'closed-route-context-after-timezone-edit'
        before_ids = {item['id'] for item in rows(client, a)['vkladki']}
        prepare_url = fixture.url(a, 'route-after-edit-prepare')
        floor = fixture.count(); command(a, 'novaya', adres=prepare_url)
        extra = loaded(a, address=prepare_url, private=False, new_ids=before_ids)
        observation(a, 'route-after-edit-prepare', 'Asia/Tokyo', floor)
        same_route = {'kind': 'connection', 'id': 'timezone-socks'}
        call(client, 'tab_route_set', id=a, tabId=extra['id'], route=same_route,
             expectedGeneration=extra.get('route_generation', 0), timeout=remaining())
        extra_routed = loaded(a, tab_id=extra['id'], address=prepare_url, private=False,
                              route=same_route, route_generation=extra.get('route_generation', 0) + 1,
                              replaced_browser=extra['browser_id'])
        after_route_url = fixture.url(a, 'route-after-edit')
        floor = fixture.count(); command(a, 'pereyti', id=extra_routed['id'], adres=after_route_url)
        loaded(a, tab_id=extra_routed['id'], address=after_route_url, private=False,
               browser_id=extra_routed['browser_id'], route=same_route)
        restored_route = observation(a, 'route-after-edit', 'Asia/Tokyo', floor, 'Socks')
        report['cookie_continuity']['route_after_timezone_edit'] = cookie_continuity(route_receipt, restored_route)
        require(all(report['cookie_continuity']['route_after_timezone_edit'].values()),
                'Timezone edit replaced persistent/session cookies of the closed normal SOCKS context')
        require(normal_profile_identities(a) == route_profiles_before_edit,
                'Returning to the same configured route changed its normal profile identity')
        report['checks'].append({'both_normal_contexts_persistent_and_session_cookies_preserved': True,
                                 'same_socks_connection_and_profile_identity_after_timezone_edit': True})
        command(a, 'zakryt', id=extra_routed['id']); command(a, 'vybrat', id=1)
        loaded(a, tab_id=1, address=fixture.url(a, 'initial'), private=False, absent_ids=(extra_routed['id'],))
        floor = fixture.count(); activate(b); command(b, 'obnovit', id=1)
        loaded(b, tab_id=1, address=fixture.url(b, 'initial'), private=False, evidence=(floor, 'initial', 'UTC'))
        unchanged = observation(b, 'initial', 'UTC', floor)
        require(cookie(unchanged) == cookie(neighbor), 'Timezone edit disturbed another Super profile')
        for filename in ('vkladki.json', 'sohranennye.json'):
            saved = {item['id']: item for item in json.loads((device.data / filename).read_text(encoding='utf-8'))}
            require(saved[a].get('timezone') == 'Asia/Tokyo' and saved[b].get('timezone') == 'UTC'
                    and saved[system].get('timezone', '') == '', 'Per-Super timezone did not persist independently')
        report['checks'].append({'selected_super_restart_only': True, 'application_identity_preserved': True,
                                 'normal_cookie_profile_preserved': True, 'session_cookie_preserved_on_super_restart': True,
                                 'neighbor_generation_cookie_unchanged': True})
        report['stage'] = 'private-super-create'
        private_baseline = lifecycle()
        normal_generations = {owner: identity(private_baseline[owner]) for owner in (a, b)}
        private_definition = dict(super_record(PRIVATE_OWNER, 'Timezone private Super',
                                              fixture.url(PRIVATE_OWNER, 'private-super'), private=True),
                                  timezone='Asia/Almaty')
        floor = fixture.count()
        call(client, 'otkryt', nastrojki=private_definition, timeout=remaining())
        switch_super(client, PRIVATE_OWNER, timeout=remaining())
        command(PRIVATE_OWNER, 'vybrat', id=1)
        loaded(PRIVATE_OWNER, tab_id=1, address=private_definition['adres'], private=True,
               evidence=(floor, 'private-super', 'Asia/Almaty'))
        private_initial = observation(PRIVATE_OWNER, 'private-super', 'Asia/Almaty', floor)
        private_engine = identity(lifecycle()[PRIVATE_OWNER])
        require(all(cookie_markers(private_initial)[index] != cookie_markers(normal)[index]
                    for normal in (initial, neighbor) for index in (0, 1)),
                'Private Super creation copied normal-profile cookies')
        report['stage'] = 'private-super-timezone-edit'
        floor = fixture.count()
        edit_super(dict(private_definition, timezone='Asia/Tokyo'))
        command(PRIVATE_OWNER, 'vybrat', id=1)
        loaded(PRIVATE_OWNER, tab_id=1, address=private_definition['adres'], private=True,
               evidence=(floor, 'private-super', 'Asia/Tokyo'))
        private_edited = observation(PRIVATE_OWNER, 'private-super', 'Asia/Tokyo', floor)
        report['private_super_cookie_policy'] = private_cookie_policy(private_initial, private_edited, (initial, neighbor))
        require(all(report['private_super_cookie_policy'].values()),
                'Private Super timezone restart retained private cookies or imported normal cookies')
        private_after = lifecycle()
        require(identity(private_after[PRIVATE_OWNER])[1] != private_engine[1]
                and all(identity(private_after[owner]) == generation for owner, generation in normal_generations.items()),
                'Private Super timezone edit restarted a normal Super or failed to restart itself')
        call(client, 'zakryt', id=PRIVATE_OWNER, sohranit=False, timeout=remaining())
        wait_for(lambda: not any(item['id'] == PRIVATE_OWNER for item in call(client, 'spisok', timeout=remaining())),
                 'Private Super did not actually close', remaining())
        closed_private = lifecycle()
        require(PRIVATE_OWNER not in closed_private
                and all(identity(closed_private[owner]) == generation for owner, generation in normal_generations.items()),
                'Private Super close affected normal engine generations')
        activate(a)
        report['coverage']['private_super_timezone_edit'] = 'passed'
        report['checks'].append({'private_super_almaty_to_tokyo_first_scripts': True,
                                 'private_super_session_and_persistent_cookies_reset': True,
                                 'private_super_never_imports_normal_cookies': True,
                                 'private_super_edit_preserves_normal_engine_generations': True})
        report['stage'] = 'normal-restart'
        shutdown = {}; close_for_privacy(client, device, shutdown); shutdowns.append(shutdown)
        device.stop_app()
        restart_floor = fixture.count(); client = device.start()
        activate(a, evidence=(restart_floor, 'initial', 'Asia/Tokyo'))
        restored = observation(a, 'initial', 'Asia/Tokyo', restart_floor)
        # Whole-application session-cookie policy is intentionally unchanged.
        # Only the existing persistent-cookie criterion applies across app exit.
        require(cookie(restored) == cookie(initial), 'Normal restart lost the selected profile cookies')
        activate(b, evidence=(restart_floor, 'initial', 'UTC'))
        restored_b = observation(b, 'initial', 'UTC', restart_floor)
        require(cookie(restored_b) == cookie(neighbor), 'Normal restart lost the independent neighbor profile')
        report['checks'].append({'normal_restart_restores_timezone_and_same_cookie_profiles': True})
        report['coverage'].update(window_first_inline='passed', iframe_first_inline='passed',
                                  cross_origin_iframe_level_1='passed', cross_origin_iframe_level_2='passed',
                                  dedicated_worker_first_script='passed')
        require(fixture.invalid_receipts == 0, 'Invalid fixture receipt observed')
        require(system_policy() == original_system, 'Native test changed the operating system timezone')
        shutdown = {}; close_for_privacy(client, device, shutdown); shutdowns.append(shutdown)
        report['completed'] = True; report['stage'] = 'complete'
    except Exception as error:
        report['failure_type'] = type(error).__name__
        report['error'] = str(error)[:350]
    finally:
        report['normal_shutdowns'] = [item.get('owned_exit', {}) for item in shutdowns]
        report['os_timezone_unchanged'] = system_policy() == original_system
        if fixture:
            report['receipt_count'] = fixture.count()
            report['invalid_receipt_count'] = fixture.invalid_receipts
            report['observations'] = fixture.observations()
            with fixture.lock:
                report['worker_http'] = dict(fixture.worker_requests)
                report['extended_worker_http'] = {kind: dict(value) for kind, value in fixture.extended_worker_requests.items()}
                report['worker_events'] = list(fixture.worker_events[-48:])
        if device:
            report['cef_timezone_trace'] = minimal_timezone_trace(device.data)
        for obj in (device, wm, socks, fixture):
            if obj:
                try:
                    obj.close()
                except Exception:
                    report['completed'] = False; report['cleanup_failed'] = True
        report['wall_seconds'] = round(time.monotonic() - started, 3)
        (out / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return 0 if report['completed'] else 1


def self_test():
    catalog = json.loads((pathlib.Path(__file__).resolve().parents[2] / 'desktop/src/timezoneIds.json').read_text())
    require(all(zone in catalog['ids'] for zone in EXPECTED), 'Required native fixture zones are absent from the shared catalog')
    for zone, offsets in EXPECTED.items():
        check_snapshot({'zone': zone, 'offsets': offsets}, zone, offsets)
    rejected = 0
    for observation in ({'zone': 'UTC', 'offsets': [0, 0]}, {'zone': 'Asia/Almaty', 'offsets': [0, 0]},
                        {'zone': 'Asia/Almaty', 'offsets': [-300, False]}):
        try:
            check_snapshot(observation, 'Asia/Almaty', [-300, -300])
        except AssertionError:
            rejected += 1
    require(rejected == 3, 'Timezone witness accepted a wrong zone or offset')
    trace = '\n'.join('NEXUSBRO_TIMEZONE stage=target_command browser=7 command=' + step
                      for _ in range(2) for step in ('timezone', 'autoattach', 'resume'))
    require(iframe_target_trace(trace, 7)['two_iframe_sequences_observed'], 'Two target sequences were not recognized')
    require(not iframe_target_trace(trace, 8)['two_iframe_sequences_observed'], 'Foreign browser target events were accepted')
    require(iframe_target_trace(trace + '\nNEXUSBRO_TIMEZONE stage=target_blocked browser=7 reason=fixture', 7)['blocked'],
            'Fail-closed target event was ignored')
    fixture = Fixture.__new__(Fixture)
    fixture.base, fixture.nonce = 'http://127.0.0.1:12345', 'pure-fixture'
    for frame in ('', 'same', 'cross1', 'cross2'):
        body = fixture.document(OWNERS[0], 'pure', frame, 'family')
        require(body.startswith('<!doctype html><script>const first=' + SNAPSHOT + ';'), 'Timezone sample is not the first inline statement')
    require('localhost:12345/page?' in fixture.document(OWNERS[0], 'pure'), 'First cross-origin iframe missing')
    require('frame=cross2' in fixture.document(OWNERS[0], 'pure', 'cross1', 'family'), 'Second nested cross-origin iframe missing')
    for kind in ('worker', *EXTENDED_KINDS):
        script = fixture.worker_document(kind)
        require(script.startswith('const first=' + SNAPSHOT + ';') and 'source:"worker_fetch"' in script,
                'Worker proof is not its own first-script snapshot/fetch')
    require('new SharedWorker(' in fixture.document(OWNERS[0], 'initial', extended=True)
            and 'navigator.serviceWorker.register(' in fixture.document(OWNERS[0], 'initial', extended=True)
            and 'new SharedWorker(' not in fixture.document(OWNERS[0], 'new'),
            'Extended workers escaped the bounded initial-only fixture')
    old = {'id': 2, 'browser_id': 2, 'adres': 'http://fixture.test/new', 'privatnaya': False,
           'route': {'kind': 'inherit'}, 'route_generation': 0, 'zagruzka': False}
    private = dict(old, id=3, browser_id=3, adres='http://fixture.test/private', privatnaya=True)
    wanted_private = {'address': private['adres'], 'private': True, 'new_ids': {1, 2}}
    require(matching_loaded_tab({'aktivnaya': 2, 'vkladki': [old]}, **wanted_private) is None,
            'Old active snapshot passed a pending private-tab command')
    require(matching_loaded_tab({'aktivnaya': 3, 'vkladki': [old, private]}, **wanted_private) == private,
            'Exact newly created private tab was not accepted')
    require(matching_loaded_tab({'aktivnaya': 2, 'vkladki': [old, private]}, tab_id=2, absent_ids=(3,)) is None,
            'Close acknowledgement accepted a still-present private tab')
    routed = dict(old, browser_id=4, route={'kind': 'connection', 'id': 'fixture'}, route_generation=1)
    wanted_route = {'tab_id': 2, 'route': routed['route'], 'route_generation': 1, 'replaced_browser': 2}
    require(matching_loaded_tab({'aktivnaya': 2, 'vkladki': [old]}, **wanted_route) is None,
            'Old route/browser snapshot passed a pending route command')
    require(matching_loaded_tab({'aktivnaya': 2, 'vkladki': [dict(routed, route_pending=True)]}, **wanted_route) is None,
            'Unacknowledged route snapshot was accepted')
    require(matching_loaded_tab({'aktivnaya': 2, 'vkladki': [routed]}, **wanted_route) == routed,
            'Acknowledged replacement route/browser was not accepted')
    marker_family = {'window': {'cookie': 'a' * 32, 'window_session_cookie': 'b' * 32}}
    require(all(cookie_continuity(marker_family, marker_family).values()), 'Unchanged cookie markers were not recognized')
    for field in ('cookie', 'window_session_cookie'):
        altered = {'window': dict(marker_family['window'], **{field: 'c' * 32})}
        require(not all(cookie_continuity(marker_family, altered).values()), 'A replaced cookie marker was accepted')
    try:
        cookie_markers({'window': {'cookie': 'a' * 32}})
        raise AssertionError('Missing actual session-cookie witness was accepted')
    except NativeFailure:
        pass
    require('window_session_cookie' in fixture.document(OWNERS[0], 'pure')
            and all('window_session_cookie' not in fixture.worker_document(kind) and SESSION_COOKIE not in fixture.worker_document(kind)
                    for kind in ('worker', *EXTENDED_KINDS)), 'Session-cookie fixture data escaped the document-only proof')
    private_before = {'window': {'cookie': 'c' * 32, 'window_session_cookie': 'd' * 32}}
    private_after = {'window': {'cookie': 'e' * 32, 'window_session_cookie': 'f' * 32}}
    require(all(private_cookie_policy(private_before, private_after, (marker_family,)).values()),
            'Fresh isolated private cookie markers were not recognized')
    require(not all(private_cookie_policy(private_before, private_before, (marker_family,)).values()),
            'Retaining private cookies across restart was accepted')
    require(not private_cookie_policy(private_before, marker_family, (marker_family,))['normal_cookie_copy_absent'],
            'Copying normal cookies into a private Super was accepted')
    require(PRIVATE_OWNER.startswith('pvt-') and PRIVATE_OWNER in FIXTURE_OWNERS and PRIVATE_OWNER not in OWNERS,
            'Private Super fixture identity was mixed into the normal owner loops')
    require(restart_failure_category('Не удалось подтвердить сохранение входов. private-canary') == 'cookie_custody_unconfirmed'
            and restart_failure_category('arbitrary private-canary') == 'unclassified_failure',
            'Restart failure classification retained arbitrary native error text')
    refused = restart_log_events(
        'NEXUSBRO_SUPER_RESTART phase=capture_refused engine=123 stage=cookie_reply context_ordinal=1\n'
        'NEXUSBRO_SUPER_RESTART phase=capture_refused engine=123 stage=private-canary context_ordinal=1\n'
        'NEXUSBRO_SUPER_RESTART phase=capture_refused engine=123 stage=cookie_reply context_ordinal=999\n', '', OWNERS[0])
    require(refused['cef'] == [{'phase': 'capture_refused', 'engine': 123, 'stage': 'cookie_reply', 'context_ordinal': 1}]
            and 'private-canary' not in json.dumps(refused), 'Restart refusal trace accepted arbitrary stages or unbounded context ordinals')
    jar_counts = restart_log_events(
        'NEXUSBRO_SUPER_RESTART phase=preflight_jar engine=123 context_ordinal=1 legacy=true total=2 session=1 persistent=1\n'
        'NEXUSBRO_SUPER_RESTART phase=restore_pre_jar engine=124 context_ordinal=2 legacy=false expected_total=2 expected_session=1 total=1 session=0 persistent=1\n'
        'NEXUSBRO_SUPER_RESTART phase=final_jar engine=123 context_ordinal=1 legacy=private-canary total=2 session=1 persistent=1\n', '', OWNERS[0])
    require(len(jar_counts['cef']) == 2 and jar_counts['cef'][0]['session'] == 1 and jar_counts['cef'][1]['expected_session'] == 1
            and 'private-canary' not in json.dumps(jar_counts), 'Restart jar count trace accepted invalid fields or lost numeric counts')
    import tempfile
    with tempfile.TemporaryDirectory(prefix='timezone-restart-trace-') as folder:
        data = pathlib.Path(folder)
        cef_path = data / 'cef.log'
        cef_path.write_text('NEXUSBRO_SUPER_RESTART phase=carriers_ready engine=123 normal_contexts=2\nNB-UI private-canary\n', encoding='utf-8')
        (data / 'zhurnal.log').write_text('123 ' + OWNERS[0] + ': сохранение входов перед изменением, поколение 123\nprivate-canary\n', encoding='utf-8')
        trace = RestartTrace(data, OWNERS[0], cef_path)
        trace.sample()
        cef_path.write_text('new child truncated the old log\n', encoding='utf-8')
        captured = trace.close()
        require(captured['cef'] == [{'phase': 'carriers_ready', 'engine': 123, 'normal_contexts': 2}]
                and captured['parent'] == [{'marker': 'cookie_custody_begin', 'engine': 123}]
                and 'private-canary' not in json.dumps(captured), 'Sanitized restart trace lost old facts or retained private log text')
    return {'self_test': True, 'native_execution': False, 'catalog_version': catalog['version'],
            'checks': ['fixture_zones_in_catalog', 'wrong_zone_offsets_and_boolean_rejected',
                       'owned_iframe_target_trace_and_fail_closed', 'nested_cross_origin_first_inline_construction',
                       'all_worker_kinds_own_first_snapshot_fetch_and_initial_only_extension',
                       'old_active_private_close_and_route_snapshots_rejected_until_exact_ack',
                       'persistent_and_session_cookie_replacements_or_missing_witness_rejected',
                       'private_super_cookie_retention_and_normal_cookie_import_rejected',
                       'restart_outcome_and_old_log_truncation_trace_are_sanitized']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe'); parser.add_argument('--cef'); parser.add_argument('--out')
    parser.add_argument('--self-test', action='store_true')
    options = parser.parse_args()
    if options.self_test:
        print(json.dumps(self_test())); raise SystemExit(0)
    if not all((options.exe, options.cef, options.out)):
        parser.error('Required: --exe --cef --out')
    raise SystemExit(run(options))
