"""Measure the task and cleanup dialogs in a real browser with local fixture IPC."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ENTRY = """
import React from 'react';
import {createRoot} from 'react-dom/client';
import BrowserTasks from './src/BrowserTasks';
import ClearBrowsingData from './src/ClearBrowsingData';
import './src/App.css';
import './src/softDesign.css';
const params=new URLSearchParams(location.search);
document.documentElement.dataset.tema=params.get('theme');
const name='Исследования'+('x'.repeat(45));
const group={id:'super',name,working_set_bytes:12345678901,private_bytes:null,processes:123,cpu_samples:[]};
window.__TAURI_INTERNALS__={invoke:async cmd=>{
 if(cmd==='dannye_obem')return {istoriya:1,istoriya_vsego:50,zagruzki:20,legacy:4};
 if(cmd==='dannye_saytov_statistika')return {cookies:14,cache_bytes:512000000,cache_memory:false};
 if(cmd==='browser_tasks_snapshot')return {groups:[group],totals:group,logical_cpus:4,monotonic_ms:0,complete:false};
 throw new Error('Unexpected change: '+cmd);
}};
const close=()=>window.closedDialog=true;
createRoot(document.getElementById('root')).render(params.has('tasks')?<BrowserTasks onClose={close}/>:
 <ClearBrowsingData superId='fixture' superName={name} onClose={close}/>);
"""
BUILD = """import {build} from 'esbuild';
let src='';for await(const chunk of process.stdin)src+=chunk;
await build({stdin:{contents:src,resolveDir:process.cwd(),loader:'tsx'},bundle:true,format:'iife',outfile:process.argv[1],jsx:'automatic'});
"""
with tempfile.TemporaryDirectory() as output:
    path = Path(output)
    subprocess.run(['node', '--input-type=module', '-e', BUILD, str(path/'ui.js')],
                   input=ENTRY, text=True, cwd=ROOT/'desktop', check=True, timeout=30)
    (path/'index.html').write_text('<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="ui.css"><div id="root"></div><script src="ui.js"></script>')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv('NEXUSBRO_PLAYWRIGHT_CHANNEL','chrome') or None, args=['--no-sandbox'])
        page = browser.new_page()
        themes = ['svetlaya','pesok','nexus','sistemnaya','grafit','okean','sliva','temnaya']
        for theme in themes:
            for mode in ['tasks','clear']:
                page.goto((path/'index.html').as_uri()+f'?{mode}&theme={theme}')
                dialog=page.get_by_role('dialog')
                expect(dialog).to_be_visible()
                if mode=='tasks':
                    expect(dialog.get_by_text('Всего')).to_be_visible()
                else:
                    expect(page.get_by_role('button',name='Закрыть очистку данных')).to_be_focused()
                    expect(page.get_by_test_id('history-size')).to_contain_text('1 запись')
                    expect(page.get_by_test_id('downloads-size')).to_contain_text('20 записей')
                    expect(page.get_by_test_id('cookies-size')).to_contain_text('14 cookies')
                    page.get_by_role('checkbox', name='Cookies',exact=False).check()
                    expect(dialog.get_by_text('После удаления cookies',exact=False)).to_be_visible()
                    dialog.evaluate('e=>e.scrollTop=0')
                for width,height in [(960,800),(650,480),(320,360)]:
                    page.set_viewport_size(dict(width=width,height=height))
                    if dest:=os.getenv('NEXUSBRO_UI_ARTIFACTS'):
                        dialog.screenshot(path=str(Path(dest)/f'{mode}-{theme}-{width}.png'),animations='disabled')
                    failures=dialog.evaluate('''d=>[d,...d.querySelectorAll('div,header,label,footer,td,th,table')].filter(e=>e.scrollWidth>e.clientWidth+1).map(e=>[e.tagName,e.className,e.scrollWidth,e.clientWidth])''')
                    assert not failures,(mode,width,failures)
                page.keyboard.press('Escape')
                page.wait_for_function('window.closedDialog===true',timeout=2000)
        browser.close()
print(json.dumps({'tasks_clear_layout':'PASS','themes':len(themes),'sizes':3}))
