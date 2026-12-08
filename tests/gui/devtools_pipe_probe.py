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

    def call(self, method, params=None, timeout=18):
        identifier = self.next_id; self.next_id += 1
        wire = json.dumps({'id': identifier, 'method': method, 'params': params or {}}, separators=(',', ':')).encode() + b'\0'
        require(len(wire) <= MAX_FRAME, 'pipe_request_bound')
        view = memoryview(wire)
        while view:
            size = os.write(self.write_fd, view)
            require(size > 0, 'pipe_write_failed')
            view = view[size:]
        deadline = time.monotonic() + timeout
        events = 0
        while time.monotonic() < deadline:
            try:
                item = self.messages.get(timeout=.05)
            except queue.Empty:
                require(self.failure is None, 'pipe_reader_failed')
                continue
            if item.get('id') == identifier:
                require('error' not in item and isinstance(item.get('result'), dict), 'pipe_rpc_rejected')
                return item['result']
            require('id' not in item, 'pipe_unexpected_response')
            events += 1
            require(events <= 256, 'pipe_event_bound')
        raise AssertionError('pipe_rpc_timeout')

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
    print('Private pipe framing/bounds/child-only FD mapping self-test PASS')


def _valid_fd(fd):
    try: os.fstat(fd); return True
    except OSError: return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe'); parser.add_argument('--cef'); parser.add_argument('--out')
    parser.add_argument('--self-test', action='store_true')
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
                release.wait(timeout=12)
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
