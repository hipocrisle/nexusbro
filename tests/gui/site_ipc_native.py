"""GitHub-only real CEF site probes; inspector controls only the native shell."""
import argparse
import http.server
import json
import os
import pathlib
import secrets
import socket
import sys
import tempfile
import threading
import time


def valid_report(value):
    keys = {'executed', 'tauri', 'internals', 'ipc', 'transport', 'accepted', 'rejected', 'settled', 'console_sent'}
    return (type(value) is dict and set(value) == keys
            and all(type(v) is bool for v in value.values())
            and value['executed'] and value['settled'] and value['console_sent']
            and not (value['accepted'] and value['rejected'])
            and (value['transport'] == (value['accepted'] or value['rejected'])))


def page(frame, nonce, rule, owner):
    # This script is served over HTTP and executed by CEF itself. No inspector
    # evaluates it. Only a read-only command scoped to our own Super is attempted.
    script = r"""
(async()=>{
const r={executed:true,tauri:typeof window.__TAURI__!=='undefined',
internals:typeof window.__TAURI_INTERNALS__!=='undefined',
ipc:typeof window.__TAURI_IPC__!=='undefined',transport:false,
accepted:false,rejected:false,settled:false,console_sent:false};
const invoke=typeof window.__TAURI_INTERNALS__?.invoke==='function'
 ? window.__TAURI_INTERNALS__.invoke.bind(window.__TAURI_INTERNALS__)
 : typeof window.__TAURI__?.core?.invoke==='function'
 ? window.__TAURI__.core.invoke.bind(window.__TAURI__.core):null;
if(invoke){r.transport=true;try{
 await Promise.race([invoke('zhurnal_rezki',{id:OWNER}),
 new Promise((_,reject)=>setTimeout(()=>reject(new Error('probe deadline')),2500))
 .then(()=>{},e=>{throw e;})]);r.accepted=true;
}catch(e){if(String(e).includes('probe deadline'))return;r.rejected=true;}}
console.debug('__NEXUSBRO_COSMETIC__'+JSON.stringify({[RULE]:7}));
r.console_sent=true;r.settled=true;
await fetch('/canary/'+NONCE+'/'+FRAME,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(r)});
})();
"""
    for key, value in [('OWNER', owner), ('RULE', rule), ('NONCE', nonce), ('FRAME', frame)]:
        script = script.replace(key, json.dumps(value))
    iframe = '<iframe src="/iframe"></iframe>' if frame == 'main' else ''
    return ('<!doctype html><title>SecurityNativeFixture</title>'+iframe+'<script>'+script+'</script>').encode()


def cleanup_operations(operations):
    failed = False
    for operation in operations:
        try:
            operation()
        except Exception:
            failed = True
    return failed


def run(args):
    checks = {'native_run_completed': False, 'main_canary': False, 'iframe_canary': False,
              'globals_absent': False, 'invoke_transport_observed': False,
              'readonly_command_accepted': False, 'console_counter_observed': False,
              'console_counter_changed': False, 'finding_console_statistics': False,
              'full_exploit_absence_claimed': False, 'cleanup_failed': False, 'shell_started': False,
              'super_opened': False, 'navigation_requested': False, 'loopback_namespace': False,
              'http_main_get': False, 'http_iframe_get': False, 'ordinary_session_readable': False,
              'ordinary_active_present': False, 'ordinary_url_matches': False, 'cef_initialized': False,
              'cef_error_marker': False, 'app_alive_after_probe': False,
              'bootstrap_observer': False, 'bootstrap_registered': False, 'bootstrap_deadline': False,
              'cef_renderer_terminated': False, 'cef_load_error': False, 'cef_proxy_error': False,
              'ordinary_loading': False, 'ordinary_route_pending': False, 'ordinary_lazy': False,
              'passed': False, 'failed': True}
    out = pathlib.Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    device = server = worker = None
    try:
        if os.environ.get('GITHUB_ACTIONS') != 'true':
            raise RuntimeError('GitHub only')
        if os.geteuid() == 0 or {name for _, name in socket.if_nameindex()} != {'lo'}:
            raise RuntimeError('Non-root loopback network namespace required')
        checks['loopback_namespace'] = True
        # Works both from runtime-tests/ beside current-release/ and after copying
        # into the release checkout (runtime-tests/ or tests/gui/).
        here = pathlib.Path(__file__).resolve()
        candidates = [here.parent, here.parent.parent/'tests/gui',
                      here.parent.parent/'current-release/tests/gui']
        helper = next(p for p in candidates if (p/'security_native.py').is_file())
        sys.path.insert(0, str(helper))
        from security_native import Device, Client, call, port, super_record
        from origin_request import canonicalize
        exe, cef = pathlib.Path(args.exe).resolve(), pathlib.Path(args.cef).resolve()
        if not exe.is_file() or not cef.is_dir():
            raise RuntimeError('Missing prebuilt inputs')
        nonce, owner, rule = secrets.token_hex(16), 'site-ipc-'+secrets.token_hex(8), 'synthetic-'+secrets.token_hex(12)
        reports, lock = {}, threading.Lock()

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *unused):
                pass

            def do_GET(self):
                self.path = canonicalize(self.path)
                if self.path not in ('/', '/iframe'):
                    self.send_error(404); return
                checks['http_main_get' if self.path == '/' else 'http_iframe_get'] = True
                body = page('main' if self.path == '/' else 'iframe', nonce, rule, owner)
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers(); self.wfile.write(body)

            def do_POST(self):
                self.path = canonicalize(self.path)
                frame = self.path.rsplit('/', 1)[-1]
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 2048 or self.path != '/canary/'+nonce+'/'+frame or frame not in ('main', 'iframe'):
                        raise ValueError()
                    value = json.loads(self.rfile.read(size))
                    if not valid_report(value):
                        raise ValueError()
                    with lock:
                        reports[frame] = value
                    self.send_response(204); self.end_headers()
                except (ValueError, TypeError):
                    self.send_error(400)

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever, daemon=True); worker.start()
        with tempfile.TemporaryDirectory(prefix='site-ipc-native-') as fresh:
            try:
                device = Device('site-ipc', pathlib.Path(fresh), exe, cef)
                (device.data/'nastrojki.json').write_text(json.dumps({'avtoobnovleniya':False,'memory_saver':False,'novaya_stranica':'about:blank','vyhody':[]}))
                client = device.start()
                checks['shell_started'] = True
                before = call(client, 'zhurnal_rezki', id=owner)
                address = 'http://127.0.0.1:'+str(server.server_port)+'/'
                call(client, 'otkryt', nastrojki=super_record(owner, 'Synthetic IPC', address))
                checks['super_opened'] = True
                checks['navigation_requested'] = True
                deadline = time.monotonic()+15
                while time.monotonic() < deadline:
                    with lock:
                        if set(reports) == {'main', 'iframe'}:
                            break
                    time.sleep(.1)
                with lock:
                    observed = dict(reports)
                checks['main_canary'] = 'main' in observed
                checks['iframe_canary'] = 'iframe' in observed
                if len(observed) != 2:
                    raise RuntimeError('Missing executed canary')
                checks['globals_absent'] = all(not any(r[k] for k in ('tauri','internals','ipc')) for r in observed.values())
                checks['invoke_transport_observed'] = any(r['transport'] for r in observed.values())
                checks['readonly_command_accepted'] = any(r['accepted'] for r in observed.values())
                # Give asynchronous native console routing time to update, reading
                # only our Super. A missing observable stays unverified.
                deadline = time.monotonic()+3
                while time.monotonic() < deadline:
                    after = call(client, 'zhurnal_rezki', id=owner)
                    entries = [e for e in after.get('zapisi', []) if e.get('pravilo') == rule and e.get('metod') == 'DOM']
                    if entries:
                        checks['console_counter_observed'] = True
                        checks['console_counter_changed'] = after.get('udaleny_elementy', 0) > before.get('udaleny_elementy', 0)
                        break
                    time.sleep(.1)
                checks['finding_console_statistics'] = checks['console_counter_changed']
                from canary_native import verify_secret_canaries
                secret_checks = verify_secret_canaries(device, client, owner, address.rstrip('/'))
                checks.update({'secret_' + key: value for key, value in secret_checks.items()})
                checks['native_run_completed'] = True
                checks['passed'] = checks['globals_absent'] and not checks['readonly_command_accepted'] and secret_checks['passed']
                checks['failed'] = not checks['passed']
            finally:
                if device:
                    checks['app_alive_after_probe'] = bool(device.app and device.app.poll() is None)
                    try:
                        if device.client is None:
                            raise RuntimeError('Synthetic app intentionally stopped before disk scan')
                        session = call(device.client, 'obychnye_spisok', id=owner)
                        checks['ordinary_session_readable'] = True
                        checks['ordinary_active_present'] = bool(session.get('aktivnaya'))
                        checks['ordinary_url_matches'] = any(t.get('adres') == address for t in session.get('vkladki', []))
                        checks['ordinary_loading'] = any(t.get('zagruzka', False) for t in session.get('vkladki', []))
                        checks['ordinary_route_pending'] = any(t.get('route_pending', False) for t in session.get('vkladki', []))
                        checks['ordinary_lazy'] = any(t.get('otlozhena', False) for t in session.get('vkladki', []))
                    except Exception:
                        pass
                    for logfile in device.data.glob('profili/*/cef*.log'):
                        data = logfile.read_text(errors='replace')
                        checks['bootstrap_observer'] |= 'stage=observer_ready' in data
                        checks['bootstrap_registered'] |= 'registered=true safety=early' in data
                        checks['bootstrap_deadline'] |= 'stage=deadline' in data
                        checks['cef_renderer_terminated'] |= 'renderer terminated' in data
                        checks['cef_load_error'] |= 'load_error' in data
                        checks['cef_proxy_error'] |= any(marker in data for marker in ('ERR_PROXY_CONNECTION_FAILED', 'ERR_TUNNEL_CONNECTION_FAILED'))
                        checks['cef_initialized'] |= 'cef: initialized' in data
                        checks['cef_error_marker'] |= any(marker in data for marker in ('FATAL:', 'error while loading shared libraries', 'Check failed'))

                    try:
                        device.close()
                    except Exception:
                        checks['cleanup_failed'] = True
                        checks['passed'] = False
                        checks['failed'] = True
                    finally:
                        device = None
    except Exception:
        checks['failed'] = True
        checks['passed'] = False
    finally:
        # Attempt every cleanup independently, preserving a failure receipt.
        operations = []
        if device:
            operations.append(device.close)
        if server:
            operations.extend([server.shutdown, server.server_close])
        if worker:
            operations.append(lambda: worker.join(timeout=2))
        if cleanup_operations(operations):
            checks['cleanup_failed'] = True
            checks['passed'] = False
            checks['failed'] = True
        (out/'results.json').write_text(json.dumps(checks, indent=2)+'\n')
    return 0 if checks['passed'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True)
    parser.add_argument('--cef', required=True)
    parser.add_argument('--out', required=True)
    sys.exit(run(parser.parse_args()))
