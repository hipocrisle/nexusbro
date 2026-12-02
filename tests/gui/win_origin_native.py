"""GitHub Windows only: artificial trusted-webview navigation, not a website exploit."""
import argparse
import http.server
import json
import os
import pathlib
import secrets
import sys
import tempfile
import threading

from origin_native import page, valid_report, verdict

# Same absolute-form canonicalization contract as current-release origin_request.py.
from origin_native import canonicalize


def run(args):
    flags = dict.fromkeys(('github_windows', 'fresh_profile', 'settings_before_start',
        'trusted_main', 'positive_control', 'navigation_requested', 'html_served',
        'actual_html_canary', 'tauri', 'internals', 'ipc', 'transport', 'accepted',
        'rejected', 'authorization_denied', 'synthetic_record_seen', 'invoke_timeout', 'limited_pass',
        'cleanup_failed', 'watchdog_expired', 'passed'), False)
    out = pathlib.Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    receipt = out / 'results.json'
    # Durable FAIL before imports, application startup or any potentially blocking work.
    receipt.write_text(json.dumps(flags, indent=2)+'\n', encoding='utf-8')
    device = server = worker = fresh = None
    finished = threading.Event()
    expired = threading.Event()

    def watchdog():
        if finished.wait(150):
            return
        expired.set()
        failed = dict.fromkeys(flags, False)
        failed.update(watchdog_expired=True, cleanup_failed=True)
        try:
            receipt.write_text(json.dumps(failed, indent=2)+'\n', encoding='utf-8')
        finally:
            try:
                if device:
                    cleanup = threading.Thread(target=device.close, daemon=True)
                    cleanup.start()
                    cleanup.join(timeout=15)  # owned tree only; stop_app restores policy
            finally:
                # Preserve FAIL even if the primary thread is stuck in a native dependency.
                os._exit(1)

    try:
        if sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true':
            raise RuntimeError('disposable GitHub Windows runner required')
        flags['github_windows'] = True
        keep = ('PATH','SystemRoot','WINDIR','TEMP','TMP','COMSPEC','PATHEXT','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','LANG')
        clean = {k:os.environ[k] for k in keep if k in os.environ}
        clean.update(GITHUB_ACTIONS='true',NO_PROXY='127.0.0.1,localhost,::1',no_proxy='127.0.0.1,localhost,::1')
        os.environ.clear(); os.environ.update(clean)
        threading.Thread(target=watchdog, daemon=True).start()
        here = pathlib.Path(__file__).resolve()
        helper = next(p for p in (here.parent, here.parent.parent/'current-release/tests/gui') if (p/'security_native.py').is_file())
        sys.path.insert(0, str(helper))
        from tab_routes import WindowsDevice
        from security_native import call, super_record, wait_for
        from origin_request import canonicalize as request_target
        exe, cef = pathlib.Path(args.exe).resolve(), pathlib.Path(args.cef).resolve()
        if not exe.is_file() or not cef.is_dir():
            raise RuntimeError('prebuilt inputs required')
        nonce, owner = secrets.token_hex(24), 'origin-'+secrets.token_hex(16)
        body = page(nonce, owner)
        received, reports = threading.Event(), []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *unused):
                pass

            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def do_GET(self):
                if request_target(self.path) != '/':
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                flags['html_served'] = True

            def do_POST(self):
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if request_target(self.path) != '/report/'+nonce or not 0 < size <= 2048:
                        raise ValueError()
                    report = json.loads(self.rfile.read(size))
                    if not valid_report(report):
                        raise ValueError()
                    if not received.is_set():
                        reports.append(report)
                        received.set()
                    self.send_response(204)
                    self.end_headers()
                except (ValueError, TypeError, OSError):
                    self.send_error(400)

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=.1), daemon=True)
        worker.start()
        fresh = tempfile.TemporaryDirectory(prefix='win-origin-')
        device = WindowsDevice(pathlib.Path(fresh.name), exe, cef)
        original_close = device.close
        owned = []
        def safe_close():
            import psutil
            errors = []
            try:
                if device.app:
                    try:
                        p = psutil.Process(device.app.pid); owned.extend(p.children(recursive=True)+[p])
                    except psutil.NoSuchProcess:
                        pass
                original_close()
            except Exception:
                errors.append(True)
            finally:
                for process in owned:
                    try:
                        if process.is_running(): process.kill()
                    except psutil.NoSuchProcess: pass
                    except Exception: errors.append(True)
                _, alive = psutil.wait_procs(owned,timeout=4)
                if alive: errors.append(True)
                if device.inspector_policy:
                    try: device.inspector_policy.restore()
                    except Exception: errors.append(True)
                if device.log:
                    try: device.log.close()
                    except Exception: errors.append(True)
            if errors: raise RuntimeError('owned cleanup incomplete')
        device.close = safe_close
        flags['fresh_profile'] = True
        for k,sub in [('USERPROFILE','user'),('HOME','user'),('APPDATA','roaming'),('LOCALAPPDATA','local')]:
            d=pathlib.Path(fresh.name)/sub;d.mkdir(exist_ok=True);os.environ[k]=str(d)
        (device.data/'nastrojki.json').write_text(json.dumps({
            'avtoobnovleniya': False, 'memory_saver': False,
            'novaya_stranica': 'about:blank', 'vyhody': []}), encoding='utf-8')
        (device.data/'vkladki.json').write_text(json.dumps([
            super_record(owner, 'Synthetic origin', 'about:blank')]), encoding='utf-8')
        flags['settings_before_start'] = True
        client = device.start()
        flags['trusted_main'] = client.js("window.__TAURI_INTERNALS__?.metadata?.currentWindow?.label==='main'") is True
        if not flags['trusted_main']:
            raise RuntimeError('main target not verified')
        def positive():
            rows = call(client, 'spisok', timeout=8)
            return isinstance(rows, list) and any(isinstance(r, dict) and r.get('id') == owner for r in rows)
        flags['positive_control'] = bool(wait_for(positive, 'synthetic positive absent', timeout=12))
        address = 'http://127.0.0.1:'+str(server.server_port)+'/'
        flags['navigation_requested'] = client.js('(()=>{setTimeout(()=>{location.href='+json.dumps(address)+'},250);return true})()') is True
        # No CDP JS after departure: fixture JS invokes spisok and posts its own receipt.
        if not received.wait(12):
            raise TimeoutError('fixture receipt missing')
        report = reports[0]
        flags['actual_html_canary'] = report['body_canary']
        for key in ('tauri', 'internals', 'ipc', 'transport', 'accepted', 'rejected',
                    'authorization_denied', 'synthetic_record_seen', 'invoke_timeout'):
            flags[key] = report[key]
        flags['limited_pass'] = bool(verdict(report) and flags['html_served'] and
            flags['positive_control'] and flags['navigation_requested'])
        flags['passed'] = flags['limited_pass']
    except Exception:
        flags['passed'] = flags['limited_pass'] = False
    finally:
        # Independent cleanup steps: a device failure must not skip server shutdown.
        for operation in ([device.close] if device else []) + (
                [server.shutdown, server.server_close] if server else []) + (
                [lambda: worker.join(timeout=2)] if worker else []) + (
                [fresh.cleanup] if fresh else []):
            try:
                operation()
            except Exception:
                flags['cleanup_failed'] = True
        flags['watchdog_expired'] = expired.is_set()
        if flags['cleanup_failed'] or flags['watchdog_expired']:
            flags['passed'] = flags['limited_pass'] = False
        receipt.write_text(json.dumps(flags, indent=2)+'\n', encoding='utf-8')
        finished.set()
    return 0 if flags['passed'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('exe', 'cef', 'out'):
        parser.add_argument('--'+name, required=True)
    sys.exit(run(parser.parse_args()))
