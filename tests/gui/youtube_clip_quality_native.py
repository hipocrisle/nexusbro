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
signed URLs, headers, raw stderr, screens or page names."""
import argparse
import json
import os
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


def typed(value):
    return isinstance(value, str) and 0 < len(value) <= 96 and value.isascii() \
        and all(c.isalnum() or c == '_' for c in value)


BOOL_FIELDS = ('configured', 'playing', 'video_paused', 'audio_paused', 'hidden')
NUM_FIELDS = ('position', 'audio_position', 'duration', 'decoded', 'dropped',
              'video_width', 'video_height', 'quality_index', 'quality_count', 'skew')


def safe_state(state):
    """Strict whitelist: booleans stay booleans, numbers must be finite;
    anything else is dropped instead of being recorded unfiltered."""
    import math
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


def main():
    parser = argparse.ArgumentParser()
    for key in ('exe', 'cef', 'out'):
        parser.add_argument('--' + key, required=True)
    args = parser.parse_args()
    out = Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    report = {'schema': 1, 'diagnostic_only': True, 'acceptance_passed': False,
              'video_id': VIDEO_ID, 'completed': False, 'vp9_playing': False,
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
        client.js('window.__playerObserved=[];window.__decodeObserved=[];window.__featureReady=false;'
                  'const h=window.__TAURI_INTERNALS__.transformCallback(e=>{'
                  'if(e.payload?.data?.tip==="youtube-state")window.__playerObserved.push(e.payload);'
                  'if(e.payload?.data?.tip==="youtube-decode-state")window.__decodeObserved.push(e.payload)});'
                  'window.__TAURI_INTERNALS__.invoke("plugin:event|listen",'
                  '{event:"stranica-ui",target:{kind:"Window",label:"main"},handler:h})'
                  '.then(()=>window.__featureReady=true);true')
        wait_for(lambda: client.js('window.__featureReady') is True,
                 'listener_missing', min(10, deadline_left()))
        switch_super(client, SUPER)
        selected = rows(client, SUPER)['aktivnaya']
        call(client, 'obychnaya_komanda', id=SUPER,
             komanda={'deystvie': 'vybrat', 'id': selected})
        report['checks'].append('deferred_tab_explicitly_woken')
        session = wait_for(
            lambda: (lambda s: s if any(t.get('id') == s.get('aktivnaya')
                                        and t.get('browser_id', 0) > 0
                                        and not t.get('route_pending')
                                        for t in s['vkladki']) else None)(
                rows(client, SUPER)),
            'clip_tab_not_live', min(60, deadline_left()))
        tab = session['aktivnaya']
        report['stage'] = 'light-configure'
        call(client, 'obychnaya_komanda', id=SUPER,
             komanda={'deystvie': 'youtube_light', 'id': tab})
        configured = wait_for(
            lambda: (lambda s: s if s.get('configured') else None)(
                observe(client, SUPER, tab, admitting=True)),
            'light_not_configured', min(90, deadline_left()))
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
