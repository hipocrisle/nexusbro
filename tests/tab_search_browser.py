"""Frontend-only main-window bridge to the owned tab-search popup.

Uses the actual compiled App DOM with a held native-popup IPC fixture. The
separate tab_search_dropdown_frontend.py tests the real search component.
This test does not claim native layering, OS focus or real tab activation.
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
module = ast.parse((ROOT / 'tests/frontend_controls.py').read_text())
base = next(ast.literal_eval(node.value) for node in module.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == 'mock' for target in node.targets))
mock = base + r'''
const oldInvoke=window.__TAURI_INTERNALS__.invoke;
window.__searchOpens=[];window.__nativeSearchPending=false;window.__holdSearchClose=false;window.__hideStarted=0;window.__modalDelay=0;window.__holdModalHide=false;
window.__TAURI_INTERNALS__.invoke=async(cmd,args)=>{
 if(cmd==='pokazat_dvizhki'&&args.vidno===false){window.__hideStarted++;if(window.__holdModalHide)await new Promise(resolve=>{window.__finishPendingHide=resolve;});if(window.__modalDelay)await new Promise(resolve=>setTimeout(resolve,window.__modalDelay));}
 if(cmd==='popup_menu_open'&&args.view==='tabs'){
  window.__calls.push(cmd);window.__args.push({cmd,args});
  window.__searchOpens.push(structuredClone(args));window.__nativeSearchPending=true;
  return await new Promise(resolve=>{
   let closing=false;
   window.__closeSearch=(delay=0)=>{if(closing)return;closing=true;const finish=()=>setTimeout(()=>{window.__nativeSearchPending=false;resolve(null);},delay);if(window.__holdSearchClose)window.__releaseSearchClose=finish;else finish();};
  });
 }
 return oldInvoke(cmd,args);
};
'''


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def run():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=ROOT / 'desktop/dist'))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=os.getenv('NEXUSBRO_PLAYWRIGHT_CHANNEL', 'chrome') or None, headless=True)
            page = browser.new_page(viewport={'width': 1280, 'height': 820})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.add_init_script(mock)
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.wait_for_function('window.__calls.includes("spisok")')
            toggle = page.get_by_role('button', name='Поиск по вкладкам', exact=True)
            expect(toggle).to_be_visible()
            baseline_hide = page.evaluate('__hideStarted')
            for _ in range(3):
                page.keyboard.press('Control+Shift+A')
            page.wait_for_function('__searchOpens.length>0')
            assert page.evaluate('__searchOpens.length') == 1, 'Repeated shortcut opened multiple native popups'
            assert page.evaluate('__nativeSearchPending') is True
            expect(page.get_by_role('dialog', name='Поиск по вкладкам')).to_have_count(0)
            args = page.evaluate('__searchOpens[0]')
            assert args['view'] == 'tabs' and args['items'], args
            assert args['x'] >= 0 and args['y'] > 0 and args['theme']['colors'], args
            assert page.evaluate('__hideStarted') == baseline_hide, 'Search hid the underlying CEF page'
            assert not page.evaluate('__calls.includes("zapustit")'), 'Opening search launched an engine'
            assert not page.evaluate('__calls.includes("tab_search_snapshot")'), 'Main window mounted the old modal search'
            # Keep the native completion delayed while repeated shortcuts arrive.
            # The same pending opening must survive until its actual completion.
            page.evaluate('__holdSearchClose=true;__closeSearch(250)')
            page.keyboard.press('Control+Shift+A')
            page.keyboard.press('Control+Shift+A')
            assert page.evaluate('__searchOpens.length') == 1
            page.evaluate('__holdSearchClose=false;__releaseSearchClose()')
            page.wait_for_function('!__nativeSearchPending')
            page.keyboard.press('Control+Shift+A')
            page.wait_for_function('__searchOpens.length===2')
            assert page.evaluate('__nativeSearchPending') is True
            page.evaluate('__closeSearch()')
            page.wait_for_function('!__nativeSearchPending')
            # The visible top-left button reaches the identical owned bridge.
            toggle.click()
            page.wait_for_function('__searchOpens.length===3')
            assert page.evaluate('__hideStarted') == baseline_hide
            page.evaluate('__closeSearch()')
            page.wait_for_function('!__nativeSearchPending')
            page.evaluate('__holdModalHide=true;__modalDelay=250')
            page.keyboard.press('Shift+Escape')
            tasks = page.get_by_role('dialog', name='Диспетчер задач NexusBro')
            page.wait_for_function('typeof __finishPendingHide==="function"')
            # Hold the fixture RPC until the actual keyboard event has tested
            # the pending reservation, then release with a real 250ms delay.
            # No scheduler-speed assumption determines whether DOM is pending.
            expect(tasks).to_have_count(0)
            page.keyboard.press('Control+Shift+A')
            assert page.evaluate('__searchOpens.length') == 3, 'Search bypassed a pending global modal reservation'
            page.evaluate('__finishPendingHide()')
            expect(tasks).to_be_visible()
            page.evaluate('__holdModalHide=false;__modalDelay=0')
            task_hide = page.evaluate('__hideStarted')
            for _ in range(3):
                page.keyboard.press('Control+Shift+A')
            assert page.evaluate('__searchOpens.length') == 3, 'Search opened through an existing global modal'
            expect(page.get_by_role('dialog')).to_have_count(1)
            expect(tasks).to_be_visible()
            assert page.evaluate('__hideStarted') == task_hide
            page.keyboard.press('Escape')
            expect(tasks).not_to_be_visible()
            page.wait_for_function('__args.filter(x=>x.cmd==="pokazat_dvizhki").at(-1)?.args.vidno===true')
            page.keyboard.press('Control+Shift+A')
            page.wait_for_function('__searchOpens.length===4')
            assert page.evaluate('__hideStarted') == task_hide
            page.evaluate('__closeSearch()')
            page.wait_for_function('!__nativeSearchPending')
            assert not page.evaluate('__calls.includes("zapustit")')
            assert not errors, errors
            browser.close()
        print(json.dumps({'frontend_only': True, 'native_popup_ipc': 'held_fixture',
                          'main_shortcut_and_button_to_owned_tabs_view': True,
                          'repeated_shortcut_single_flight': True,
                          'delayed_completion_does_not_duplicate': True,
                          'reopen_after_actual_completion': True,
                          'global_modal_blocks_search': True,
                          'pending_global_modal_blocks_search_before_render': True,
                          'search_does_not_hide_cef_or_launch_engine': True}))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    run()
