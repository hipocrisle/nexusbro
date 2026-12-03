"""Frontend-only locked/initializing window chrome regression.

Bundles the actual BrowserGuard and WindowControls, with explicit held status
IPC. Verifies real DOM and command wiring; does not claim native OS window
behavior, lock enforcement, credential operations or CEF isolation.
"""
import functools
import http.server
import json
import os
import pathlib
import subprocess
import tempfile
import threading
from playwright.sync_api import sync_playwright, expect

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENTRY = """
import React,{useEffect} from 'react';
import {createRoot} from 'react-dom/client';
import BrowserGuard from './src/BrowserLock';
import './src/App.css';
function UnlockedContent(){useEffect(()=>{window.__childMounts++;},[]);return <div data-testid="unlocked-content">Synthetic unlocked browser content</div>;}
createRoot(document.getElementById('root')).render(<BrowserGuard><UnlockedContent/></BrowserGuard>);
"""
MOCK = r'''
window.__calls=[];window.__events={};window.__callbacks={};window.__childMounts=0;
window.__status=null;window.__statusWaiters=[];let sequence=0;
window.__TAURI_EVENT_PLUGIN_INTERNALS__={unregisterListener:()=>{}};
window.__TAURI_INTERNALS__={metadata:{currentWindow:{label:'main'},currentWebview:{label:'main'}},
 transformCallback:f=>{window.__callbacks[++sequence]=f;return sequence;},unregisterCallback:()=>{},
 invoke:async(cmd,args)=>{
  window.__calls.push({cmd,args});
  if(cmd==='plugin:event|listen'){window.__events[args.event]=args.handler;return sequence;}
  if(cmd==='plugin:event|unlisten')return;
  if(cmd==='browser_lock_status'){
   if(window.__status)return structuredClone(window.__status);
   return await new Promise(resolve=>window.__statusWaiters.push(resolve));
  }
  if(['plugin:window|minimize','plugin:window|toggle_maximize','plugin:window|close','plugin:window|start_dragging'].includes(cmd))return null;
  throw new Error('Unexpected non-chrome command: '+cmd);
 }};
window.__replyStatus=status=>{window.__status=status;window.__statusWaiters.splice(0).forEach(resolve=>resolve(structuredClone(status)));};
window.__emitStatus=status=>{
 window.__status=status;const handler=window.__events['browser-lock-changed'];
 if(!handler)throw new Error('BrowserGuard status listener not registered');
 window.__callbacks[handler]({event:'browser-lock-changed',id:1,payload:structuredClone(status)});
};
'''


def run():
    with tempfile.TemporaryDirectory(prefix='nexusbro-locked-header-') as directory:
        folder = pathlib.Path(directory)
        build = """
import {build} from 'esbuild';
const config=JSON.parse(await new Promise(resolve=>{let s='';process.stdin.on('data',d=>s+=d);process.stdin.on('end',()=>resolve(s));}));
await build({stdin:{contents:config.entry,resolveDir:process.cwd(),loader:'tsx'},bundle:true,format:'iife',outfile:config.output,jsx:'automatic'});
"""
        subprocess.run(['node', '--input-type=module', '-e', build], cwd=ROOT / 'desktop',
                       input=json.dumps({'entry': ENTRY, 'output': str(folder / 'ui.js')}),
                       text=True, check=True, timeout=30)
        (folder / 'index.html').write_text('''<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="ui.css"><div id="root"></div><script src="ui.js"></script>''')
        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=folder))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel=os.getenv('NEXUSBRO_PLAYWRIGHT_CHANNEL', 'chrome') or None, headless=True)
                page = browser.new_page(viewport={'width': 900, 'height': 560})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.add_init_script(MOCK)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                page.wait_for_function('__statusWaiters.length>0')
                expect(page.get_by_text('Проверяем защиту браузера…', exact=True)).to_be_visible()
                expect(page.locator('[data-testid="unlocked-content"]')).to_have_count(0)
                expect(page.locator('input[type=password]')).to_have_count(0)

                def check_chrome():
                    header = page.locator('.locked-window-header')
                    expect(header).to_be_visible()
                    expect(header.locator('.window-controls button')).to_have_count(3)
                    geometry = header.bounding_box()
                    assert geometry['y'] == 0 and geometry['height'] == 40 and geometry['width'] == 900, geometry
                    controls = header.locator('.window-controls').bounding_box()
                    assert controls['x'] + controls['width'] <= 900, controls
                    start = page.evaluate('__calls.length')
                    for label in ('Свернуть окно', 'Развернуть или восстановить окно', 'Закрыть окно'):
                        page.get_by_role('button', name=label, exact=True).click()
                    commands = page.evaluate('__calls.slice('+str(start)+').filter(c=>c.cmd.startsWith("plugin:window|")).map(c=>c.cmd)')
                    assert commands == ['plugin:window|minimize', 'plugin:window|toggle_maximize', 'plugin:window|close'], commands
                    assert page.evaluate('__childMounts') == 0
                    assert not page.evaluate("__calls.some(c=>c.cmd==='browser_unlock'||c.cmd==='security_passwords'||c.cmd==='obychnaya_komanda')")
                    expect(page.locator('[data-testid="unlocked-content"]')).to_have_count(0)

                check_chrome()
                assert page.evaluate('__status') is None, 'Chrome controls changed the pending lock status'
                page.evaluate('__replyStatus({locked:true,exists:true,revision:1})')
                field = page.get_by_label('Мастер-пароль для разблокировки браузера', exact=True)
                expect(field).to_be_visible()
                expect(field).to_have_attribute('type', 'password')
                field.fill('synthetic-master-never-submitted')
                check_chrome()
                expect(field).to_have_attribute('type', 'password')
                assert page.evaluate('__status.locked&&__status.revision===1')
                assert page.evaluate('__childMounts') == 0
                # Only an explicit authoritative unlocked event can mount the
                # child fixture; control commands themselves did not unlock it.
                page.evaluate('__emitStatus({locked:false,exists:true,revision:2})')
                expect(page.locator('[data-testid="unlocked-content"]')).to_be_visible()
                expect(page.locator('.locked-window-header')).to_have_count(0)
                assert page.evaluate('__childMounts') == 1
                page.evaluate('__emitStatus({locked:true,exists:true,revision:3})')
                expect(page.locator('[data-testid="unlocked-content"]')).to_have_count(0)
                expect(page.locator('.locked-window-header .window-controls button')).to_have_count(3)
                expect(field).to_be_visible()
                expect(field).to_have_value('')
                assert not errors, errors
                browser.close()
            print(json.dumps({'frontend_only': True, 'native_ipc': 'explicit held fixture',
                              'initializing_chrome_visible': True, 'locked_chrome_visible': True,
                              'minimize_maximize_close_wiring': True,
                              'chrome_does_not_unlock_or_mount_children': True,
                              'password_stays_masked': True,
                              'authoritative_lock_transition_only': True}))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    run()
