#!/usr/bin/env python3
"""Disposable CI capability diagnostic. Never a popup/product acceptance gate."""
import argparse
import base64
import hashlib
import http.server
import http.client
import urllib.parse
import json
import os
import pathlib
import queue
import secrets
import select
import subprocess
import sys
import tempfile
import threading
import time

import psutil

MAX_FRAME = 4 * 1024 * 1024


def require(value, code):
    if not value:
        raise AssertionError(code)


class Frames:
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, chunk):
        self.buffer.extend(chunk)
        result = []
        while b'\0' in self.buffer:
            index = self.buffer.index(0)
            require(0 < index <= MAX_FRAME, 'pipe_frame_bound')
            raw = bytes(self.buffer[:index])
            del self.buffer[:index + 1]
            item = json.loads(raw)
            require(isinstance(item, dict), 'pipe_frame_schema')
            result.append(item)
        require(len(self.buffer) <= MAX_FRAME, 'pipe_frame_bound')
        return result


def spawn_pipe(args, env):
    """Only the child receives FD3/4; no parent dup2/global FD mutations."""
    child_read, parent_write = os.pipe()
    parent_read, child_write = os.pipe()
    sources = []
    try:
        kwargs = dict(env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, close_fds=True)
        if sys.platform == 'win32':
            import msvcrt
            read_handle, write_handle = [msvcrt.get_osfhandle(fd) for fd in (child_read, child_write)]
            for handle in (read_handle, write_handle):
                os.set_handle_inheritable(handle, True)
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {'handle_list': [read_handle, write_handle]}
            kwargs['startupinfo'] = startup
            args = [*args, '--remote-debugging-io-pipes=' + str(read_handle & 0xffffffff) + ',' + str(write_handle & 0xffffffff)]
        else:
            import fcntl
            sources = [fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10) for fd in (child_read, child_write)]
            read_source, write_source = sources
            # Two fresh pipes ensure both low slots exist, whether owned by
            # this helper or pre-existing in the parent. They are overwritten
            # ONLY in the child, then kept across Popen's close_fds pass.
            os.fstat(3); os.fstat(4)
            def remap():
                os.dup2(read_source, 3, inheritable=True)
                os.dup2(write_source, 4, inheritable=True)
                os.close(read_source); os.close(write_source)
            kwargs.update(pass_fds=(3, 4, *sources), preexec_fn=remap, start_new_session=True)
        process = subprocess.Popen(args, **kwargs)
        return process, parent_read, parent_write
    except BaseException:
        os.close(parent_read); os.close(parent_write)
        raise
    finally:
        for fd in (child_read, child_write, *sources):
            os.close(fd)


class Pipe:
    def __init__(self, read_fd, write_fd):
        self.read_fd, self.write_fd = read_fd, write_fd
        self.messages = queue.Queue(maxsize=256)
        self.next_id = 1
        self.failure = None
        self.pending = {}
        self.events = []
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        frames = Frames()
        try:
            while True:
                chunk = os.read(self.read_fd, 65536)
                if not chunk:
                    raise EOFError()
                for item in frames.feed(chunk):
                    self.messages.put_nowait(item)
        except BaseException as error:
            self.failure = type(error).__name__

    def submit(self, method, params=None, session=None):
        require(len(self.pending)<128,'pipe_pending_bound')
        identifier=self.next_id;self.next_id+=1
        packet={'id':identifier,'method':method,'params':params or {}}
        if session is not None:packet['sessionId']=session
        wire=json.dumps(packet,separators=(',',':')).encode()+b'\0'
        require(len(wire)<=MAX_FRAME,'pipe_request_bound')
        self.pending[identifier]={'session':session,'response':None}
        view=memoryview(wire)
        while view:
            count=os.write(self.write_fd,view);require(count>0,'pipe_write_failed');view=view[count:]
        return identifier

    def pump(self, timeout=.05):
        try:item=self.messages.get(timeout=timeout)
        except queue.Empty:
            require(self.failure is None,'pipe_reader_failed');return
        if 'id' in item:
            entry=self.pending.get(item['id']);require(entry is not None,'pipe_unexpected_response')
            require(item.get('sessionId')==entry['session'],'pipe_response_session_mismatch')
            require(entry['response'] is None,'pipe_duplicate_response');entry['response']=item
        else:
            require(len(self.events)<256,'pipe_event_bound');self.events.append(item)

    def take_events(self):
        events=self.events;self.events=[];return events

    def wait(self, identifier, timeout=4):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            entry=self.pending[identifier]
            if entry['response'] is not None:
                item=self.pending.pop(identifier)['response']
                require('error' not in item and isinstance(item.get('result'),dict),'pipe_rpc_rejected')
                return item['result']
            self.pump()
        raise AssertionError('pipe_rpc_timeout')

    def call(self, method, params=None, timeout=18, session=None):
        return self.wait(self.submit(method,params,session),timeout)

    def close(self):
        for fd in (self.write_fd, self.read_fd):
            try: os.close(fd)
            except OSError: pass
        self.thread.join(timeout=2)


def owned_tree(process, identities):
    try:
        root = psutil.Process(process.pid)
        identities.update((p.pid, p.create_time()) for p in [root] + root.children(recursive=True))
    except psutil.NoSuchProcess:
        pass
    result = []
    for pid, born in list(identities):
        try:
            p = psutil.Process(pid)
            if p.create_time() == born and p.is_running(): result.append(p)
        except psutil.NoSuchProcess: pass
    return result


def listen_sample(process, identities):
    result = set()
    for p in owned_tree(process, identities):
        try:
            for c in p.net_connections(kind='tcp'):
                if c.status == psutil.CONN_LISTEN:
                    result.add((p.pid, c.laddr.port))
        except psutil.NoSuchProcess: pass
    return result


def self_test():
    frames = Frames()
    require(frames.feed(b'{"id":1,"res') == [], 'fragment_test')
    require(frames.feed(b'ult":{}}\0{"method":"event"}\0') == [{'id': 1, 'result': {}}, {'method': 'event'}], 'framing_test')
    for raw in (b'\0', b'[]\0', b' ' * (MAX_FRAME + 1)):
        try: Frames().feed(raw)
        except (AssertionError, ValueError): pass
        else: raise AssertionError('invalid_frame_accepted')
    if sys.platform != 'win32':
        before = {fd: os.fstat(fd) for fd in (3, 4) if _valid_fd(fd)}
        code = 'import os,json; b=b""\nwhile b"\\0" not in b: b+=os.read(3,4096)\nx=json.loads(b[:-1]);os.write(4,json.dumps({"id":x["id"],"result":{"owned_pipe":True}}).encode()+b"\\0")'
        p, r, w = spawn_pipe([sys.executable, '-c', code], dict(os.environ))
        pipe = Pipe(r, w)
        try:
            require(pipe.call('SyntheticTransport.selfTest', timeout=4) == {'owned_pipe': True}, 'child_fd_mapping')
            p.stdin.close(); require(p.wait(timeout=4) == 0, 'selftest_child_exit')
        finally:
            pipe.close()
            if p.poll() is None: p.kill(); p.wait()
        for fd, stat in before.items():
            current = os.fstat(fd)
            require((stat.st_dev, stat.st_ino) == (current.st_dev, current.st_ino), 'parent_fd_changed')
    mux=object.__new__(Pipe);mux.messages=queue.Queue();mux.failure=None;mux.events=[]
    mux.pending={1:{'session':None,'response':None},2:{'session':'owned-child','response':None}}
    mux.messages.put({'method':'Target.attachedToTarget','params':{'waitingForDebugger':True}})
    mux.messages.put({'id':2,'sessionId':'owned-child','result':{'second':True}})
    mux.messages.put({'id':1,'result':{'first':True}})
    require(mux.wait(1,1)=={'first':True},'mux_first_response')
    require(mux.wait(2,1)=={'second':True},'mux_retained_other_response')
    require(len(mux.take_events())==1,'mux_retained_attach_event')
    print('Private pipe framing/bounds/child-only FD mapping/multiplexer self-test PASS')


def popup_pause_probe(pipe, report):
    """Browser TAB -> nested PAGE pause handshake on the existing binary.
    No account, external origin, credentials, production data or URL rewriting.
    """
    zone='Asia/Almaty';started=time.monotonic()
    facts={'tab_attached':0,'page_attached':0,'new_tab_waiting':False,'new_page_waiting':False,
           'tab_recursive_ack':False,'new_page_timezone_ack':False,'new_page_resume_ack':False}
    report['pause_handshake']=facts
    page=None;targets=[]
    discovery_deadline=time.monotonic()+8
    while time.monotonic()<discovery_deadline:
        targets=pipe.call('Target.getTargets',{'filter':[{'type':'tab'},{'type':'page'},{'exclude':True}]},timeout=3)['targetInfos']
        page=next((target for target in targets if target.get('type')=='page' and target.get('url') in ('','about:blank')),None)
        if page:break
        time.sleep(.05)
    original={target['targetId'] for target in targets}
    facts['initial_target_types']={kind:sum(t.get('type')==kind for t in targets) for kind in ('tab','page')}
    require(page is not None,'owned_blank_page_missing')
    parent_session=pipe.call('Target.attachToTarget',{'targetId':page['targetId'],'flatten':True},timeout=3)['sessionId']
    pipe.call('Emulation.setTimezoneOverride',{'timezoneId':zone},timeout=3,session=parent_session)
    pipe.call('Target.setDiscoverTargets',{'discover':True,'filter':[{'type':'tab'},{'type':'page'},{'exclude':True}]},timeout=3)
    facts['stage']='browser_tab_autoattach'
    pipe.call('Target.setAutoAttach',{'autoAttach':True,'waitForDebuggerOnStart':True,'flatten':True,'filter':[{'type':'tab'},{'exclude':True}]},timeout=3)
    tabs={};pages=set();new_page=None
    facts['new_tab_resume_ack']=False;facts['tab_guard_before_resume']=False
    def drain():
        nonlocal new_page
        for event in pipe.take_events():
            if event.get('method')!='Target.attachedToTarget':continue
            params=event.get('params',{});info=params.get('targetInfo',{});session=params.get('sessionId')
            require(isinstance(session,str) and len(session)<=128,'attach_session_bound')
            fresh=info.get('targetId') not in original;waiting=params.get('waitingForDebugger') is True
            if info.get('type')=='tab' and session not in tabs:
                tabs[session]={'waiting':waiting,'fresh':fresh,'resumed':False};facts['tab_attached']+=1
                if fresh:facts['new_tab_waiting']=waiting
                facts['stage']='tab_recursive_page_autoattach'
                pipe.call('Target.setAutoAttach',{'autoAttach':True,'waitForDebuggerOnStart':True,'flatten':True,'filter':[{'type':'page'},{'exclude':True}]},timeout=3,session=session)
                facts['tab_recursive_ack']=True
                # Hold TAB until its nested PAGE timezone ACK. PAGE waiting=false
                # is expected when Chromium honours the enclosing TAB pause.
            elif info.get('type')=='page' and session not in pages:
                pages.add(session);facts['page_attached']+=1
                parent_tab=tabs.get(event.get('sessionId'))
                if fresh:
                    facts['new_page_waiting']=waiting;new_page=info.get('targetId')
                    require(waiting or (parent_tab and parent_tab['waiting'] and not parent_tab['resumed']),'page_without_held_parent_tab')
                facts['stage']='page_timezone_override'
                pipe.call('Emulation.setTimezoneOverride',{'timezoneId':zone},timeout=3,session=session)
                if fresh:facts['new_page_timezone_ack']=True
                if waiting:
                    facts['stage']='page_resume'
                    pipe.call('Runtime.runIfWaitingForDebugger',timeout=3,session=session)
                    if fresh:facts['new_page_resume_ack']=True
                if parent_tab and parent_tab['waiting'] and not parent_tab['resumed']:
                    if fresh:facts['tab_guard_before_resume']=True
                    facts['stage']='tab_resume_after_page_timezone'
                    pipe.call('Runtime.runIfWaitingForDebugger',timeout=3,session=event['sessionId'])
                    parent_tab['resumed']=True
                    if fresh:facts['new_tab_resume_ack']=True
    # Settle existing root TAB->PAGE attachments before asking for a new popup.
    for _ in range(8):pipe.pump(.02);drain()
    expression="""(()=>{window.__ownedPipeResults=[];addEventListener('message',e=>{if(e.data&&e.data.ownedPipeProbe===true)window.__ownedPipeResults.push({zone:e.data.zone,offset:e.data.offset,opener:e.data.opener,source:e.source===window.__ownedPipePopup,origin:e.origin===location.origin})});setTimeout(()=>{const p=window.open('about:blank','owned-private-pipe-popup','popup,width=460,height=420');window.__ownedPipePopup=p;if(p)p.document.write('<script>opener.postMessage({ownedPipeProbe:true,zone:Intl.DateTimeFormat().resolvedOptions().timeZone,offset:new Date(2026,0,1).getTimezoneOffset(),opener:!!opener},"*")</script>')},0);return 'scheduled'})()"""
    evaluate=pipe.submit('Runtime.evaluate',{'expression':expression,'returnByValue':True,'userGesture':True},parent_session)
    next_discovery=0
    while time.monotonic()-started<13:
        if time.monotonic()>=next_discovery:
            visible=pipe.call('Target.getTargets',{'filter':[{'type':'tab'},{'type':'page'},{'exclude':True}]},timeout=2)['targetInfos']
            require(len(visible)<=256,'target_discovery_bound')
            facts['fresh_target_counts']={kind:sum(t.get('type')==kind and t.get('targetId') not in original for t in visible) for kind in ('tab','page')}
            next_discovery=time.monotonic()+.2
        pipe.pump(.03);drain()
        if facts['new_tab_resume_ack']:break
    require(facts['new_tab_waiting'],'new_tab_not_observed_paused')
    require(facts['tab_guard_before_resume'] and facts['new_tab_resume_ack'],'tab_guard_or_resume_missing')
    require(facts['new_page_timezone_ack'] and (not facts['new_page_waiting'] or facts['new_page_resume_ack']),'new_page_guard_or_resume_missing')
    pipe.wait(evaluate,timeout=2)
    facts['stage']='first_script_receipt'
    proof=None
    for _ in range(20):
        response=pipe.call('Runtime.evaluate',{'expression':'window.__ownedPipeResults','returnByValue':True},timeout=2,session=parent_session)
        values=response.get('result',{}).get('value',[])
        if values:proof=values[0];break
        time.sleep(.02)
    require(isinstance(proof,dict),'popup_first_script_receipt_missing')
    require(proof.get('zone')==zone and proof.get('offset')==-300 and proof.get('opener') and proof.get('source') and proof.get('origin'),'popup_first_script_timezone_or_opener_mismatch')
    facts['first_script_zone']=proof['zone'];facts['first_script_offset']=proof['offset'];facts['opener_source_origin_verified']=True
    if new_page:pipe.call('Target.closeTarget',{'targetId':new_page},timeout=3)
    report['checks'].append('actual_TAB_PAGE_pause_timezone_ACK_first_script_and_opener')


def _valid_fd(fd):
    try: os.fstat(fd); return True
    except OSError: return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe'); parser.add_argument('--cef'); parser.add_argument('--out')
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--popup-pause', action='store_true')
    args = parser.parse_args()
    if args.self_test: self_test(); return 0
    require(os.environ.get('GITHUB_ACTIONS') == 'true', 'disposable_runner_required')
    require(args.exe and args.cef and args.out, 'required_paths_missing')
    out = pathlib.Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=False)
    report = {'schema': 1, 'diagnostic_only': True, 'product_acceptance': False, 'completed': False,
              'platform': sys.platform, 'checks': [], 'cleanup_forced': False}
    process = pipe = xvfb = server = proxy = None
    identities = set(); observed_listeners = set(); temporary = tempfile.TemporaryDirectory(prefix='nb-private-pipe-')
    code = 1
    try:
        root = pathlib.Path(temporary.name); exe = pathlib.Path(args.exe).resolve(); cef = pathlib.Path(args.cef).resolve()
        require(exe.is_file() and cef.is_dir(), 'native_files_missing')
        report['application_sha256'] = hashlib.sha256(exe.read_bytes()).hexdigest()
        release = threading.Event()
        class Origin(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                release.wait(timeout=20)
                body = b'<!doctype html><title>Owned private pipe diagnostic</title>'
                self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers()
                try: self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError): pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Origin); server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = 'http://127.0.0.1:' + str(server.server_port) + '/owned-pipe-probe'
        origin_port = server.server_port
        class Proxy(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                target = urllib.parse.urlsplit(self.path)
                if target.scheme != 'http' or target.hostname != '127.0.0.1' or target.port != origin_port:
                    self.send_error(403); return
                upstream = http.client.HTTPConnection('127.0.0.1', origin_port, timeout=16)
                try:
                    upstream.request('GET', target.path or '/')
                    response = upstream.getresponse(); body = response.read(MAX_FRAME)
                    self.send_response(response.status); self.send_header('Content-Length', str(len(body))); self.end_headers()
                    self.wfile.write(body)
                except (OSError, http.client.HTTPException): pass
                finally: upstream.close()
        proxy = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Proxy); proxy.daemon_threads = True
        threading.Thread(target=proxy.serve_forever, daemon=True).start()

        profile = root / 'profile'; profile.mkdir()
        context_key = secrets.token_hex(32)
        bootstrap = root / 'route.json'; bootstrap.write_text(json.dumps({'inherit': {'key': context_key, 'proxy': 'http://127.0.0.1:' + str(proxy.server_port), 'allow_non_proxied_udp': False}, 'bindings': []}))
        env = {**os.environ, 'CEF_PATH': str(cef), 'NEXUSBRO_TEST_DATA': str(root / 'data'), 'NEXUSBRO_PROBA': '0'}
        if sys.platform == 'win32': env['PATH'] = str(cef) + os.pathsep + env.get('PATH', '')
        else:
            env.update(LD_LIBRARY_PATH=str(cef), HOME=str(root / 'home'), XDG_CONFIG_HOME=str(root / 'config'), XDG_CACHE_HOME=str(root / 'cache'))
            r, w = os.pipe()
            try:
                xvfb = subprocess.Popen(['Xvfb', '-displayfd', str(w), '-screen', '0', '1024x768x24', '-nolisten', 'tcp', '-noreset'], pass_fds=(w,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                os.close(w); w = None
                require(select.select([r], [], [], 15)[0], 'xvfb_timeout')
                display = os.read(r, 32).decode().strip(); require(display.isdigit(), 'xvfb_display_invalid'); env['DISPLAY'] = ':' + display
            finally:
                os.close(r)
                if w is not None: os.close(w)
        native_args = [str(exe), '--nb-dvizhok', '--nb-cookie-probe', '--user-data-dir=' + str(profile), '--nb-route-bootstrap=' + str(bootstrap), '--remote-debugging-pipe']
        process, read_fd, write_fd = spawn_pipe(native_args, env)
        pipe = Pipe(read_fd, write_fd)
        plan = {'key': base64.b64encode(secrets.token_bytes(32)).decode(), 'scope': {'profile_key': hashlib.sha256(b'owned-pipe-probe').hexdigest(), 'context_key': context_key, 'generation': 1, 'attempt': 1}, 'sealed': None, 'url': url}
        process.stdin.write(json.dumps(plan).encode() + b'\n'); process.stdin.flush()
        before = listen_sample(process, identities); observed_listeners.update(before)
        version = pipe.call('Browser.getVersion')
        require(isinstance(version.get('product'), str) and isinstance(version.get('protocolVersion'), str), 'browser_version_schema')
        report['checks'].append('actual_browser_getVersion_response')
        if args.popup_pause:popup_pause_probe(pipe,report)
        deadline = time.monotonic() + 10; target = None
        while time.monotonic() < deadline:
            observed_listeners.update(listen_sample(process, identities))
            targets = pipe.call('Target.getTargets', timeout=6).get('targetInfos')
            require(isinstance(targets, list) and len(targets) <= 256, 'target_list_schema')
            target = next((t for t in targets if t.get('type') == 'page' and t.get('url') == url), None)
            if target is None: target = next((t for t in targets if t.get('type') == 'page' and t.get('url') in ('', 'about:blank')), None)
            if target: break
            time.sleep(.05)
        require(target is not None and isinstance(target.get('targetId'), str) and len(target['targetId']) <= 128, 'owned_probe_target_missing')
        report['checks'].append('actual_owned_process_page_target_enumerated')
        if not args.popup_pause:
            pipe.call('Target.autoAttachRelated', {'targetId': target['targetId'], 'waitForDebuggerOnStart': False})
            report['checks'].append('browser_only_Target_autoAttachRelated_ack')
        after = listen_sample(process, identities); observed_listeners.update(after)
        report['tcp_listener_observation'] = {'before_count': len(before), 'after_count': len(after), 'observed_count': len(observed_listeners), 'owned_process_identities': len(identities)}
        require(not observed_listeners, 'owned_native_tcp_listener_present')
        report['checks'].append('owned_native_tree_has_no_TCP_LISTEN_before_or_after_pipe_calls')
        report['completed'] = True; code = 0
        release.set()
        try: process.wait(timeout=22)
        except subprocess.TimeoutExpired: pass
    except BaseException as error:
        report['failure_type'] = type(error).__name__
        report['failure_code'] = str(error) if isinstance(error, AssertionError) else 'native_pipe_diagnostic_error'
    finally:
        if process:
            alive = owned_tree(process, identities)
            if process.poll() is None or alive:
                report['cleanup_forced'] = True
                for p in reversed(alive):
                    try: p.kill()
                    except psutil.NoSuchProcess: pass
                if process.poll() is None: process.kill()
                process.wait(timeout=10)
                psutil.wait_procs(alive, timeout=5)
            report['native_exit_code'] = process.returncode
            report['owned_tree_gone'] = not owned_tree(process, identities)
            if not report['owned_tree_gone']: report['completed'] = False; code = 1
            try: process.stdin.close()
            except OSError: pass
        if pipe: pipe.close()
        if proxy: proxy.shutdown(); proxy.server_close()
        if server: server.shutdown(); server.server_close()
        if xvfb: xvfb.terminate(); xvfb.wait(timeout=5)
        temporary.cleanup()
        (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({'completed': report['completed'], 'diagnostic_only': True, 'cleanup_forced': report['cleanup_forced']}))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
