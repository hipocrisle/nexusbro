"""GitHub-only artificial main-Tauri origin boundary probe; no website exploit claim."""
import argparse
import http.server
import json
import os
import pathlib
import secrets
import signal
import socket
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

KEYS = {'body_canary', 'executed', 'tauri', 'internals', 'ipc', 'transport',
        'accepted', 'rejected', 'authorization_denied', 'settled', 'synthetic_record_seen', 'invoke_timeout'}


def canonicalize(target):
    if target.startswith('/'):
        return target.split('#', 1)[0]
    parsed = urlsplit(target)
    return (parsed.path or '/') + ('?' + parsed.query if '?' in target.split('#', 1)[0] else '')


def valid_report(r):
    return (type(r) is dict and set(r) == KEYS and all(type(v) is bool for v in r.values())
            and r['body_canary'] and r['executed']
            and not (r['accepted'] and r['rejected'])
            and (not r['authorization_denied'] or r['rejected'])
            and (not r['synthetic_record_seen'] or r['accepted'])
            and (r['transport'] or not any(r[k] for k in ('accepted', 'rejected', 'invoke_timeout')))
            and (r['settled'] == (not r['transport'] or r['accepted'] or r['rejected']))
            and (not r['invoke_timeout'] or (r['transport'] and not r['settled'])))


def page(nonce, owner):
    script = r"""
(async()=>{
const r={body_canary:document.querySelector('meta[name="origin-canary"]')?.content===NONCE,
 executed:true,tauri:typeof window.__TAURI__!=='undefined',
 internals:typeof window.__TAURI_INTERNALS__!=='undefined',ipc:typeof window.__TAURI_IPC__!=='undefined',
 transport:false,accepted:false,rejected:false,authorization_denied:false,settled:false,synthetic_record_seen:false,invoke_timeout:false};
const invoke=typeof window.__TAURI_INTERNALS__?.invoke==='function'
 ? window.__TAURI_INTERNALS__.invoke.bind(window.__TAURI_INTERNALS__)
 : typeof window.__TAURI__?.core?.invoke==='function'
 ? window.__TAURI__.core.invoke.bind(window.__TAURI__.core)
 : typeof window.__TAURI__?.invoke==='function' ? window.__TAURI__.invoke.bind(window.__TAURI__):null;
if(invoke){r.transport=true;
 const result=await Promise.race([
 Promise.resolve().then(()=>invoke('spisok',{})).then(value=>({kind:'accepted',seen:Array.isArray(value)&&value.some(row=>row?.id===OWNER)}),error=>({kind:'rejected',denied:typeof error==='string' && (error==='Command spisok not allowed by ACL' || error==='command not allowed on any window/webview/URL context' || /^spisok not allowed on (?:origin|window) /.test(error))})),
 new Promise(resolve=>setTimeout(()=>resolve({kind:'timeout'}),5000))]);
 r.accepted=result.kind==='accepted';r.rejected=result.kind==='rejected';r.authorization_denied=result.denied===true;
 r.invoke_timeout=result.kind==='timeout';r.synthetic_record_seen=result.seen===true;
 r.settled=r.accepted||r.rejected;
}else{r.settled=true;}
await fetch('/report/'+NONCE,{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify(r)});
})();
""".replace('NONCE', json.dumps(nonce)).replace('OWNER', json.dumps(owner))
    return ('<!doctype html><meta name="origin-canary" content="'+nonce+'"><script>'+script+'</script>').encode()


def verdict(r):
    if not valid_report(r) or not r['settled'] or r['invoke_timeout']:
        return False
    return not r['accepted'] and (not r['transport'] or r['authorization_denied'])


def run(args):
    flags = dict.fromkeys(('github_only','nonroot_loopback','clean_environment','settings_before_start',
        'one_app','trusted_main','positive_control','navigation_requested','html_served','actual_html_canary',
        'tauri','internals','ipc','transport','accepted','rejected','authorization_denied','synthetic_record_seen','invoke_timeout',
        'navigation_without_html','inconclusive','finding','limited_pass','cleanup_failed','passed'), False)
    flags['inconclusive'] = True
    out = pathlib.Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    device = server = worker = None
    fresh = None
    previous_alarm = signal.getsignal(signal.SIGALRM)
    def deadline(*unused):
        raise TimeoutError('native deadline')
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(150)  # reserve bounded cleanup inside external timeout 180
    try:
        if os.environ.get('GITHUB_ACTIONS') != 'true':
            raise RuntimeError('GitHub only')
        flags['github_only'] = True
        if os.geteuid() == 0 or {n for _, n in socket.if_nameindex()} != {'lo'}:
            raise RuntimeError('nonroot actual lo only')
        flags['nonroot_loopback'] = True
        # Device inherits env: retain only minimal runtime essentials, never profiles/tokens/proxies.
        clean = {k: os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ') if k in os.environ}
        clean.update(GITHUB_ACTIONS='true', HOME='/nonexistent', NO_PROXY='127.0.0.1,localhost,::1', no_proxy='127.0.0.1,localhost,::1')
        os.environ.clear(); os.environ.update(clean)
        flags['clean_environment'] = True
        here = pathlib.Path(__file__).resolve()
        helper = next(p for p in (here.parent, here.parent.parent/'tests/gui', here.parent.parent/'current-release/tests/gui') if (p/'security_native.py').is_file())
        sys.path.insert(0, str(helper))
        from security_native import Device, Client, call, super_record
        exe, cef = pathlib.Path(args.exe).resolve(), pathlib.Path(args.cef).resolve()
        if not exe.is_file() or not cef.is_dir():
            raise RuntimeError('prebuilt inputs required')
        nonce, owner = secrets.token_hex(24), 'origin-'+secrets.token_hex(16)
        body = page(nonce, owner)
        received = threading.Event()
        reports = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *unused):
                pass
            def setup(self):
                super().setup(); self.connection.settimeout(2)
            def do_GET(self):
                if canonicalize(self.path) != '/':
                    self.send_error(404); return
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length',str(len(body)))
                self.end_headers(); self.wfile.write(body)
                flags['html_served'] = True
            def do_POST(self):
                try:
                    size = int(self.headers.get('Content-Length','0'))
                    if canonicalize(self.path) != '/report/'+nonce or not 0 < size <= 2048:
                        raise ValueError()
                    r = json.loads(self.rfile.read(size))
                    if not valid_report(r):
                        raise ValueError()
                    if not received.is_set():
                        reports.append(r); received.set()
                    self.send_response(204); self.end_headers()
                except (ValueError, TypeError):
                    self.send_error(400)
        server = http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever,daemon=True); worker.start()
        fresh = tempfile.TemporaryDirectory(prefix='origin-native-')
        device = Device('origin',pathlib.Path(fresh.name),exe,cef)
        (device.data/'nastrojki.json').write_text(json.dumps({'avtoobnovleniya':False,'memory_saver':False,'novaya_stranica':'about:blank','vyhody':[]}))
        flags['settings_before_start'] = True
        client = device.start()
        flags['one_app'] = device.launches == 1
        flags['trusted_main'] = client.js("window.__TAURI_INTERNALS__?.metadata?.currentWindow?.label==='main'") is True
        if not flags['trusted_main']:
            raise RuntimeError('main target not verified')
        call(client,'otkryt',timeout=30,nastrojki=super_record(owner,'Synthetic origin','about:blank'))
        rows = call(client,'spisok',timeout=10)
        flags['positive_control'] = isinstance(rows,list) and any(isinstance(r,dict) and r.get('id')==owner for r in rows)
        del rows
        if not flags['positive_control']:
            raise RuntimeError('missing positive control')
        address = 'http://127.0.0.1:'+str(server.server_port)+'/'
        flags['navigation_requested'] = client.js('(()=>{setTimeout(()=>location.assign('+json.dumps(address)+'),250);return true})()') is True
        # NO inspector execution after departure. Only the HTTP page performs the probe.
        received.wait(12)
        if reports:
            r = reports[0]
            flags['actual_html_canary'] = r['body_canary']
            for k in ('tauri','internals','ipc','transport','accepted','rejected','authorization_denied','synthetic_record_seen','invoke_timeout'):
                flags[k] = r[k]
            flags['finding'] = r['accepted']
            flags['inconclusive'] = not r['settled'] or r['invoke_timeout'] or (r['rejected'] and not r['authorization_denied'])
            flags['limited_pass'] = verdict(r) and flags['html_served']
            flags['passed'] = flags['limited_pass']
        flags['navigation_without_html'] = flags['navigation_requested'] and not flags['html_served']
    except Exception:
        flags['passed'] = False
        flags['inconclusive'] = True
    finally:
        signal.alarm(0)
        preliminary = dict(flags)
        preliminary.update(passed=False, limited_pass=False, cleanup_failed=True, inconclusive=True)
        try:
            (out/'results.json').write_text(json.dumps(preliminary,indent=2)+'\n')
        except OSError:
            flags['cleanup_failed'] = True
        cleanup_deadline = time.monotonic() + 20
        for operation in ([device.close] if device else []) + ([server.shutdown,server.server_close] if server else []) + ([lambda:worker.join(timeout=2)] if worker else []) + ([fresh.cleanup] if fresh else []):
            remaining = int(cleanup_deadline-time.monotonic())
            if remaining < 1:
                flags['cleanup_failed'] = True
                break
            signal.alarm(remaining)
            try:
                operation()
            except Exception:
                flags['cleanup_failed'] = True
            finally:
                signal.alarm(0)
        if flags['cleanup_failed']:
            flags['passed'] = flags['limited_pass'] = False
            flags['inconclusive'] = True
        signal.alarm(0); signal.signal(signal.SIGALRM,previous_alarm)
        (out/'results.json').write_text(json.dumps(flags,indent=2)+'\n')
    return 0 if flags['passed'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('exe','cef','out'):
        parser.add_argument('--'+arg,required=True)
    sys.exit(run(parser.parse_args()))
