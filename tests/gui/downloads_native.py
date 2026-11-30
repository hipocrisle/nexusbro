#!/usr/bin/env python3
"""GHA-only native test: the toolbar downloads indicator during a REAL slow
download held open by the fixture. Before the finish the compact address-bar
button must be visible with the real active count; one physical click on it
opens the library showing the live progress row. The unknown-length download
must stay indeterminate. No synthetic state, no JS actions on the page, no
faked progress; receipts are booleans/typed codes only."""
import argparse
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from security_native import require, wait_for
from download_fixture_target import fixture_target
from download_page_input import trusted_tile_click, wait_counter, tab_facts
from youtube_player_native import native_app_identity, native_app_identity_alive
from youtube_paired_native import (
    Device, OwnedWindowManager, rows, switch_super, click_control, Blocked,
    foreground, super_record, call, close_for_privacy,
)

CHUNK = 64 * 1024
CHUNKS = 6
CHUNK_DELAY = 0.05
KNOWN_TOTAL = CHUNK * CHUNKS


class Fixture:
    """Own loopback origin: tile page + two slow downloads held by events."""

    PATH_KINDS = {'/page.html': 'page', '/slow-known.bin': 'known',
                  '/slow-unknown.bin': 'unknown'}

    def __init__(self):
        self._server = None
        self._thread = None
        self.origin = None
        self._lock = threading.Lock()
        self._counts = {'page': 0, 'known': 0, 'unknown': 0}
        self.hold = {'known': threading.Event(), 'unknown': threading.Event()}

    def counts(self):
        with self._lock:
            return dict(self._counts)

    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path, _form = fixture_target(self.path, outer.origin)
                kind = Fixture.PATH_KINDS.get(path)
                if kind:
                    with outer._lock:
                        outer._counts[kind] += 1
                if path == '/page.html':
                    body = ('<!doctype html><meta charset="utf-8"><title>dl live</title>'
                            '<style>html,body{margin:0;background:#123456;height:100%}'
                            'a.tile{position:absolute;width:200px;height:80px;display:block;'
                            'color:#ffffff;font:16px sans-serif;text-decoration:none;padding:4px}'
                            '#known{left:40px;top:160px;background:#20c020}'
                            '#unknown{left:40px;top:280px;background:#2020c0}</style>'
                            '<a id="known" class="tile" href="/slow-known.bin">known</a>'
                            '<a id="unknown" class="tile" href="/slow-unknown.bin">unknown</a>'
                            ).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers(); self.wfile.write(body); return
                if path in ('/slow-known.bin', '/slow-unknown.bin'):
                    name = path.rsplit('/', 1)[1]
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/octet-stream')
                    self.send_header('Content-Disposition', f'attachment; filename="{name}"')
                    if name == 'slow-known.bin':
                        self.send_header('Content-Length', str(KNOWN_TOTAL))
                    self.end_headers()
                    try:
                        for _ in range(2):
                            self.wfile.write(b'x' * CHUNK); self.wfile.flush()
                            time.sleep(CHUNK_DELAY)
                        # Загрузка реально «висит» до явного отпуска тестом.
                        outer.hold['known' if 'known' in name else 'unknown'].wait(90)
                        for _ in range(CHUNKS - 2):
                            self.wfile.write(b'x' * CHUNK); self.wfile.flush()
                            time.sleep(CHUNK_DELAY)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                self.send_response(404); self.end_headers()

            def log_message(self, *args):
                return

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.origin = f'http://127.0.0.1:{self._server.server_address[1]}'
        return self.origin

    def close(self):
        for event in self.hold.values():
            event.set()
        if self._server is not None:
            self._server.shutdown(); self._server.server_close()


INDICATOR_JS = ("(()=>{const b=document.querySelector('.downloads-status');"
                "if(!b)return null;const r=b.getBoundingClientRect();"
                "return {count:parseInt(b.querySelector('b')?.textContent||'0',10),"
                "hasPercent:!!b.querySelector('i'),"
                "x:r.x+r.width/2,y:r.y+r.height/2,visible:r.width>0&&r.height>0};})()")
LIBRARY_JS = ("(()=>{const p=document.querySelector('.library-panel');if(!p)return null;"
              "const row=p.querySelector('.download-row');if(!row)return {open:true,row:false};"
              "const bar=row.querySelector('progress');"
              "return {open:true,row:true,active:!!row.querySelector('.download-status.status-active'),"
              "hasProgress:!!bar,indeterminate:!!bar&&!bar.hasAttribute('value')};})()")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', required=True)
    parser.add_argument('--cef', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    out = Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    report = {'completed': False, 'checks': {}, 'stage': 'guards'}
    fixture = Fixture(); device = wm = client = identity = None
    started = time.monotonic()

    def remaining(cap):
        left = 240 - (time.monotonic() - started)
        if left <= 0:
            raise Blocked('downloads_live_deadline')
        return min(cap, left)

    try:
        if os.environ.get('GITHUB_ACTIONS') != 'true' or sys.platform != 'linux':
            raise Blocked('gha_linux_only')
        root = Path(tempfile.mkdtemp(prefix='nb-dl-live-')).resolve(strict=True)
        exe = Path(args.exe).resolve(strict=True); cef = Path(args.cef).resolve(strict=True)
        origin = fixture.start()
        download_dir = root / 'downloads'; download_dir.mkdir()
        os.environ['NEXUSBRO_TEST_DOWNLOAD_DIR'] = str(download_dir)
        device = Device('dl-live', root / 'device', exe, cef)
        identifier = 'dl-live'
        url = origin + '/page.html'
        record = super_record(identifier, 'DL live fixture', url, proxy='')
        folder = device.data / 'profili' / identifier; folder.mkdir(parents=True)
        (folder / 'obychnye.json').write_text(json.dumps({'vkladki': [
            {'id': 1, 'adres': url, 'zagolovok': 'DL live', 'otlozhena': True}],
            'aktivnaya': 1, 'sleduyushchaya': 2}))
        for name in ('vkladki.json', 'sohranennye.json'):
            (device.data / name).write_text(json.dumps([record]))
        (device.data / 'nastrojki.json').write_text(json.dumps(
            {'avtoobnovleniya': False, 'apparatnoe_uskorenie': False, 'memory_saver': False}))
        report['stage'] = 'startup'
        client = device.start()
        wm = OwnedWindowManager(device, root / 'wm'); device.player_wm = wm
        identity = native_app_identity(device)
        switch_super(client, identifier, timeout=remaining(10))
        selected = rows(client, identifier, timeout=remaining(3))['aktivnaya']
        call(client, 'obychnaya_komanda', id=identifier,
             komanda={'deystvie': 'vybrat', 'id': selected})
        report['fixture_wake'] = 'ordinary_native_command_not_UI_acceptance'
        report['stage'] = 'tab-live'
        deadline = time.monotonic() + remaining(60)
        while time.monotonic() < deadline:
            session = rows(client, identifier, timeout=remaining(3))
            row = next((v for v in session.get('vkladki', [])
                        if v.get('id') == session.get('aktivnaya')), None) or {}
            if (row.get('browser_id', 0) > 0 and row.get('zagruzka') is not True
                    and row.get('route_pending') is not True):
                break
            time.sleep(.5)
        else:
            raise Blocked('downloads_tab_not_live')
        require(wait_counter(fixture, 'page', 1, remaining(15)) is not None,
                'Fixture page GET not observed')
        pole = None
        deadline = time.monotonic() + remaining(20)
        while time.monotonic() < deadline:
            value = client.js('(()=>{const e=document.querySelector(".pole");if(!e)return null;'
                              'const r=e.getBoundingClientRect();'
                              'return r.width>300&&r.height>200?{x:r.x,y:r.y,w:r.width,h:r.height}:null})()')
            if value:
                pole = value; break
            time.sleep(.25)
        require(pole is not None, 'CEF area (.pole) unavailable for trusted clicks')

        def owned_alive():
            return native_app_identity_alive(device, identity)

        def trusted_click(kind):
            before = fixture.counts().get(kind, 0)
            foreground(device)
            point, _ = trusted_tile_click(device, client, pole, kind, owned_alive)
            require(point is not None, 'Tile not painted or ownership lost before click')
            require(wait_counter(fixture, kind, before + 1, remaining(20)) is not None,
                    'Trusted click did not reach the fixture HTTP branch')

        def indicator():
            value = client.js(INDICATOR_JS)
            return value if isinstance(value, dict) else None

        def open_via_indicator(expect_percent):
            state = wait_for(lambda: (lambda v: v if v and v['count'] >= 1
                                      and v['visible'] else None)(indicator()),
                             'toolbar_indicator_missing', remaining(15))
            require(state['hasPercent'] is expect_percent,
                    'indicator_percent_shape_wrong')
            foreground(device)
            client.mouse(state['x'], state['y'])
            library = wait_for(lambda: (lambda v: v if v and v.get('row') else None)
                               (client.js(LIBRARY_JS)), 'library_not_opened_by_indicator',
                               remaining(10))
            require(library.get('active') is True and library.get('hasProgress') is True,
                    'library_progress_row_missing')
            return library, state

        def close_library():
            import subprocess
            env = {**os.environ, 'DISPLAY': device.display}
            subprocess.run(['xdotool', 'key', 'Escape'], env=env, check=True, timeout=5)
            wait_for(lambda: client.js(LIBRARY_JS) is None, 'library_not_closed',
                     remaining(10))

        report['stage'] = 'known-live'
        trusted_click('known')
        library, state = open_via_indicator(expect_percent=True)
        require(library.get('indeterminate') is False, 'known_size_must_show_percent')
        report['checks']['indicator_visible_before_finish'] = True
        report['checks']['indicator_click_opens_live_progress'] = True
        report['checks']['known_size_percent_shown'] = True
        close_library()
        fixture.hold['known'].set()
        target = download_dir / 'slow-known.bin'
        wait_for(lambda: target.is_file() and target.stat().st_size == KNOWN_TOTAL,
                 'known_download_not_completed', remaining(30))
        wait_for(lambda: indicator() is None, 'indicator_not_hidden_after_finish',
                 remaining(15))
        report['checks']['known_completed_and_indicator_hidden'] = True

        report['stage'] = 'unknown-live'
        trusted_click('unknown')
        library, state = open_via_indicator(expect_percent=False)
        require(library.get('indeterminate') is True, 'unknown_size_must_be_indeterminate')
        report['checks']['unknown_size_indeterminate_visible'] = True
        close_library()
        fixture.hold['unknown'].set()
        target = download_dir / 'slow-unknown.bin'
        wait_for(lambda: target.is_file() and target.stat().st_size == KNOWN_TOTAL,
                 'unknown_download_not_completed', remaining(30))
        report['stage'] = 'complete'
        report['completed'] = True
    except Exception as error:
        report['blocked_reason'] = report['stage'] + '_failed'
        report['exception_type'] = type(error).__name__
        code = str(error)
        if code and code.replace('_', '').isalnum() and len(code) <= 64:
            report['typed_code'] = code
    finally:
        report['wall_seconds'] = round(time.monotonic() - started, 3)
        os.environ.pop('NEXUSBRO_TEST_DOWNLOAD_DIR', None)
        clean = True
        if client is not None and device is not None:
            try:
                close_for_privacy(client, device, report)
            except Exception as error:
                report['exit_error'] = type(error).__name__
                clean = False
        if wm is not None:
            try:
                wm.close()
            except Exception:
                clean = False
        if device is not None:
            try:
                device.close()
            except Exception:
                clean = False
        fixture.close()
        report['cleanup_completed'] = clean and report.get('completed') is True
        (out / 'result.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=1) + '\n')
        print(json.dumps({'completed': report['completed'],
                          'stage': report['stage']}))
    return 0 if report['completed'] else 1


if __name__ == '__main__':
    sys.exit(main())
