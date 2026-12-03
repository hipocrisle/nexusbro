"""Frontend-only tab-search dropdown checks on real React DOM + mocked IPC.

Does not claim native layering, OS focus, profile activation or CEF restore.
The real component is bundled into an isolated fixture; no installed profile,
external site, browser history or local storage is used.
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
ROWS = [
    dict(super_id='work', super_name='Работа', window='main', tab_id=1,
         title='Почта', address='https://mail.example.test', sleeping=False,
         index=0, route={'kind': 'inherit'}, last_active=100),
    dict(super_id='hosts', super_name='Хостеры', window='browser-2', tab_id=2,
         title='Сервер', address='https://host.example.test', sleeping=True,
         index=0, route={'kind': 'direct'}, last_active=500),
    dict(super_id='work', super_name='Работа', window='main', tab_id=7,
         title='Старая почта', address='https://mail.example.test/old', sleeping=False,
         index=0, route={'kind': 'direct'}, last_active=900, closed=True,
         profile_guard='test-profile', engine_generation=12),
    dict(super_id='hosts', super_name='Хостеры', window='main', tab_id=9,
         title='Закрытый сервер', address='https://host.example.test/old', sleeping=False,
         index=1, route={'kind': 'inherit'}, last_active=200, closed=True),
]


def run():
    with tempfile.TemporaryDirectory(prefix='nexusbro-tab-search-ui-') as directory:
        folder = pathlib.Path(directory)
        entry = """
import React from 'react';
import {createRoot} from 'react-dom/client';
import PopupMenu from './src/PopupMenu';
createRoot(document.getElementById('root')).render(<PopupMenu/>);
"""
        build = """
import {build} from 'esbuild';
const config=JSON.parse(await new Promise(resolve=>{let s='';process.stdin.on('data',d=>s+=d);process.stdin.on('end',()=>resolve(s));}));
await build({stdin:{contents:config.entry,resolveDir:process.cwd(),loader:'tsx'},bundle:true,format:'iife',outfile:config.output,jsx:'automatic'});
"""
        subprocess.run(['node', '--input-type=module', '-e', build],
                       input=json.dumps({'entry': entry, 'output': str(folder / 'ui.js')}),
                       text=True, cwd=ROOT / 'desktop', check=True, timeout=30)
        (folder / 'index.html').write_text('''<!doctype html><meta charset="utf-8">
<style>:root{--fon:#11131a;--fon2:#171a24;--fon3:#242b3b;--kraj:#394153;--tekst:#e6e9f2;--tiho:#9aa3b5;--akcent:#5ec8a0}*{box-sizing:border-box}html,body,#root{height:100%;margin:0}body{font:14px sans-serif}</style>
<link rel="stylesheet" href="ui.css"><div id="root"></div><script src="ui.js"></script>''')
        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=folder))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel=os.environ.get('NEXUSBRO_PLAYWRIGHT_CHANNEL', 'chrome') or None,
                                             headless=True, args=['--no-sandbox'])
                page = browser.new_page(viewport={'width': 480, 'height': 560})
                errors = []
                external = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.on('request', lambda request: external.append(request.url) if not request.url.startswith(f'http://127.0.0.1:{server.server_port}/') else None)
                script = '''window.__rows=ROWS;window.__calls=[];window.__closed=0;
window.__TAURI_INTERNALS__={invoke:async(cmd,args)=>{__calls.push({cmd,args});
 if(cmd==='popup_menu_data')return {view:'tabs',items:[],theme:{colors:{'--fon2':[23,26,36]},font_family:'sans-serif',font_size:14}};
 if(cmd==='popup_menu_ready')return null;
 if(cmd==='popup_menu_dismiss'){window.__closed++;return null;}
 if(cmd==='popup_tab_search_snapshot')return __rows;
 if(cmd==='popup_tab_search_activate'){if(window.__fail)throw new Error('Вкладка уже закрыта');return null;}
 throw new Error('Unexpected command: '+cmd);
}};'''.replace('ROWS', json.dumps(ROWS, ensure_ascii=False))
                page.add_init_script(script)
                url = f'http://127.0.0.1:{server.server_port}/'
                page.goto(url)
                expect(page.locator('section[role=dialog]')).to_be_visible()
                expect(page.get_by_role('option')).to_have_count(4)
                assert page.get_by_role('option').nth(0).inner_text().startswith('С\nСервер')
                expect(page.get_by_role('group', name='Открытые вкладки').get_by_role('option')).to_have_count(2)
                expect(page.get_by_role('group', name='Недавно закрытые').get_by_role('option')).to_have_count(2)
                assert page.locator('.zatemnenie,.dialog').count() == 0
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                search = page.get_by_role('combobox', name='Найти вкладку или супервкладку')
                search.fill('работа mail')
                expect(page.get_by_role('option')).to_have_count(2)
                expect(page.get_by_role('option').nth(0)).to_contain_text('Почта')
                search.press('ArrowDown')
                expect(page.get_by_role('option').nth(1)).to_have_attribute('aria-selected', 'true')
                search.press('Enter')
                page.wait_for_function('__closed===1')
                chosen = page.evaluate("__calls.filter(c=>c.cmd==='popup_tab_search_activate')")
                assert len(chosen) == 1 and chosen[0]['args']['entry'] == ROWS[2], chosen
                assert page.evaluate("!__calls.some(c=>c.cmd==='fokus_obolochke'||c.cmd==='tab_search_snapshot')")
                assert page.evaluate('localStorage.length===0&&sessionStorage.length===0')
                page.reload()
                search.fill('host.example.test')
                expect(page.get_by_role('option')).to_have_count(2)
                page.get_by_role('option').nth(0).click()
                page.wait_for_function('__closed===1')
                assert page.evaluate("__calls.find(c=>c.cmd==='popup_tab_search_activate').args.entry.tab_id") == 2
                page.reload()
                search.fill('несуществующая страница')
                expect(page.get_by_text('Ничего не найдено', exact=True)).to_be_visible()
                search.press('Enter')
                assert page.evaluate("!__calls.some(c=>c.cmd==='popup_tab_search_activate')")
                search.press('Escape')
                assert page.evaluate('__closed') == 1
                page.reload()
                page.evaluate('window.__fail=true')
                page.get_by_role('option').nth(0).click()
                expect(page.get_by_role('alert')).to_contain_text('Вкладка уже закрыта')
                assert page.evaluate('__closed') == 0
                assert page.get_by_role('option').nth(0).is_enabled()
                # Use one init script per page: Playwright does not promise
                # ordering between multiple init scripts that replace __rows.
                limited = browser.new_page(viewport={'width': 480, 'height': 560})
                limited.add_init_script(script.replace('window.__rows='+json.dumps(ROWS, ensure_ascii=False), 'window.__rows='+json.dumps([dict(ROWS[0], tab_id=i+100, index=i, last_active=0) for i in range(160)] + [ROWS[2]], ensure_ascii=False)))
                limited.goto(url)
                expect(limited.get_by_role('option')).to_have_count(150)
                expect(limited.get_by_role('group', name='Недавно закрытые')).to_be_visible()
                expect(limited.get_by_role('status')).to_contain_text('показано 150')
                # Real PopupMenu wrapper: DOM visibility alone does not mean a
                # section lies inside the popup. Reach closed rows with OS wheel
                # input, without scrollIntoView, JS scrolling, or locator clicks.
                for height in (560, 340):
                    limited.set_viewport_size({'width': 480, 'height': height})
                    limited.reload()
                    expect(limited.get_by_role('option')).to_have_count(150)
                    bounds = limited.locator('.tab-search-results').bounding_box()
                    assert bounds and bounds['y'] + bounds['height'] <= height, bounds
                    assert limited.evaluate('document.documentElement.scrollHeight<=innerHeight')
                    limited.mouse.move(bounds['x'] + bounds['width']/2, bounds['y'] + bounds['height']/2)
                    limited.mouse.wheel(0, 100000)
                    limited.wait_for_function("document.querySelector('.tab-search-results').scrollTop > 1000")
                    limited.wait_for_function("(()=>{const e=document.querySelector('[aria-label=\"Недавно закрытые\"] h3'),r=e.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight})()")
                    limited.wait_for_timeout(150)
                    assert limited.evaluate("(()=>{const r=document.querySelector('[aria-label=\"Недавно закрытые\"] h3').getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight})()"), 'Hover snapped wheel scrolling back'
                    limited.mouse.wheel(0, -100000)
                    limited.wait_for_function("document.querySelector('.tab-search-results').scrollTop===0")
                    limited.get_by_role('combobox').focus()
                    for _ in range(149):
                        limited.keyboard.press('ArrowDown')
                    limited.wait_for_function("(()=>{const r=document.querySelector('[aria-label=\"Недавно закрытые\"] .tab-search-row[aria-selected=true]')?.getBoundingClientRect();return r&&r.top>=0&&r.bottom<=innerHeight})()")
                # Restore an actually visible recently closed row with a physical
                # pointer click, preserving the exact original entry payload.
                last = limited.get_by_role('option').last.bounding_box()
                limited.mouse.click(last['x']+last['width']/2, last['y']+last['height']/2)
                limited.wait_for_function('__closed===1')
                assert limited.evaluate("__calls.find(c=>c.cmd==='popup_tab_search_activate').args.entry") == ROWS[2]
                limited.reload()
                expect(limited.get_by_role('option')).to_have_count(150)
                close = limited.get_by_role('button', name='Закрыть поиск по вкладкам')
                close.focus()
                limited.keyboard.press('Shift+Tab')
                expect(limited.get_by_role('option').last).to_be_focused()
                limited.keyboard.press('Tab')
                expect(close).to_be_focused()
                empty = browser.new_page(viewport={'width': 480, 'height': 560})
                empty.add_init_script(script.replace('window.__rows='+json.dumps(ROWS, ensure_ascii=False), 'window.__rows=[]'))
                empty.goto(url)
                expect(empty.get_by_text('Открытых и недавно закрытых вкладок пока нет', exact=True)).to_be_visible()
                expect(empty.get_by_role('option')).to_have_count(0)
                assert not external, external
                assert not errors, errors
                browser.close()
            print(json.dumps({'frontend_only': True, 'mru_order': True, 'cross_super_search': True,
                              'exact_closed_entry_restore_request': True, 'keyboard': True,
                              'no_storage_or_external_requests': True, 'bounded_list': True,
                              'real_popup_wrapper': True, 'wheel_reaches_closed': True,
                              'small_popup_keyboard_and_restore': True}))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    run()
