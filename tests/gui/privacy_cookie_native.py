"""Synthetic cookie isolation regression; native execution is GitHub-only."""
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


def page(case, nonce):
    script = """(async()=>{await fetch('/receipt', {method:'POST',credentials:'include',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify({case:CASE,nonce:NONCE,executed:true})});})();"""
    script = script.replace('CASE', json.dumps(case)).replace('NONCE', json.dumps(nonce))
    return ('<!doctype html><title>SecurityNativeFixture</title><script>'+script+'</script>').encode()


def valid_receipt(value, case, nonce):
    return (type(value) is dict and set(value) == {'case', 'nonce', 'executed'}
            and value['case'] == case and value['nonce'] == nonce
            and value['executed'] is True)


def admit_receipt(value, expected, nonce, received):
    return expected not in received and valid_receipt(value, expected, nonce)


def run(args):
    checks = {k: False for k in ('guards', 'normal_seed', 'private_initial_empty',
              'private_seed', 'normal_preserved', 'private_reopen_receipt',
              'old_private_cookie_retained', 'private_reopen_empty',
              'finding_privacy_risk', 'completed', 'cleanup_failed', 'passed')}
    checks['failed'] = True
    out = pathlib.Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    device = server = worker = fresh = None
    previous_alarm = None
    try:
        if os.environ.get('GITHUB_ACTIONS') != 'true' or os.geteuid() == 0:
            raise RuntimeError('GitHub non-root only')
        if {name for _, name in socket.if_nameindex()} != {'lo'}:
            raise RuntimeError('Actual loopback-only network namespace required')
        checks['guards'] = True
        here = pathlib.Path(__file__).resolve()
        helper = next(p for p in (here.parent, here.parent.parent/'tests/gui',
                      here.parent.parent/'current-release/tests/gui') if (p/'security_native.py').is_file())
        sys.path.insert(0, str(helper))
        from security_native import Device, Client, call, super_record, wait_for
        from origin_request import canonicalize
        exe, cef = pathlib.Path(args.exe).resolve(), pathlib.Path(args.cef).resolve()
        if not exe.is_file() or not cef.is_dir():
            raise RuntimeError('Prebuilt inputs required')
        def deadline(*unused):
            raise TimeoutError('Native deadline')
        previous_alarm = signal.signal(signal.SIGALRM, deadline)
        signal.alarm(150)
        normal, private, nonce = (secrets.token_hex(24) for _ in range(3))
        name = 'SyntheticPrivacyCookie'
        cases = ('normal_seed', 'private_initial', 'private_seed', 'normal_return', 'private_reopen')
        receipts, lock = {}, threading.Lock()
        expected_case = 'normal_seed'

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *unused):
                pass

            def answer(self, status, body=b'', cookie=None):
                self.send_response(status)
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                if cookie is not None:
                    self.send_header('Set-Cookie', name+'='+cookie+'; HttpOnly; Max-Age=3600; Path=/')
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                target = canonicalize(self.path)
                case = target.removeprefix('/case/')
                if target != '/case/'+case or case not in cases:
                    self.answer(404); return
                cookie = normal if case == 'normal_seed' else private if case == 'private_seed' else None
                self.answer(200, page(case, nonce), cookie)

            def do_POST(self):
                target = canonicalize(self.path)
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if target != '/receipt' or not 0 < size <= 1024:
                        raise ValueError()
                    value = json.loads(self.rfile.read(size))
                    case = value.get('case')
                    with lock:
                        if case not in cases or not admit_receipt(value, expected_case, nonce, receipts):
                            raise ValueError()
                        receipts[case] = self.headers.get('Cookie', '')
                    self.answer(204)
                except (ValueError, TypeError, AttributeError):
                    self.answer(400)

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        fresh = tempfile.TemporaryDirectory(prefix='privacy-native-')
        device = Device('privacy', pathlib.Path(fresh.name), exe, cef)
        (device.data/'nastrojki.json').write_text(json.dumps({
            'avtoobnovleniya': False, 'memory_saver': False,
            'novaya_stranica': 'about:blank', 'vyhody': []}))
        client = device.start()
        owner = 'synthetic-cookie-super'
        base = 'http://127.0.0.1:'+str(server.server_port)+'/case/'
        def command(action, **kw):
            return call(client, 'obychnaya_komanda', id=owner,
                        komanda={'deystvie': action, **kw})
        def receive(case):
            def present():
                with lock:
                    return case in receipts
            wait_for(present, 'Missing executed cookie receipt', 12)
            with lock:
                return receipts[case]
        def loaded(case, private_flag, tab=None):
            return device.loaded(owner, address=base+case, private=private_flag, tab_id=tab)
        call(client, 'otkryt', nastrojki=super_record(owner, 'Synthetic privacy', base+'normal_seed'))
        session = loaded('normal_seed', False)
        normal_tab = session['aktivnaya']
        checks['normal_seed'] = receive('normal_seed') == name+'='+normal
        expected_case = 'private_initial'
        command('novaya_privatnaya', adres=base+'private_initial')
        session = loaded('private_initial', True)
        private_tab = session['aktivnaya']
        if len(session['vkladki']) != 2:
            raise RuntimeError('Expected exactly two ordinary tabs')
        checks['private_initial_empty'] = receive('private_initial') == ''
        # Navigation only after the new private tab is ready.
        expected_case = 'private_seed'
        device.navigate(owner, base+'private_seed')
        loaded('private_seed', True, private_tab)
        checks['private_seed'] = receive('private_seed') == name+'='+private
        expected_case = 'normal_return'
        command('vybrat', id=normal_tab)
        loaded('normal_seed', False, normal_tab)
        device.navigate(owner, base+'normal_return')
        loaded('normal_return', False, normal_tab)
        checks['normal_preserved'] = receive('normal_return') == name+'='+normal
        command('zakryt', id=private_tab)
        def last_private_closed():
            session = call(client, 'obychnye_spisok', id=owner)
            return len(session['vkladki']) == 1 and not any(t.get('privatnaya') for t in session['vkladki'])
        wait_for(last_private_closed, 'Last private tab was not closed', 12)
        expected_case = 'private_reopen'
        command('novaya_privatnaya', adres=base+'private_reopen')
        loaded('private_reopen', True)
        header = receive('private_reopen')
        checks['private_reopen_receipt'] = True
        checks['old_private_cookie_retained'] = name+'='+private in [s.strip() for s in header.split(';')]
        checks['finding_privacy_risk'] = checks['old_private_cookie_retained']
        checks['private_reopen_empty'] = header == ''
        checks['completed'] = True
        checks['passed'] = all(checks[k] for k in ('normal_seed', 'private_initial_empty',
            'private_seed', 'normal_preserved', 'private_reopen_receipt', 'private_reopen_empty'))
    except Exception:
        checks['passed'] = False
    finally:
        if previous_alarm is not None:
            signal.alarm(0)
            # Keep a separate bounded cleanup budget before restoring the handler.
        operations = []
        if device:
            operations.append(device.close)
        if server:
            operations.extend((server.shutdown, server.server_close))
        if worker:
            operations.append(lambda: worker.join(timeout=2))
        if fresh:
            operations.append(fresh.cleanup)
        cleanup_deadline = time.monotonic() + 20
        for operation in operations:
            remaining = int(cleanup_deadline - time.monotonic())
            if remaining < 1:
                checks['cleanup_failed'] = True
                break
            if previous_alarm is not None:
                signal.alarm(remaining)
            try:
                operation()
            except Exception:
                checks['cleanup_failed'] = True
            finally:
                if previous_alarm is not None:
                    signal.alarm(0)
        if previous_alarm is not None:
            signal.signal(signal.SIGALRM, previous_alarm)
        if worker and worker.is_alive():
            checks['cleanup_failed'] = True
        checks['passed'] = checks['passed'] and not checks['cleanup_failed']
        checks['failed'] = not checks['passed']
        (out/'results.json').write_text(json.dumps(checks, indent=2)+'\n')
    return 0 if checks['passed'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('exe', 'cef', 'out'):
        parser.add_argument('--'+option, required=True)
    sys.exit(run(parser.parse_args()))
