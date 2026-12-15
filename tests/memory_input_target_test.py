#!/usr/bin/env python3
"""Offline native-target contract; it does not claim Windows input acceptance."""
import ast
import json
from pathlib import Path

source=(Path(__file__).resolve().parent/'gui/memory_windows.py').read_text(encoding='utf-8')
tree=ast.parse(source)
helper=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='physical_page_target_ready')
namespace={}
exec(compile(ast.Module(body=[helper],type_ignores=[]),'<target-ready>','exec'),namespace)
ready=namespace['physical_page_target_ready']
keys=('foreground_is_main','active_is_main','focus_root_is_main','container_visible',
      'point_inside_client','target_visible','target_owned_cef','target_in_container',
      'target_root_is_main','native_popup_absent','ctrl_released','shift_released',
      'alt_released','win_released')
good=dict.fromkeys(keys,True)
assert ready(good)
for key in keys:
    assert not ready({**good,key:False}),key
    assert not ready({k:v for k,v in good.items() if k!=key}),key
    assert not ready({**good,key:1}),key
click=next(node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name=='physical_page_click')
def physical_click(node):
    return (isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
            and isinstance(node.func.value,ast.Name) and node.func.value.id=='gui' and node.func.attr=='click')
assert sum(physical_click(node) for node in ast.walk(click))==1
assert not any(physical_click(node) for loop in ast.walk(click) if isinstance(loop,(ast.For,ast.While)) for node in ast.walk(loop))
body=ast.get_source_segment(source,click)
for required in ('ClientToScreen','GetClientRect','WindowFromPoint','IsWindowVisible','GetWindowThreadProcessId','IsChild'):
    assert required in body,required
assert 'GetWindowRect' not in body,'Outer rectangle cannot define a page-client point'
for forbidden in ('invoke','evaluate','execute_script','SendMessage','PostMessage','mouse_event'):
    assert forbidden not in body,forbidden
# Preserve the actual trusted DOM event receipt as a required post-click gate.
assert 'Actual trusted gesture did not arm beforeunload' in source
assert 'any(r.get("guard") and r.get("trusted") for r in receipts)' in source
assert "if(e.isTrusted){window.onbeforeunload" in source
# The download popup arrives asynchronously. Check real ownership and close
# just this panel before selecting the next tab. No synthetic page gesture.
download = source.split('download_started = time.monotonic()', 1)[1].split('tab("MemoryBeforeUnload")', 1)[0]
assert download.index('connect_popup(') < download.index('document.hasFocus()') < download.index('close_panel(') < download.index('GetForegroundWindow()')
assert 'memory-fixture.bin' in download and 'progress' in download
assert 'gui.click' not in download and 'invoke(' not in download
# Elapsed audio time must match the renderer sampling interval even if one
# loopback POST is delayed. Keep a separate physical-click envelope.
check_node = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == 'check_html_playback_clock')
exec(compile(ast.Module(body=[check_node], type_ignores=[]), '<audio-clock>', 'exec'), namespace)
check = namespace['check_html_playback_clock']
interval = dict(started_seconds=54, finished_seconds=69)
start = dict(click_seconds=17, received_seconds=20.531, sample_seconds=.5,
             current_time=0, time_origin=123)
end = dict(click_seconds=72.9, received_seconds=73, sample_seconds=56.45,
           current_time=55.969209, time_origin=123, duration=120)
proof = {}
check(start, end, interval, proof)
assert abs(proof['drift']) < .02 and end['current_time'] - proof['receipt_elapsed'] > 3
check({**start, 'received_seconds': 17.1}, {**end, 'received_seconds': 77}, interval, {})
for bad in (dict(current_time=52.949), dict(current_time=58.951), dict(current_time=0),
            dict(sample_seconds=54, current_time=53.5, click_seconds=75, received_seconds=76),
            dict(click_seconds=68.9), dict(time_origin=124), dict(duration=58)):
    try:
        check(start, {**end, **bad}, interval, {})
    except AssertionError:
        continue
    raise AssertionError(f'Invalid playback proof accepted: {bad}')
print(json.dumps({'native_page_target_contract':'PASS','html_clock_contract':'PASS','prerequisites':len(keys),'physical_clicks_per_action':1,'windows_acceptance':'not_run'}))
