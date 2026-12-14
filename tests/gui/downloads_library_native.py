#!/usr/bin/env python3
"""GHA-only native downloads library test (PREPARATION — not executed here).

Real CEF downloads against an own loopback HTTP fixture with slow chunked
attachments: known-length (real percent) and unknown-length (indeterminate).
No synthetic download state, no faked SUCCESS. The library opens through the
real Ctrl+J shortcut; the Open-file button is exercised only against a safe
.txt fixture through a test-local `xdg-open` shim placed first in PATH for the
spawned app process (records the argument, launches nothing). Production code
has no test bypass; the shim is purely process-environment of this fixture.

Unclosed runtime criteria handed to ROOT: real OS file associations and the
Windows explorer.exe path cannot be proven on the GHA runner by this test.
"""
import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from security_native import NativeFailure, require, wait_for
from client import Client
from download_fixture_target import fixture_target
from download_popup_probe import connect_popup, progress as popup_progress, close_panel, page_still_painted
from download_startup_facts import collect_startup_facts, owned_failure_screenshot
from download_page_input import (TILES, tile_center, url_kind, tab_facts,
    painted_tile, trusted_tile_click, wait_counter)
from youtube_player_native import native_app_identity, native_app_identity_alive
from youtube_paired_native import (
    Device, OwnedWindowManager, rows, switch_super, click_control, Blocked,
    foreground, super_record, call, close_for_privacy,
)

CHUNK = 64 * 1024
CHUNKS = 12
CHUNK_DELAY = 1.0
KNOWN_TOTAL = CHUNK * CHUNKS


class Fixture:
    """Own loopback origin: page + two slow attachment downloads."""

    PATH_KINDS = {'/page.html': 'page', '/note.txt': 'doc',
                  '/file-known.bin': 'known', '/file-unknown.bin': 'unknown'}

    def __init__(self):
        self._server = None
        self._thread = None
        self.origin = None
        self._lock = threading.Lock()
        self._counts = {'page': 0, 'doc': 0, 'known': 0, 'unknown': 0}
        self._targets = {'total':0,'origin':0,'absolute_same_origin':0,'absolute_foreign':0,'invalid':0,'unmatched_path':0}

    def counts(self):
        with self._lock:
            return dict(self._counts)

    def target_counts(self):
        with self._lock:return dict(self._targets)

    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path,form = fixture_target(self.path,outer.origin)
                kind = Fixture.PATH_KINDS.get(path)
                with outer._lock:
                    outer._targets['total']+=1;outer._targets[form]+=1
                    if kind is None:outer._targets['unmatched_path']+=1
                if kind:
                    with outer._lock:
                        outer._counts[kind] += 1
                if path == '/page.html':
                    # Три раздельные плитки фиксированных координат с уникальным
                    # RGB на известном фоне — цель одного настоящего OS-клика.
                    body = ('<!doctype html><meta charset="utf-8"><title>dl fixture</title>'
                            '<style>html,body{margin:0;background:#123456;height:100%}'
                            'a.tile{position:absolute;width:200px;height:80px;display:block;'
                            'color:#ffffff;font:16px sans-serif;text-decoration:none;padding:4px}'
                            '#doc{left:40px;top:40px;background:#c02020}'
                            '#known{left:40px;top:160px;background:#20c020}'
                            '#unknown{left:40px;top:280px;background:#2020c0}</style>'
                            '<a id="doc" class="tile" href="/note.txt">doc</a>'
                            '<a id="known" class="tile" href="/file-known.bin">known</a>'
                            '<a id="unknown" class="tile" href="/file-unknown.bin">unknown</a>'
                            ).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers(); self.wfile.write(body); return
                if path in ('/file-known.bin', '/file-unknown.bin', '/note.txt'):
                    name = path.rsplit('/', 1)[1]
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/octet-stream' if name.endswith('.bin') else 'text/plain')
                    self.send_header('Content-Disposition', f'attachment; filename="{name}"')
                    if name == 'file-known.bin':
                        self.send_header('Content-Length', str(KNOWN_TOTAL))
                    self.end_headers()
                    total = CHUNKS if name != 'note.txt' else 1
                    try:
                        for _ in range(total):
                            self.wfile.write(b'x' * (CHUNK if name != 'note.txt' else 5))
                            self.wfile.flush()
                            time.sleep(CHUNK_DELAY)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                self.send_response(404); self.end_headers()

            def log_message(self, *args):
                return

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.origin = f'http://127.0.0.1:{self._server.server_port}'
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.origin

    def close(self):
        if self._server is not None:
            self._server.shutdown(); self._server.server_close(); self._server = None


def make_opener_shim(root):
    """Test-local xdg-open: appends argv to a receipt file, launches nothing."""
    shim_dir = root / 'shim-bin'; shim_dir.mkdir(parents=True)
    receipt = root / 'opener-receipt.jsonl'
    script = shim_dir / 'xdg-open'
    script.write_text('#!/bin/sh\nprintf \'{"arg":"%s"}\\n\' "$1" >> ' + str(receipt) + '\n')
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return shim_dir, receipt


def downloads(client, super_id):
    return call(client, 'zagruzki_spisok')


STATUS_ENUM = ('Загружается', 'Приостановлена', 'Готово', 'Отменена', 'Ошибка', 'Прервана')
FILE_KINDS = {'file-known.bin': 'known', 'file-unknown.bin': 'unknown', 'note.txt': 'doc'}
WAIT_MESSAGES = {
    'Known-length download did not report real progress': 'known_progress_timeout',
    'Unknown-length download did not report unknown total': 'unknown_total_timeout',
    'Received bytes did not advance': 'received_stall_timeout',
    'note.txt did not complete with a real file': 'doc_complete_timeout',
    'file-known.bin did not complete with a real file': 'known_complete_timeout',
    'file-unknown.bin did not complete with a real file': 'unknown_complete_timeout',
    'Downloads library did not open via Ctrl+J': 'library_open_timeout',
    'Fixture page GET not observed': 'initial_page_http_not_reached',
    'CEF area (.pole) unavailable for trusted clicks': 'initial_viewport_not_ready',
    'Tile not painted or ownership lost before click': 'download_tile_paint_or_owner_missing',
    'Trusted click did not reach the fixture HTTP branch': 'download_click_http_not_reached',
    'Live download indicator missing from actual browser chrome': 'toolbar_indicator_timeout',
    'Download toolbar owner changed': 'toolbar_owner_changed',
    'Underlying page missing': 'page_blank_under_popup',
    'CEF page went blank while downloads popup was open': 'page_blank_under_popup',
    'Automatic owned downloads panel did not open': 'auto_popup_missing',
    'Real popup progressbar missing': 'popup_progressbar_missing',
    'Popup progressbar is not visible': 'popup_progressbar_not_visible',
    'Known/unknown real popup progress mismatch': 'popup_progress_kind_mismatch',
    'Visible popup percentage did not advance': 'popup_percent_stall',
    'Downloads popup does not own real focus': 'popup_focus_missing',
    'Downloads popup did not take real focus after a physical header click': 'popup_focus_after_click_missing',
    'Popup surface is not painted with its theme': 'popup_surface_not_painted',
    'Popup theme --fon2 unavailable': 'popup_theme_unavailable',
    'Popup theme --fon2 unparsable': 'popup_theme_unparsable',
    'Owned downloads popup window is not unique': 'popup_window_not_unique',
    'Owned downloads popup window is not mapped': 'popup_window_not_mapped',
    'Owned downloads popup search failed': 'popup_window_search_failed',
    'Owned downloads popup geometry query failed': 'popup_geometry_query_failed',
    'Owned popup geometry invalid': 'popup_geometry_invalid',
    'Known progress mid-range sample unavailable': 'popup_bar_sample_unavailable',
    'Known progress fill is not rasterized': 'popup_bar_fill_not_rasterized',
    'Small popup unexpectedly opened full library': 'popup_opened_full_library',
    'main_page_reconnect_failed': 'main_reconnect_failed',
}


def bounded_scalar(value):
    if type(value) in (int, float) and not isinstance(value, bool) and value == value and 0 <= value <= 10 ** 12:
        return value
    return None


def download_summary(client):
    """Санитизированный снимок записей: file_kind/status из allowlist и
    ограниченные скаляры. Никаких сырых url/path/id/name."""
    try:
        records = call(client, 'zagruzki_spisok')
    except Exception:
        return {'available': False}
    summary = []
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict):
            continue
        summary.append({
            'file_kind': FILE_KINDS.get(record.get('name'), 'other'),
            'status': record.get('status') if record.get('status') in STATUS_ENUM else 'other',
            'received': bounded_scalar(record.get('received')),
            'total': bounded_scalar(record.get('total')),
            'percent': bounded_scalar(record.get('percent')),
            'speed': bounded_scalar(record.get('speed')),
        })
    return {'available': True, 'count': len(summary), 'records': summary[:16]}


def wait_download(client, name, predicate, message, timeout=40):
    def check():
        for d in downloads(client, None):
            if d.get('name') == name and predicate(d):
                return d
        return None
    return wait_for(check, message, timeout)


def ctrl_j(client, device):
    foreground(device)
    env = {**os.environ, 'DISPLAY': device.display}
    subprocess.run(['xdotool', 'key', '--clearmodifiers', 'ctrl+j'], env=env,
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)


def initial_report():
    return {'schema': 1, 'diagnostic_only': True, 'preparation': True,
            'completed': False, 'checks': [], 'stage': 'setup',
            'open_launch': 'test_shim_only', 'real_os_associations': 'unclosed_criterion',
            'windows_explorer_path': 'unclosed_criterion', 'cleanup_completed': False}


def popup_probe_failure(message, facts):
    error = NativeFailure(message)
    error.popup_window_probe = dict(facts)
    raise error


def popup_search_match(found, facts):
    """No match is pending; ambiguous ownership and command errors are failures.

    xdotool search exits 1 with empty output/stderr when no visible match exists.
    Do not confuse that readiness observation with multiple matching windows.
    Keep raw IDs and stderr out of the report; cardinality/return code suffice.
    """
    ids = found.stdout.split()
    facts.update(search_returncode=found.returncode, matched_window_count=len(ids),
                 search_stderr_present=bool(found.stderr.strip()))
    counts = facts.setdefault('observed_match_counts', [])
    if len(ids) not in counts:
        counts.append(len(ids))
    if len(ids) > 1:
        popup_probe_failure('Owned downloads popup window is not unique', facts)
    if found.returncode not in (0, 1) or found.stderr.strip() or \
            (ids and (found.returncode != 0 or not ids[0].isdecimal())):
        popup_probe_failure('Owned downloads popup search failed', facts)
    return ids[0] if ids else None


def popup_window_rect(device, identity, allow_unmapped=False, facts=None):
    """Единственное видимое popup-окно нашего PID (xdotool по own PID и
    имени «…меню»); экранные координаты private Xvfb. Чужие окна исключены
    PID-фильтром, неуникальность — отказ."""
    if facts is None:
        facts = {}
    facts['search_attempts'] = facts.get('search_attempts', 0) + 1
    env = {**os.environ, 'DISPLAY': device.display}
    found = subprocess.run(['xdotool', 'search', '--all', '--onlyvisible',
                            '--pid', str(identity['pid']), '--name', 'меню$'],
                           env=env, capture_output=True, text=True, timeout=5)
    window = popup_search_match(found, facts)
    if window is None:
        if allow_unmapped:
            return None
        popup_probe_failure('Owned downloads popup window is not mapped', facts)
    geo = subprocess.run(['xdotool', 'getwindowgeometry', '--shell', window],
                         env=env, capture_output=True, text=True, timeout=5)
    facts.update(geometry_returncode=geo.returncode,
                 geometry_stderr_present=bool(geo.stderr.strip()))
    if geo.returncode != 0 or geo.stderr.strip():
        if allow_unmapped:
            return None
        popup_probe_failure('Owned downloads popup geometry query failed', facts)
    values = dict(line.split('=', 1) for line in geo.stdout.split() if '=' in line)
    try:
        rect = tuple(int(values[k]) for k in ('X', 'Y', 'WIDTH', 'HEIGHT'))
    except (KeyError, ValueError):
        popup_probe_failure('Owned popup geometry invalid', facts)
    if rect[2] <= 200 or rect[3] <= 100:
        popup_probe_failure('Owned popup geometry invalid', facts)
    return rect


def raster_patch(device, x, y, half=3):
    """Средний RGB малого патча реального экрана own Xvfb."""
    from PIL import ImageGrab
    img = ImageGrab.grab(bbox=(x - half, y - half, x + half + 1, y + half + 1),
                         xdisplay=device.display).convert('RGB')
    px = list(img.get_flattened_data() if hasattr(img, 'get_flattened_data') else img.getdata()); n = len(px)
    return [sum(p[i] for p in px) // n for i in range(3)]


def popup_fon2(popup):
    # The inspector can attach before PopupMenu has installed the owner's
    # palette. The initial CSS variable can even be hex, not an RGB triplet.
    raw = popup.js("""(() => {
        const root = document.documentElement;
        if (root.dataset.popup !== 'menu' || !document.querySelector('.downloads-panel')) return null;
        return root.style.getPropertyValue('--fon2').trim();
    })()""")
    if raw is None:
        return None
    import re
    match = re.fullmatch(r'rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)', raw)
    require(match is not None, 'Popup theme --fon2 unparsable')
    nums = list(map(int, match.groups()))
    require(max(nums) <= 255, 'Popup theme --fon2 out of range')
    return nums


def popup_raster_header(popup, device, identity, timeout):
    """Поверхность popup реально отрисована: центр пустого заголовка окна
    совпадает с темой --fon2 (непрорисованная белая поверхность ~245 при
    тёмной теме ~12-36 не проходит). DOM для этого недостаточен."""
    facts = {}
    def sample():
        rect = popup_window_rect(device, identity, allow_unmapped=True, facts=facts)
        if rect is None:
            return None
        x, y, w, h = rect
        expected = popup_fon2(popup)
        if expected is None:
            return None
        facts.update(expected_rgb=expected, window_rect=rect)
        k = popup.js('devicePixelRatio||1') or 1
        got = raster_patch(device, x + w // 2, y + round(16 * k))
        facts['observed_rgb'] = got
        return {'header_rgb': got, 'fon2_rgb': expected, 'window_probe': dict(facts)} if \
            max(abs(a - b) for a, b in zip(got, expected)) <= 8 else None
    try:
        return wait_for(sample, 'Popup surface is not painted with its theme', timeout)
    except Exception as error:
        error.popup_window_probe = dict(facts)
        raise


def popup_raster_known_bar(popup, device, identity, name):
    """Заливка known-бара реально нарисована: середина заполненной и пустой
    частей фактических DOM-границ progress различаются по RGB."""
    fact = popup.js(
        "(()=>{const row=Array.from(document.querySelectorAll('.downloads-panel article'))"
        ".find(e=>e.querySelector('.download-filename')?.textContent===" + json.dumps(name) + ");"
        "const p=row?.querySelector('progress');if(!p||!p.hasAttribute('value'))return null;"
        "const r=p.getBoundingClientRect();"
        "return {x:r.x,y:r.y,w:r.width,h:r.height,value:Number(p.value),k:devicePixelRatio||1}})()")
    require(fact and 0 < fact['value'] < 100, 'Known progress mid-range sample unavailable')
    x, y, w, h = popup_window_rect(device, identity)
    k = fact['k']; frac = fact['value'] / 100.0
    ymid = y + round((fact['y'] + fact['h'] / 2) * k)
    filled = raster_patch(device, x + round((fact['x'] + fact['w'] * frac * 0.5) * k), ymid)
    empty = raster_patch(device, x + round((fact['x'] + fact['w'] * (frac + (1 - frac) * 0.5)) * k), ymid)
    require(max(abs(a - b) for a, b in zip(filled, empty)) >= 24,
            'Known progress fill is not rasterized')
    return {'bar_value': fact['value'], 'bar_filled_rgb': filled, 'bar_empty_rgb': empty}


def focus_popup_physically(popup, device, identity, timeout):
    """Before testing keyboard dismissal, give the visible panel real user
    focus with one physical click on its blank header. Automatic appearance
    and progress are verified BEFORE this click, so input activation cannot
    manufacture their success. Geometry belongs to the unique owned PID;
    document.hasFocus() and physical Escape remain mandatory afterwards.
    """
    x, y, w, h = popup_window_rect(device, identity)
    k = popup.js('devicePixelRatio||1') or 1
    subprocess.run(['xdotool', 'mousemove', str(x + w // 2), str(y + round(16 * k)),
                    'click', '1'], env={**os.environ, 'DISPLAY': device.display},
                   check=True, timeout=5)
    wait_for(lambda: popup.js('document.hasFocus()') or None,
             'Downloads popup did not take real focus after a physical header click',
             timeout)


def run(args):
    report = initial_report(); device = wm = None; root = None; client = None; identity = None
    fixture = Fixture(); close_attempted = False; identifier = None; tab = None; origin = None
    out = Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=False)
    started = time.monotonic(); work_deadline = started + 240
    def remaining(cap):
        left = work_deadline - time.monotonic()
        if left <= 0: raise Blocked('downloads_work_deadline')
        return min(cap, left)
    try:
        if os.environ.get('GITHUB_ACTIONS') != 'true' or sys.platform != 'linux':
            raise Blocked('gha_linux_only')
        report['preparation'] = False  # реальный native-прогон прошёл preflight
        root = Path(tempfile.mkdtemp(prefix='nb-downloads-')).resolve(strict=True)
        exe = Path(args.exe).resolve(strict=True); cef = Path(args.cef).resolve(strict=True)
        origin = fixture.start()
        download_dir = root / 'downloads'; download_dir.mkdir()
        shim_dir, receipt = make_opener_shim(root)
        os.environ['NEXUSBRO_TEST_DOWNLOAD_DIR'] = str(download_dir)
        os.environ['PATH'] = str(shim_dir) + os.pathsep + os.environ.get('PATH', '')
        device = Device('downloads', root / 'device', exe, cef)
        identifier = 'downloads'
        url = origin + '/page.html'
        record = super_record(identifier, 'Downloads fixture', url, proxy='')
        folder = device.data / 'profili' / identifier; folder.mkdir(parents=True)
        (folder / 'obychnye.json').write_text(json.dumps({'vkladki': [{'id': 1, 'adres': url, 'zagolovok': 'DL fixture', 'otlozhena': True}], 'aktivnaya': 1, 'sleduyushchaya': 2}))
        for name in ('vkladki.json', 'sohranennye.json'):
            (device.data / name).write_text(json.dumps([record]))
        (device.data / 'nastrojki.json').write_text(json.dumps({'avtoobnovleniya': False, 'apparatnoe_uskorenie': False, 'memory_saver': False}))
        report['stage'] = 'startup'; client = device.start()
        wm = OwnedWindowManager(device, root / 'wm'); device.player_wm = wm
        identity = native_app_identity(device)
        def detach_main():
            # WebKit-инспектор держит ОДНО соединение: перед attach к popup
            # main-клиент закрывается, после — reconnect (паттерн
            # page_save_native «reuse one inspector connection at a time»).
            nonlocal client
            try: client.close()
            except Exception: pass
            client = None
        def reconnect_main():
            nonlocal client
            candidate = Client(display=device.display, port=device.inspector, page_index=0)
            try:
                require(candidate.js('window.__TAURI_INTERNALS__.metadata.currentWindow.label') == 'main',
                        'main_page_reconnect_failed')
            except Exception:
                try: candidate.close()
                except Exception: pass
                raise
            client = candidate; device.client = client
        def popup_session(body):
            # Единственное inspector-соединение на время работы с popup.
            detach_main()
            popup = None
            try:
                popup = connect_popup(device, remaining(10))
                result = body(popup)
                popup = None  # close_panel уже закрыл popup-клиент
                return result
            finally:
                if popup is not None:
                    try: popup.close()
                    except Exception: pass
                reconnect_main()
        switch_super(client, identifier, timeout=remaining(10))
        # Fixture setup uses the ordinary selection command. Download
        # acceptance below still requires the actual painted page OS clicks.
        selected = rows(client, identifier, timeout=remaining(3))['aktivnaya']
        call(client, 'obychnaya_komanda', id=identifier,
             komanda={'deystvie': 'vybrat', 'id': selected})
        report['fixture_wake'] = 'ordinary_native_command_not_UI_acceptance'
        report['stage'] = 'tab-live'
        deadline = time.monotonic() + remaining(60); tab = None
        while time.monotonic() < deadline:
            session = rows(client, identifier, timeout=remaining(3)); tab = session.get('aktivnaya')
            row = next((v for v in session.get('vkladki', []) if v.get('id') == tab), None) or {}
            if (row.get('browser_id', 0) > 0 and row.get('zagruzka') is not True
                    and row.get('route_pending') is not True):
                break
            time.sleep(.5)
        else:
            raise Blocked('downloads_tab_not_live')
        # Стартовая страница реально запрошена с fixture (счётчик own-origin).
        require(wait_counter(fixture, 'page', 1, remaining(15)) is not None,
                'Fixture page GET not observed')
        report['fixture_counters_after_load'] = fixture.counts()
        def owned_alive():
            return native_app_identity_alive(device, identity)
        pole = None
        deadline = time.monotonic() + remaining(20)
        while time.monotonic() < deadline:
            value = client.js('(()=>{const e=document.querySelector(".pole");if(!e)return null;const r=e.getBoundingClientRect();return r.width>300&&r.height>200?{x:r.x,y:r.y,w:r.width,h:r.height}:null})()')
            if value:
                pole = value; break
            time.sleep(.25)
        require(pole is not None, 'CEF area (.pole) unavailable for trusted clicks')
        def trusted_download(kind, counter_kind):
            """Один настоящий OS-клик по плитке своей страницы + факт достижения
            HTTP-ветки (счётчик fixture) + typed tab facts до/после. Без JS,
            без API-навигации, без повторов клика."""
            session = rows(client, identifier, timeout=remaining(3))
            before = tab_facts(session, tab, origin)
            report.setdefault('tab_facts', {})['before_' + kind] = before
            require(before['browser_positive'] and not before['route_pending'],
                    'Tab not ready for trusted click')
            before_count = fixture.counts().get(counter_kind, 0)
            foreground(device)
            point, _ = trusted_tile_click(device, client, pole, kind, owned_alive)
            require(point is not None, 'Tile not painted or ownership lost before click')
            reached = wait_counter(fixture, counter_kind, before_count + 1, remaining(20))
            session = rows(client, identifier, timeout=remaining(3))
            report['tab_facts']['after_' + kind] = tab_facts(session, tab, origin)
            report.setdefault('clicks', {})[kind] = {'painted': True, 'http_branch_reached': reached is not None}
            require(reached is not None, 'Trusted click did not reach the fixture HTTP branch')
        report['stage'] = 'downloads-start'
        # Проверяемая download-gesture — настоящий OS-клик по плитке своей
        # HTTP-страницы в owned CEF-регионе (не API-навигация и не JS). Каждая
        # загрузка стартует после подтверждения предыдущей; вложения реальные,
        # требование активного прогресса не ослаблено. Attachment-навигация не
        # заменяет документ страницы — плитки остаются кликабельными.
        trusted_download('doc', 'doc')
        wait_download(client, 'note.txt',
            lambda d: d.get('status') == 'Готово' and (download_dir / 'note.txt').is_file(),
            'note.txt did not complete with a real file', remaining(30))
        def first_panel(popup):
            raster = popup_raster_header(popup, device, identity, remaining(15))
            focus_popup_physically(popup, device, identity, remaining(5))
            close_panel(popup, device)
            return {'note_popup': raster}
        report.setdefault('popup_raster', []).append(popup_session(first_panel))
        def toolbar_open(expect_percent):
            def toolbar_ready():
                return client.js("(()=>{const b=document.querySelector('.downloads-status'),p=document.querySelector('.pole');if(!b||!p)return false;const r=b.getBoundingClientRect();return r.width>0&&r.height>0&&r.bottom<=p.getBoundingClientRect().top&&parseInt(b.querySelector('b')?.textContent||'0',10)>0&&Boolean(b.querySelector('i'))==="+('true' if expect_percent else 'false')+";})()") is True
            wait_for(toolbar_ready,'Live download indicator missing from actual browser chrome',remaining(10))
            require(native_app_identity_alive(device,identity),'Download toolbar owner changed')
            # Автопанель уже открылась на старте загрузки (доказывается
            # popup_progress ниже); страница под ней жива. Проба main-клиентом
            # ДО передачи единственного inspector-соединения popup-окну.
            require(page_still_painted(client,device),'Underlying page missing')
            name='file-known.bin' if expect_percent else 'file-unknown.bin'
            def observe(popup):
                first=popup_progress(popup,name,expect_percent,remaining(8))
                raster={'header':popup_raster_header(popup,device,identity,remaining(15))}
                if expect_percent:
                    wait_for(lambda:popup_progress(popup,name,True,remaining(3))['value']>first['value'],'Visible popup percentage did not advance',remaining(8))
                    raster['bar']=popup_raster_known_bar(popup,device,identity,name)
                focus_popup_physically(popup,device,identity,remaining(5))
                close_panel(popup,device)
                return raster
            report.setdefault('popup_raster', []).append(popup_session(observe))
            require(client.js('!document.querySelector(".library-panel")'),'Small popup unexpectedly opened full library')
            report['checks'].append('real_toolbar_known_progress' if expect_percent else 'real_toolbar_unknown_indeterminate')

        trusted_download('known', 'known')
        report['stage'] = 'progress-observation'
        report['downloads_before_wait'] = download_summary(client)
        active_known = wait_download(client, 'file-known.bin',
            lambda d: d.get('status') == 'Загружается' and d.get('total') == KNOWN_TOTAL and type(d.get('percent')) is int and 0 <= d['percent'] <= 100,
            'Known-length download did not report real progress', remaining(40))
        report['checks'].append('known_length_progress_real')
        toolbar_open(True)
        report['checks'].append('known_progress_visible_in_owned_popup')
        wait_download(client, 'file-known.bin',
            lambda d: d.get('status') == 'Готово' and (download_dir / 'file-known.bin').is_file(),
            'file-known.bin did not complete with a real file', remaining(60))
        trusted_download('unknown', 'unknown')
        active_unknown = wait_download(client, 'file-unknown.bin',
            lambda d: d.get('status') == 'Загружается' and type(d.get('total')) is int and d['total'] <= 0,
            'Unknown-length download did not report unknown total', remaining(40))
        report['checks'].append('unknown_length_indeterminate_state')
        toolbar_open(False)
        report['checks'].append('unknown_progress_visible_indeterminate')
        first_received = active_unknown['received']
        wait_download(client, 'file-unknown.bin',
            lambda d: (d.get('received') or 0) > first_received,
            'Received bytes did not advance', remaining(30))
        report['checks'].append('received_bytes_advance')
        report['stage'] = 'completion'
        for name in ('note.txt', 'file-known.bin', 'file-unknown.bin'):
            done = wait_download(client, name,
                lambda d: d.get('status') == 'Готово' and (download_dir / name).is_file(),
                f'{name} did not complete with a real file', remaining(60))
            require((download_dir / name).stat().st_size > 0, f'{name} file empty')
        require((download_dir / 'note.txt').stat().st_size == 5, 'note.txt size mismatch')
        require((download_dir / 'file-known.bin').stat().st_size == KNOWN_TOTAL, 'known size mismatch')
        require((download_dir / 'file-unknown.bin').stat().st_size == KNOWN_TOTAL, 'unknown size mismatch')
        report['checks'].append('real_files_completed')
        report['stage'] = 'library-ui'
        ctrl_j(client, device)
        js_ok = wait_for(lambda: client.js('!!document.querySelector(".library-panel .download-row")'),
                         'Downloads library did not open via Ctrl+J', remaining(15))
        require(js_ok, 'library_missing')
        require(client.js('!!document.querySelector(".library-panel")?.matches(":focus-within")') is True,
                'Library panel did not take real focus')
        require(client.js('!!Array.from(document.querySelectorAll(".download-actions button")).find(b=>b.textContent.trim()==="Открыть файл")'),
                'Open file button missing for finished download')
        require(client.js('!!Array.from(document.querySelectorAll(".download-actions button")).find(b=>b.textContent.trim()==="Показать в папке")'),
                'Folder button missing for finished download')
        report['checks'].append('library_rows_and_actions_real')
        report['stage'] = 'open-file-shim'
        # Точно статья note.txt: первая .download-primary может быть у .bin
        # (заблокированного политикой) — клик только по нужной записи.
        targeted = client.js('(()=>{const a=Array.from(document.querySelectorAll(".library-panel article")).find(x=>x.textContent.includes("note.txt"));const b=a?.querySelector(".download-actions .download-primary");if(!b)return false;b.setAttribute("data-nb-open-target","1");return true})()')
        require(targeted is True, 'note.txt open button not found')
        click_control(client, '[data-nb-open-target="1"]', remaining(10))
        deadline = time.monotonic() + remaining(10); opened = None
        while time.monotonic() < deadline:
            if receipt.is_file() and receipt.read_text().strip():
                opened = json.loads(receipt.read_text().strip().splitlines()[-1])['arg']; break
            time.sleep(.25)
        require(opened and Path(opened).name.endswith('.txt') and Path(opened).is_file(),
                'Open-file shim did not receive the safe txt path')
        report['checks'].append('open_file_uses_saved_safe_path')
        report['stage'] = 'record-removal'
        before = (download_dir / 'note.txt').is_file()
        targeted = client.js('(()=>{const a=Array.from(document.querySelectorAll(".library-panel article")).find(x=>x.textContent.includes("note.txt"));const b=Array.from(a?.querySelectorAll(".download-actions button")||[]).find(x=>x.textContent.includes("Убрать из списка"));if(!b)return false;b.setAttribute("data-nb-remove-target","1");return true})()')
        require(targeted is True, 'note.txt remove button not found')
        click_control(client, '[data-nb-remove-target="1"]', remaining(10))
        wait_for(lambda: not any(d['name'] == 'note.txt' for d in downloads(client, None)),
                 'Record removal did not update the list', remaining(15))
        require(before and (download_dir / 'note.txt').is_file(), 'Record removal deleted the file')
        report['checks'].append('record_removal_keeps_file')
        report['stage'] = 'isolation'
        # Реальное переключение разделов библиотеки: закладки/история не должны
        # содержать записей загрузок, а раздел загрузок — вернуться к своим.
        for section, label in (('zakladki', 'Закладки'), ('istoriya', 'История')):
            clicked = client.js('(()=>{const b=Array.from(document.querySelectorAll(".library-panel nav button")).find(x=>x.textContent.trim()===' + json.dumps(label) + ');if(!b)return false;b.click();return true})()')
            require(clicked is True, f'library section {label} unavailable')
            wait_for(lambda: client.js('!document.querySelector(".library-list")?.getAttribute("aria-busy")||document.querySelector(".library-list")?.getAttribute("aria-busy")==="false"'),
                     f'{label} section did not settle', remaining(10))
            leaked = client.js('Array.from(document.querySelectorAll(".library-list article")).some(a=>a.textContent.includes("file-known.bin")||a.textContent.includes("file-unknown.bin"))')
            require(leaked is not True, f'download records leaked into {label}')
        back = client.js('(()=>{const b=Array.from(document.querySelectorAll(".library-panel nav button")).find(x=>x.textContent.trim()==="Загрузки");if(!b)return false;b.click();return true})()')
        require(back is True, 'downloads section unavailable')
        wait_for(lambda: client.js('Array.from(document.querySelectorAll(".library-list article")).some(a=>a.textContent.includes("file-known.bin"))'),
                 'Downloads section did not restore its own records', remaining(10))
        report['checks'].append('sections_isolated_real')
        report['stage'] = 'normal-owned-exit'; close_attempted = True
        close_for_privacy(client, device, report)
        report['completed'] = True; report['stage'] = 'complete'
    except Blocked as error:
        report['blocked_reason'] = str(error)
    except Exception as error:
        # wait_for/require бросают NativeFailure (AssertionError), не Blocked —
        # раньше это терялось в generic. Фиксированные наши сообщения мапятся
        # в allowlist-коды; чужие строки не пишутся.
        message = str(error)
        report['blocked_reason'] = WAIT_MESSAGES.get(message,
            'native_assertion' if type(error).__name__ in ('NativeFailure', 'AssertionError') else 'downloads_native_unavailable')
        report['failure_type'] = type(error).__name__ if type(error).__name__ in (
            'NativeFailure', 'AssertionError', 'RuntimeError', 'OSError', 'KeyError', 'TypeError') else 'Other'
        if isinstance(getattr(error, 'popup_window_probe', None), dict):
            report['popup_window_probe'] = error.popup_window_probe
        # Точное место отказа без locals/source/URL — как в Windows-драйвере.
        import traceback
        report['exception_sites'] = [{'file': Path(frame.filename).name[:100],
            'line': frame.lineno, 'function': frame.name[:100]}
            for frame in traceback.extract_tb(error.__traceback__)[-4:]]
        try:
            if client is not None:
                report['downloads_at_failure'] = download_summary(client)
        except Exception:
            pass
    finally:
        # Preserve the reached phase even if setup fails before the first click.
        report['fixture_counters_final'] = fixture.counts()
        report['fixture_target_forms'] = fixture.target_counts()
        # Санитизированные native-факты ДО cleanup: app-N.log + profil/cef.log
        # (engine stderr, cef_dvizhok.rs:272). Только allowlisted префиксы.
        if device is not None:
            try:
                report['startup_facts'] = collect_startup_facts(device, 'downloads')
            except Exception:
                report['startup_facts'] = {'error': 'collect_failed'}
            if not report.get('completed') and client is not None and identity is not None:
                try:
                    def _identity_ok():
                        return native_app_identity_alive(device, identity)
                    _identity_ok.identity = identity
                    report['owned_failure_capture'] = owned_failure_screenshot(device, out, _identity_ok)
                except Exception:
                    report['owned_failure_capture'] = {'saved': False, 'reason': 'capture_failed'}
        if client is not None and identifier is not None and origin is not None:
            try:
                current = rows(client, identifier, timeout=3)
                report['tab_facts_final'] = tab_facts(current, current.get('aktivnaya'), origin)
            except Exception:
                report['tab_facts_unavailable'] = True
        if client is not None and not close_attempted and device is not None and device.app is not None:
            prior = report['stage']
            try:
                close_attempted = True; close_for_privacy(client, device, report)
            except Exception:
                report['normal_exit_incomplete'] = True
            report['stage'] = prior
        cleanup = True
        fixture.close()
        for obj in (device, wm):
            if obj:
                try:
                    obj.close()
                except Exception:
                    cleanup = False
        if root:
            try:
                shutil.rmtree(root)
            except OSError:
                cleanup = False
        os.environ.pop('NEXUSBRO_TEST_DOWNLOAD_DIR', None)
        receipt = report.get('app_shutdown_receipt')
        if isinstance(receipt, dict):
            report['app_shutdown_receipt'] = {key: receipt[key] for key in
                ('schema', 'complete', 'owners', 'clean', 'forced', 'unacknowledged', 'unclean', 'pending_starts')
                if key in receipt}
        report['cleanup_completed'] = cleanup
        if not cleanup: report['completed'] = False; report['blocked_reason'] = 'cleanup_failed'
        if not report.get('owned_exit', {}).get('clean_shutdown_receipt_verified'): report['completed'] = False
        report['wall_seconds'] = round(time.monotonic() - started, 3)
        from datetime import datetime, timezone
        report['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
        (out / 'result.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    return 0 if report['completed'] else 1


def self_test():
    fixture = Fixture(); origin = fixture.start(); fixture.close()
    assert origin.startswith('http://127.0.0.1:')
    root = Path(tempfile.mkdtemp(prefix='nb-shim-'))
    shim_dir, receipt = make_opener_shim(root)
    assert (shim_dir / 'xdg-open').is_file() and os.access(shim_dir / 'xdg-open', os.X_OK)
    report = initial_report()
    assert report['preparation'] is True and report['real_os_associations'] == 'unclosed_criterion'
    shutil.rmtree(root)
    return {'self_test': True, 'source_only': True, 'native_execution': False}


def self_test_popup_window_query():
    """Pure query/wait regression: no desktop, X server, HTTP or native process."""
    from types import SimpleNamespace
    from unittest.mock import patch
    done = lambda code=0, stdout='', stderr='': subprocess.CompletedProcess([], code, stdout, stderr)
    device = SimpleNamespace(display=':unused')
    identity = {'pid': 12345}
    geometry = done(stdout='X=30\nY=40\nWIDTH=420\nHEIGHT=250\n')
    checks = []
    for code in (0, 1):
        facts = {}
        with patch.object(subprocess, 'run', return_value=done(code)) as query:
            assert popup_window_rect(device, identity, allow_unmapped=True, facts=facts) is None
            query.assert_called_once()
        assert facts['matched_window_count'] == 0 and facts['search_returncode'] == code
    checks.append('zero_matches_pending_without_geometry_query')
    for result, reason, count in (
        (done(0, '101\n102\n'), 'Owned downloads popup window is not unique', 2),
        (done(2, '', 'Cannot open display'), 'Owned downloads popup search failed', 0),
        (done(1, '', 'X error'), 'Owned downloads popup search failed', 0),
        (done(1, '101'), 'Owned downloads popup search failed', 1),
        (done(0, 'not-a-window'), 'Owned downloads popup search failed', 1),
    ):
        with patch.object(subprocess, 'run', return_value=result) as query:
            try:
                popup_window_rect(device, identity, allow_unmapped=True)
                raise AssertionError('Invalid discovery was accepted')
            except NativeFailure as error:
                assert str(error) == reason
                assert error.popup_window_probe['matched_window_count'] == count
            query.assert_called_once()  # No wait/retry or selection among ambiguous matches.
    checks.append('multiple_matches_and_command_errors_fail_immediately')
    with patch.object(subprocess, 'run', return_value=done(1)):
        try:
            popup_window_rect(device, identity)
            raise AssertionError('A post-readiness probe accepted an absent window')
        except NativeFailure as error:
            assert str(error) == 'Owned downloads popup window is not mapped'
    checks.append('post_readiness_geometry_probe_remains_strict')
    # Between discovery and geometry an unmapped window is retryable only
    # during the initial bounded wait. After readiness it is a hard failure.
    vanished = done(1, '', 'No such window')
    with patch.object(subprocess, 'run', side_effect=[done(stdout='101'), vanished]):
        assert popup_window_rect(device, identity, allow_unmapped=True) is None
    with patch.object(subprocess, 'run', side_effect=[done(stdout='101'), vanished]):
        try:
            popup_window_rect(device, identity)
            raise AssertionError('Missing post-readiness geometry was accepted')
        except NativeFailure as error:
            assert str(error) == 'Owned downloads popup geometry query failed'
    for bad_geometry in (done(stdout='X=1\n'),
                         done(stdout='X=1\nY=2\nWIDTH=200\nHEIGHT=100')):
        with patch.object(subprocess, 'run', side_effect=[done(stdout='101'), bad_geometry]):
            try:
                popup_window_rect(device, identity, allow_unmapped=True)
                raise AssertionError('Invalid geometry was accepted')
            except NativeFailure:
                pass
    checks.append('geometry_errors_and_minimum_dimensions_remain_failures')
    popup = SimpleNamespace(js=lambda code: 'rgb(26,27,30)' if '--fon2' in code else 1)
    def bounded_two_samples(sample, message, timeout):
        assert timeout == 6
        assert sample() is None
        result = sample()
        require(result, message)
        return result
    palette = iter([None, 'rgb(10, 13, 17)'])
    early = SimpleNamespace(js=lambda code: next(palette) if '--fon2' in code else 1)
    with patch.object(sys.modules[__name__], 'popup_window_rect', return_value=(655,84,416,252)), \
            patch.object(sys.modules[__name__], 'raster_patch', return_value=[10, 13, 17]) as read, \
            patch.object(sys.modules[__name__], 'wait_for', side_effect=bounded_two_samples):
        assert popup_raster_header(early,device,identity,6)['fon2_rgb'] == [10,13,17]
        read.assert_called_once_with(device,863,100)
    checks.append('early_inspector_waits_for_owner_palette')
    with patch.object(subprocess, 'run', side_effect=[done(1), done(stdout='101'), geometry]) as query, \
            patch.object(sys.modules[__name__], 'raster_patch', return_value=[26, 27, 30]), \
            patch.object(sys.modules[__name__], 'wait_for', side_effect=bounded_two_samples):
        result = popup_raster_header(popup, device, identity, 6)
        assert result['window_probe']['observed_match_counts'] == [0, 1]
        assert result['window_probe']['search_attempts'] == 2
        assert query.call_args_list[0].args[0] == [
            'xdotool', 'search', '--all', '--onlyvisible', '--pid', '12345', '--name', 'меню$']
    checks.append('bounded_header_wait_accepts_later_unique_owned_mapping_then_checks_raster')
    with patch.object(subprocess, 'run', side_effect=[done(1), done(1)]), \
            patch.object(sys.modules[__name__], 'raster_patch') as raster, \
            patch.object(sys.modules[__name__], 'wait_for', side_effect=bounded_two_samples):
        try:
            popup_raster_header(popup, device, identity, 6)
            raise AssertionError('An absent popup escaped the bounded wait')
        except NativeFailure as error:
            assert str(error) == 'Popup surface is not painted with its theme'
            assert error.popup_window_probe['matched_window_count'] == 0
            assert error.popup_window_probe['search_attempts'] == 2
        raster.assert_not_called()
    with patch.object(subprocess, 'run', side_effect=[done(stdout='101'), geometry] * 2), \
            patch.object(sys.modules[__name__], 'raster_patch', return_value=[245, 245, 245]), \
            patch.object(sys.modules[__name__], 'wait_for', side_effect=bounded_two_samples):
        try:
            popup_raster_header(popup, device, identity, 6)
            raise AssertionError('An unpainted light surface passed the dark theme probe')
        except NativeFailure as error:
            assert str(error) == 'Popup surface is not painted with its theme'
            assert error.popup_window_probe['matched_window_count'] == 1
    checks.append('bounded_absence_and_wrong_raster_remain_failures_with_probe_facts')
    return {'self_test_popup_window_query': True, 'source_only': True,
            'native_execution': False, 'checks': checks}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('exe', 'cef', 'out'):
        parser.add_argument('--' + key)
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--self-test-popup-window-query', action='store_true')
    args = parser.parse_args()
    if args.self_test_popup_window_query:
        print(json.dumps(self_test_popup_window_query())); raise SystemExit(0)
    if args.self_test:
        print(json.dumps(self_test())); raise SystemExit(0)
    if not all(getattr(args, key) for key in ('exe', 'cef', 'out')):
        parser.error('Required arguments missing: --exe --cef --out')
    raise SystemExit(run(args))
