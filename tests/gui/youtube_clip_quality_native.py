#!/usr/bin/env python3
"""GHA-Windows-only native DIAGNOSTIC for the owner clip Qmw2fD-bj1g on the
EXISTING v27 package (no desktop build). One physical Play on the default
VP9 quality, ten seconds of typed observation, one physical quality Down to
the last (AV1) entry when the layout matches the predeclared contract, one
physical Play if paused, ten more seconds. No JS actions inside CEF, no
synthetic clicks, no seeks, no cookies/accounts; the packaged pinned sidecar
does the real anonymous extraction. This is a diagnostic: diagnostic_only is
always true, acceptance_passed always false, vp9_playing/av1_playing are
separate facts, and completed additionally requires a normal owned exit.
Only fixed public identifiers and bounded scalars are recorded - never
signed URLs, headers, raw stderr, screens or page names. youtube-result
receipts are captured by a listener registered BEFORE the light command
(paired_native semantics: monotonic buffer, never reset) and mapped to a
fixed error enum; raw error text never leaves the process."""
import argparse
import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from security_native import call, require, wait_for, super_record
from tab_routes import WindowsDevice, switch_super, rows
from youtube_player_native import observe, physical
from youtube_features_native import focus_control, keys, input_observation
from youtube_paired_native import close_for_privacy, Blocked

VIDEO_ID = 'Qmw2fD-bj1g'
WATCH_URL = 'https://www.youtube.com/watch?v=' + VIDEO_ID
SUPER = 'features-a'  # hardcoded target of the reused focus/snapshot helpers
OBSERVE_SECONDS = 10
WALL_BUDGET = 180  # work budget; cleanup adds up to ~60s of helper-bounded exit

SAFE_CODE = re.compile(r'^[a-z0-9_]{1,48}$')
# Exact fixed strings from the shipped light path (primary sources at 478aea1:
# cef_vkladki.rs YoutubeLight guards + YoutubeReady, youtube_light_jobs.rs
# sidecar_error/constants, cef_youtube.rs open_webm). Raw text never enters
# the report; only the enum below does.
LIGHT_ERROR_ENUM = {
    "Вкладка занята": "tab_busy",
    "Сначала откройте вкладку": "tab_not_live",
    "Документ недоступен": "document_unavailable",
    "Документ вкладки недоступен": "document_unavailable",
    "Дождитесь завершения перехода": "document_not_ready",
    "Нужна ссылка на одно видео YouTube": "video_url_unavailable",
    "Путь вкладки недоступен": "route_unavailable",
    "Путь вкладки изменился": "route_changed",
    "Компоненты YouTube недоступны": "components_unavailable",
    "Некорректный запрос извлечения видео": "invalid_input",
    "Извлечение уже выполняется или достигнут лимит задач": "extraction_busy",
    "Не удалось запустить извлечение видео": "extraction_start_failed",
    "Проверенные компоненты извлечения недоступны": "invalid_components",
    "Путь видео недоступен": "invalid_route",
    "Извлечение отменено": "cancelled",
    "Ответ извлечения превышает лимит": "output_limit",
    "Истекло время извлечения": "timed_out",
    "Завершение помощника не подтверждено; задача остаётся защищённой до закрытия процесса браузера": "cleanup_unknown",
    "Компоненты лёгкого режима несовместимы": "unsupported_invocation",
    "Сервер отклонил запрос видео (403)": "http_forbidden",
    "Сервис ограничил частоту запросов; повторите позже": "rate_limited",
    "Не удалось проверить защищённое соединение с видеосервисом": "tls_failure",
    "YouTube потребовал дополнительную проверку. Используйте обычный режим.": "challenge_required",
    "Видео недоступно для анонимного просмотра": "video_unavailable",
    "Источник отклонил параметры запроса видео": "http_bad_request",
    "Видео не найдено": "http_not_found",
    "Видеосервис временно недоступен": "http_server_error",
    "Соединение с видеосервисом прервано": "network_failure",
    "Не удалось обработать проверку видеосервиса": "challenge_solver_unavailable",
    "Подходящий формат видео недоступен": "format_unavailable",
    "Компонент обработки видео недоступен": "ffmpeg_unavailable",
    "Не удалось извлечь публичные данные видео": "extraction_failure",
    "Видео недоступно для анонимного извлечения": "process_failed",
    "Не удалось получить публичные данные видео": "process_failed",
    "Поддерживаемые прямые форматы видео не найдены": "no_supported_formats",
    "Не удалось безопасно прочитать данные видео": "parse_failure",
    "Подготовка видео отменена": "cancelled",
    "Завершение помощника не подтверждено. Подготовка остановлена; закройте супервкладку.": "cleanup_unknown_latched",
    "Нет подходящих WebM дорожек для лёгкого плеера": "webm_tracks_unavailable",
    "Контекст вкладки недоступен": "context_unavailable",
    "Не удалось подготовить внутренний плеер": "player_prepare_failed",
    "Не удалось открыть внутренний плеер": "player_open_failed",
    "Плеер занят": "player_busy",
    "Плеер закрыт": "player_closed",
    "Плеер уже закрыт": "player_closed",
    "Не удалось подготовить видео": "config_prepare_failed",
}
ERROR_CLASS = {}
for _class, _codes in {
    'url_mismatch': ('document_not_ready', 'document_unavailable',
                     'video_url_unavailable'),
    'guard': ('tab_busy', 'tab_not_live', 'route_unavailable', 'route_changed',
              'invalid_input', 'extraction_busy'),
    'component': ('components_unavailable', 'invalid_components',
                  'unsupported_invocation', 'ffmpeg_unavailable',
                  'extraction_start_failed'),
    'challenge': ('challenge_required', 'challenge_solver_unavailable'),
    'network': ('http_forbidden', 'http_bad_request', 'http_not_found',
                'http_server_error', 'rate_limited', 'tls_failure',
                'network_failure'),
    'extraction': ('timed_out', 'output_limit', 'format_unavailable',
                   'extraction_failure', 'process_failed',
                   'no_supported_formats', 'parse_failure', 'video_unavailable',
                   'invalid_route'),
    'player': ('webm_tracks_unavailable', 'context_unavailable',
               'player_prepare_failed', 'player_open_failed', 'player_busy',
               'player_closed', 'config_prepare_failed'),
    'lifecycle': ('cancelled', 'cleanup_unknown', 'cleanup_unknown_latched'),
}.items():
    for _code in _codes:
        ERROR_CLASS[_code] = _class


class LightFailure(Exception):
    """Typed light-path refusal/failure; carries only fixed-vocabulary facts."""

    def __init__(self, failure):
        super().__init__('light_' + failure['phase'] + '_' + failure['code'])
        self.failure = failure


def typed(value):
    return isinstance(value, str) and 0 < len(value) <= 96 and value.isascii() \
        and all(c.isalnum() or c == '_' for c in value)


BOOL_FIELDS = ('configured', 'playing', 'video_paused', 'audio_paused', 'hidden')
# video_error/audio_error/video_network/video_ready are OPTIONAL: the P1 probe
# (Root 4213bc7) emits them as bounded ints; the packaged v27 player does not,
# and safe_state simply omits absent fields, so both binaries stay readable.
NUM_FIELDS = ('position', 'audio_position', 'duration', 'decoded', 'dropped',
              'video_width', 'video_height', 'quality_index', 'quality_count',
              'skew', 'video_error', 'audio_error', 'video_network',
              'video_ready')


def safe_state(state):
    """Strict whitelist: booleans stay booleans, numbers must be finite;
    anything else is dropped instead of being recorded unfiltered."""
    clean = {}
    for key in BOOL_FIELDS:
        if type(state.get(key)) is bool:
            clean[key] = state[key]
    for key in NUM_FIELDS:
        value = state.get(key)
        if type(value) in (int, float) and math.isfinite(value):
            clean[key] = value
    return clean


def decode_probe(client, tab, deadline_left):
    """Readonly native decode observation; shape-checked like the working
    features fixture. Returns bounded facts or a typed unavailable marker."""
    try:
        client.js('window.__decodeObserved=[];true')
        call(client, 'obychnaya_komanda', id=SUPER,
             komanda={'deystvie': 'youtube_decode_snapshot', 'id': tab,
                      'video_id': VIDEO_ID})
        event = wait_for(
            lambda: client.js('window.__decodeObserved.find(e=>e.super_id==='
                              + json.dumps(SUPER) + '&&e.data?.id==='
                              + str(tab) + ')||null'),
            'decode_receipt_missing', min(10, deadline_left()))
        data = event.get('data', {})
        state = data.get('state')
        if isinstance(state, dict):
            facts = {}
            for key in ('codec', 'decoder', 'decode_mode'):
                if typed(state.get(key)):
                    facts[key] = state[key]
            if type(state.get('platform_decoder')) is bool:
                facts['platform_decoder'] = state['platform_decoder']
            if type(state.get('video_pipelines')) is int:
                facts['video_pipelines'] = state['video_pipelines']
            return facts or {'observed': False}
        code = data.get('code')
        return {'observed': False, 'code': code if typed(code) else 'unavailable'}
    except Exception:
        return {'observed': False}


def observe_window(client, tab, seconds, deadline_left):
    """Bounded typed observation: scalars only, no width/height requirements."""
    samples = []
    began = time.monotonic()
    while time.monotonic() - began < seconds and deadline_left() > 0:
        state = safe_state(observe(client, SUPER, tab))
        samples.append(state)
        time.sleep(1.0)
    first = samples[0] if samples else {}
    last = samples[-1] if samples else {}
    positions = [s.get('position') for s in samples
                 if type(s.get('position')) in (int, float)]
    playing_samples = sum(1 for s in samples if s.get('playing') is True)
    decoded_first = first.get('decoded') if type(first.get('decoded')) is int else None
    decoded_last = last.get('decoded') if type(last.get('decoded')) is int else None
    return {
        'samples': len(samples),
        'playing_samples': playing_samples,
        'position_delta': round(positions[-1] - positions[0], 3) if len(positions) >= 2 else None,
        'decoded_delta': (decoded_last - decoded_first)
        if decoded_first is not None and decoded_last is not None else None,
        'last': last,
    }


def result_events(client, tab, since):
    """NEW youtube-result receipts for this tab since the monotonic index
    (paired_native semantics: the buffer is NEVER reset, so asynchronous
    failure receipts stay observable). Raw error text transits to Python only
    to be mapped by classify_result; it is never recorded."""
    value = client.js('(()=>{const b=window.__resultObserved||[];const out=[];'
                      'for(let i=' + str(since) + ';i<b.length;i++){const d=b[i]&&b[i].data;'
                      'if(d&&d.id===' + str(tab) + '&&d.tip==="youtube-result")'
                      'out.push({start:d.start===true,'
                      'error:typeof d.error==="string"?d.error:null,'
                      'code:typeof d.code==="string"?d.code:null});}'
                      'return {events:out,length:b.length};})()')
    if not isinstance(value, dict):
        return [], since
    events = value.get('events') if isinstance(value.get('events'), list) else []
    length = value.get('length') if type(value.get('length')) is int else since
    return events, length


def classify_result(event):
    """Map one receipt to the fixed enum; unknown text degrades to a typed
    marker, never to a recorded string."""
    if isinstance(event.get('error'), str):
        code = LIGHT_ERROR_ENUM.get(event['error'], 'unmapped_error')
    elif isinstance(event.get('code'), str) and SAFE_CODE.fullmatch(event['code']):
        code = event['code']
    else:
        return None
    return {'code': code, 'class': ERROR_CLASS.get(code, 'other')}


def await_light_configured(client, tab, since, deadline_left):
    """Bounded configure wait that is NOT blind: every iteration first drains
    NEW youtube-result receipts (a refused command or a failed extraction is
    classified immediately instead of burning the whole cap), then takes one
    readonly observation. configured alone admits physical Play: the shipped
    v27 app reports configured with duration/width/decoded still zero BEFORE
    Play, so metadata availability is returned as a separate fact and is
    NEVER a gate. A document_not_ready refusal surfaces here as a typed
    LightFailure - recorded once, never retried."""
    admitted = False
    diagnostics = {}
    began = time.monotonic()
    while time.monotonic() - began < 90 and deadline_left() > 0:
        events, since = result_events(client, tab, since)
        for event in events:
            if event.get('start') is True:
                admitted = True
                continue
            failure = classify_result(event)
            if failure is not None:
                failure['command_admitted'] = admitted
                failure['phase'] = 'extraction' if admitted else 'command'
                raise LightFailure(failure)
        state = observe(client, SUPER, tab, admitting=True, diagnostics=diagnostics)
        if state.get('configured') is True:
            duration = state.get('duration')
            metadata = type(duration) in (int, float) \
                and math.isfinite(duration) and duration > 0
            probe = {key: diagnostics[key] for key in
                     ('native_probe_unavailable', 'native_probe_code')
                     if key in diagnostics}
            return state, admitted, probe, metadata
        time.sleep(0.3)
    raise Blocked('light_not_configured')


def main():
    parser = argparse.ArgumentParser()
    for key in ('exe', 'cef', 'out'):
        parser.add_argument('--' + key, required=True)
    args = parser.parse_args()
    out = Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    report = {'schema': 1, 'diagnostic_only': True, 'acceptance_passed': False,
              'video_id': VIDEO_ID, 'owner_platform': 'windows',
              'completed': False, 'vp9_playing': False,
              'av1_playing': False, 'stage': 'guards', 'checks': []}
    device = client = None
    began = time.monotonic()

    def deadline_left():
        left = WALL_BUDGET - (time.monotonic() - began)
        if left <= 0:
            raise Blocked('clip_diag_deadline')
        return left

    try:
        require(os.environ.get('GITHUB_ACTIONS') == 'true'
                and sys.platform == 'win32', 'gha_windows_only')
        report['preparation'] = False
        root = Path(tempfile.mkdtemp(prefix='nb-clip-diag-')).resolve(strict=True)
        exe = Path(args.exe).resolve(strict=True)
        cef = Path(args.cef).resolve(strict=True)
        require(exe.is_file() and cef.is_dir(), 'package_layout_invalid')
        device = WindowsDevice(root / 'device', exe, cef)
        item = super_record(SUPER, 'Clip diagnostic', WATCH_URL, proxy='')
        folder = device.data / 'profili' / SUPER
        folder.mkdir(parents=True)
        (folder / 'obychnye.json').write_text(json.dumps({'vkladki': [
            {'id': 1, 'adres': WATCH_URL, 'zagolovok': 'Clip', 'otlozhena': True}],
            'aktivnaya': 1, 'sleduyushchaya': 2}))
        for name in ('vkladki.json', 'sohranennye.json'):
            (device.data / name).write_text(json.dumps([item]))
        (device.data / 'nastrojki.json').write_text(json.dumps(
            {'avtoobnovleniya': False, 'apparatnoe_uskorenie': False}))
        report['stage'] = 'startup'
        client = device.start()
        client.js('window.__playerObserved=[];window.__decodeObserved=[];window.__resultObserved=[];window.__featureReady=false;'
                  'const h=window.__TAURI_INTERNALS__.transformCallback(e=>{'
                  'if(e.payload?.data?.tip==="youtube-state")window.__playerObserved.push(e.payload);'
                  'if(e.payload?.data?.tip==="youtube-result")window.__resultObserved.push(e.payload);'
                  'if(e.payload?.data?.tip==="youtube-decode-state")window.__decodeObserved.push(e.payload)});'
                  'window.__TAURI_INTERNALS__.invoke("plugin:event|listen",'
                  '{event:"stranica-ui",target:{kind:"Window",label:"main"},handler:h})'
                  '.then(()=>window.__featureReady=true);true')
        wait_for(lambda: client.js('window.__featureReady') is True,
                 'listener_missing', min(10, deadline_left()))
        report['checks'].append('result_listener_registered_before_commands')
        switch_super(client, SUPER)
        selected = rows(client, SUPER)['aktivnaya']
        call(client, 'obychnaya_komanda', id=SUPER,
             komanda={'deystvie': 'vybrat', 'id': selected})
        report['checks'].append('deferred_tab_explicitly_woken')
        session = wait_for(
            lambda: (lambda s: s if any(t.get('id') == s.get('aktivnaya')
                                        and t.get('browser_id', 0) > 0
                                        and not t.get('zagruzka')
                                        and not t.get('route_pending')
                                        for t in s['vkladki']) else None)(
                rows(client, SUPER)),
            'clip_tab_not_live', min(60, deadline_left()))
        tab = session['aktivnaya']
        report['stage'] = 'light-configure'
        since = client.js('window.__resultObserved.length')
        require(type(since) is int, 'result_buffer_unavailable')
        call(client, 'obychnaya_komanda', id=SUPER,
             komanda={'deystvie': 'youtube_light', 'id': tab})
        configured, admitted, probe, metadata = await_light_configured(
            client, tab, since, deadline_left)
        report['light_result'] = {'phase': 'configured',
                                  'command_admitted': admitted}
        report['initial_metadata_available'] = metadata
        if probe:
            report['light_probe'] = probe
        report['initial'] = safe_state(configured)
        report['checks'].append('light_configured_from_real_extraction')

        report['stage'] = 'vp9-observe'
        physical(client, device, 'play', {})
        vp9 = observe_window(client, tab, OBSERVE_SECONDS, deadline_left)
        report['vp9_window'] = vp9
        report['vp9_playing'] = bool(
            vp9['playing_samples'] >= OBSERVE_SECONDS - 3
            and (vp9['position_delta'] or 0) >= OBSERVE_SECONDS - 4
            and (vp9['decoded_delta'] or 0) > 0)
        report['checks'].append('vp9_window_observed')
        report['vp9_decode'] = decode_probe(client, tab, deadline_left)

        report['stage'] = 'quality-switch'
        state = observe(client, SUPER, tab)
        count = state.get('quality_count')
        index = state.get('quality_index')
        require(type(count) is int and count >= 2,
                'quality_layout_unexpected')
        require(type(index) is int and index == count - 2,
                'quality_default_not_predeclared')
        diagnostics = {}
        focus_control(client, device, tab, 'quality', diagnostics)
        keys(device, 'Down')
        switched = wait_for(
            lambda: (lambda s: s if s.get('quality_index') == count - 1 else None)(
                observe(client, SUPER, tab)),
            'quality_switch_not_confirmed', min(15, deadline_left()))
        report['checks'].append('quality_switched_to_last')
        if switched.get('playing') is not True:
            physical(client, device, 'play', diagnostics)
        report['stage'] = 'av1-observe'
        av1 = observe_window(client, tab, OBSERVE_SECONDS, deadline_left)
        report['av1_window'] = av1
        report['av1_playing'] = bool(
            av1['playing_samples'] >= OBSERVE_SECONDS - 3
            and (av1['position_delta'] or 0) >= OBSERVE_SECONDS - 4
            and (av1['decoded_delta'] or 0) > 0)
        report['checks'].append('av1_window_observed')
        report['av1_decode'] = decode_probe(client, tab, deadline_left)
        report['stage'] = 'complete'
        report['completed'] = True
    except LightFailure as error:
        report['light_result'] = error.failure
        report['blocked_reason'] = report['stage'] + '_failed'
        report['exception_type'] = type(error).__name__
        report['typed_code'] = str(error)
    except Exception as error:
        report['blocked_reason'] = report['stage'] + '_failed'
        report['exception_type'] = type(error).__name__
        code = str(error)
        if typed(code):
            report['typed_code'] = code
    finally:
        report['wall_seconds'] = round(time.monotonic() - began, 3)
        clean = True
        if client is not None and device is not None:
            try:
                close_for_privacy(client, device, report)
            except Exception as error:
                report['exit_error'] = type(error).__name__
                clean = False
        if device is not None:
            try:
                device.close()
            except Exception:
                clean = False
        owned = report.get('owned_exit')
        owned_ok = isinstance(owned, dict) \
            and owned.get('parent_normal_exit') is True \
            and owned.get('all_known_native_executions_exited') is True
        report['cleanup_completed'] = clean
        if not (clean and owned_ok):
            report['completed'] = False
        (out / 'result.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=1) + '\n')
        print(json.dumps({'completed': report['completed'],
                          'vp9_playing': report['vp9_playing'],
                          'av1_playing': report['av1_playing'],
                          'stage': report['stage']}))
    return 0 if report['completed'] else 1


if __name__ == '__main__':
    sys.exit(main())
