"""Frontend-only geometry and physical DOM input for the custom window row.

Uses the current compiled frontend with a local IPC fixture. This does not
prove OS window dragging/maximize, decorations, native CEF or popup layering.
"""
import ast
import functools
import http.server
import json
import os
import pathlib
import threading
from playwright.sync_api import sync_playwright, expect

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Read the literal fixture, never import/execute the other test module.
TREE = ast.parse((ROOT / 'tests/frontend_controls.py').read_text())
MOCK = next(ast.literal_eval(node.value) for node in TREE.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == 'mock' for target in node.targets))


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def run():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=ROOT / 'desktop/dist'))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    facts = []
    errors = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=os.environ.get('NEXUSBRO_PLAYWRIGHT_CHANNEL', 'chrome') or None,
                                         headless=True, args=['--no-sandbox'])
            for width, height in ((900, 560), (1280, 820)):
                for collapsed in (False, True):
                    page = browser.new_page(viewport={'width': width, 'height': height})
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    script = MOCK.replace('panel_svernuta:false', 'panel_svernuta:'+str(collapsed).lower())
                    script += "window.__tabs=[{id:'layout',nazvanie:'Работа',proxy:'',adres:'about:blank',zapushchena:true,sohranena:false,pustaya:false}];window.__active='layout';window.__many=30;"
                    page.add_init_script(script)
                    page.goto(f'http://127.0.0.1:{server.server_port}/')
                    expect(page.get_by_role('tab')).to_have_count(30)
                    expect(page.locator('.okno')).to_have_class('okno panel-svernuta' if collapsed else 'okno')
                    page.wait_for_timeout(300)
                    if width == 1280 and not collapsed:
                        # Keep the active marker distinct without moving the CEF viewport.
                        for theme in ('temnaya','grafit','nexus','okean','sliva','pesok','svetlaya','sistemnaya'):
                            state = page.evaluate("""theme => {
                              document.documentElement.dataset.tema = theme;
                              const bar = document.querySelector('.navigaciya');
                              const selected = document.querySelector('.obychnaya.vybrana');
                              const other = document.querySelector('.obychnaya:not(.vybrana)');
                              const field = document.querySelector('.omnibox-shell');
                              return [getComputedStyle(selected).boxShadow, getComputedStyle(other).boxShadow,
                                      bar.getBoundingClientRect().bottom, field.clientWidth];
                            }""", theme)
                            assert 'inset' in state[0] and state[0] != state[1], (theme, state)
                            assert state[2] == 87 and state[3] > 100, (theme, state)
                        page.evaluate("document.documentElement.dataset.tema='temnaya'")
                    geometry = page.evaluate('''() => {
const r=selector=>{const b=document.querySelector(selector).getBoundingClientRect();return {left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height};};
return {row:r('.polosa'),controls:r('.window-controls'),drag:r('.window-drag-space'),tabs:r('.obychnye'),plus:r('.novaya-obychnaya'),disclosure:r('.new-tab-options'),search:r('.tab-search-toggle'),footer:r('.rail-footer'),last:r('.obychnye [role=tab]:last-child'),count:document.querySelectorAll('.window-controls button').length,scroll:document.querySelector('.obychnye').scrollWidth-document.querySelector('.obychnye').clientWidth,viewport:innerWidth};
}''')
                    facts.append({'width': width, 'height': height, 'collapsed': collapsed, **geometry})
                    assert geometry['row']['top'] == 0 and geometry['row']['height'] == 40, facts[-1]
                    assert geometry['controls']['right'] == width and geometry['controls']['top'] == 0, facts[-1]
                    assert geometry['count'] == 3 and geometry['controls']['width'] >= 132, facts[-1]
                    assert geometry['drag']['width'] >= 36, facts[-1]
                    assert geometry['tabs']['right'] <= geometry['controls']['left'], facts[-1]
                    assert geometry['plus']['right'] <= geometry['controls']['left'], facts[-1]
                    assert geometry['disclosure']['right'] <= geometry['drag']['left']+1, facts[-1]
                    assert geometry['search']['top'] <= 8 and geometry['search']['left'] <= 16, facts[-1]
                    assert geometry['footer']['bottom'] <= height and geometry['footer']['top'] > height-100, facts[-1]
                    expect(page.locator('.rail-footer img[alt=NexusBro]')).to_be_visible()
                    if collapsed:
                        expect(page.locator('.footer-brand')).to_be_hidden()
                    else:
                        expect(page.locator('.footer-brand')).to_be_visible()
                        expect(page.locator('.footer-brand')).to_contain_text('NexusBro')
                    # React owns the stationary double-click. A declarative
                    # Tauri region would start a native grab on the FIRST press
                    # and can consume the second Linux click before React sees it.
                    assert page.locator('[data-tauri-drag-region]').count() == 0
                    page.evaluate('window.__args=[]')
                    for label, command in [('Свернуть окно', 'plugin:window|minimize'),
                                           ('Развернуть или восстановить окно', 'plugin:window|toggle_maximize'),
                                           ('Закрыть окно', 'plugin:window|close')]:
                        page.get_by_role('button', name=label, exact=True).click()
                        calls = page.evaluate("__args.filter(c=>c.cmd.startsWith('plugin:window|')).map(c=>c.cmd)")
                        assert calls[-1] == command, calls
                    assert not page.evaluate("__args.some(c=>c.cmd==='fokus_obolochke')"), 'Window controls stole native focus through App capture'
                    drag = page.locator('.window-drag-space')
                    box = drag.bounding_box()
                    cx, cy = box['x'] + box['width']/2, box['y'] + box['height']/2
                    page.evaluate('window.__args=[]')
                    drag.click()
                    page.mouse.move(cx+8, cy)
                    calls = page.evaluate("__args.filter(c=>c.cmd.startsWith('plugin:window|')).map(c=>c.cmd)")
                    assert calls == [], 'Stationary click or released pointer started native drag: '+str(calls)
                    page.evaluate('window.__args=[]')
                    drag.dblclick()
                    calls = page.evaluate("__args.filter(c=>c.cmd.startsWith('plugin:window|')).map(c=>c.cmd)")
                    assert calls == ['plugin:window|toggle_maximize'], 'Stationary double-click must maximize once without dragging: '+str(calls)
                    page.evaluate('window.__args=[]')
                    page.mouse.move(cx, cy)
                    page.mouse.down(button='left')
                    page.mouse.move(cx+3, cy)
                    calls = page.evaluate("__args.filter(c=>c.cmd.startsWith('plugin:window|')).map(c=>c.cmd)")
                    assert calls == [], 'Below-threshold pointer movement started native drag: '+str(calls)
                    page.mouse.move(cx+4, cy)
                    page.mouse.move(cx+8, cy)
                    page.mouse.up(button='left')
                    calls = page.evaluate("__args.filter(c=>c.cmd.startsWith('plugin:window|')).map(c=>c.cmd)")
                    assert calls == ['plugin:window|start_dragging'], 'Threshold gesture must start exactly one native drag: '+str(calls)
                    assert not page.evaluate("__args.some(c=>c.cmd==='fokus_obolochke')"), 'Drag region stole native focus through App capture'
                    page.evaluate('''() => {
const tabs=Array.from({length:7},(_,i)=>({id:i+1,adres:'about:blank',zagolovok:'Tab number '+(i+1),zakreplena:false,otlozhena:false}));
__callbacks[__events['obychnye-izmenilis']]({event:'obychnye-izmenilis',id:1,payload:{id:'layout',sessiya:{vkladki:tabs,aktivnaya:1}}});
}''')
                    expect(page.get_by_role('tab')).to_have_count(7)
                    page.wait_for_timeout(200)
                    readable = page.evaluate('''() => [...document.querySelectorAll('.obychnaya-imya')].map(e=>{const r=e.getBoundingClientRect();return {width:r.width,text:e.textContent};})''')
                    facts[-1]['seven_tab_titles'] = readable
                    assert all(row['width'] >= 8 for row in readable), facts[-1]
                    if width == 1280 and not collapsed:
                        output = ROOT / '.dev-check/header-030-front.png'
                        output.parent.mkdir(exist_ok=True)
                        page.screenshot(path=str(output))
                    page.close()
            assert not errors, errors
            browser.close()
        print(json.dumps({'frontend_only': True, 'sizes': 2, 'expanded_and_collapsed': True,
                          'thirty_tab_container_does_not_cover_window_controls': True, 'top_row_40px': True,
                          'window_control_commands': True, 'stationary_double_click_one_maximize_no_drag': True,
                          'drag_only_at_four_pixel_threshold_once': True,
                          'pointer_release_clears_drag_intent': True,
                          'geometry': facts}, ensure_ascii=False))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    run()
