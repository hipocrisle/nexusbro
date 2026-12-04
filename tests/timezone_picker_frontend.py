"""Real React Super editor timezone selection; mocked IPC, no CEF emulation."""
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
ENTRY = r'''
import React from 'react';
import {createRoot} from 'react-dom/client';
import {Dialog} from './src/App';
import {timezoneOptions} from './src/TimezonePicker';
import './src/App.css';
import './src/softDesign.css';
window.__timezoneOptions=timezoneOptions;
const q=new URLSearchParams(location.search);
const saved=q.has('new')?null:{id:'timezone-fixture',nazvanie:'Проверка',proxy:'',adres:'about:blank',rezat_reklamu:true,pustaya:false,timezone:q.get('timezone')||''};
createRoot(document.getElementById('root')).render(<Dialog zanyat={q.has('busy')} pravka={saved} vyhody={[]} oshibka='' onOtmena={()=>{}} onOk={(...args)=>{window.__submitted=args;}}/>);
'''

def run():
    with tempfile.TemporaryDirectory(prefix='nexusbro-timezone-ui-') as td:
        folder=pathlib.Path(td)
        build="""import {build} from 'esbuild';const c=JSON.parse(await new Promise(resolve=>{let s='';process.stdin.on('data',d=>s+=d);process.stdin.on('end',()=>resolve(s));}));await build({stdin:{contents:c.entry,resolveDir:process.cwd(),loader:'tsx'},bundle:true,format:'iife',outfile:c.output,jsx:'automatic'});"""
        subprocess.run(['node','--input-type=module','-e',build],input=json.dumps({'entry':ENTRY,'output':str(folder/'ui.js')}),text=True,cwd=ROOT/'desktop',check=True,timeout=30)
        (folder/'index.html').write_text('<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="ui.css"><div id="root"></div><script src="ui.js"></script>')
        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self,*_): pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=folder))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel=os.environ.get('NEXUSBRO_PLAYWRIGHT_CHANNEL','chrome') or None,headless=True,args=['--no-sandbox'])
                page=browser.new_page(viewport={'width':1100,'height':900});errors=[]
                page.on('pageerror',lambda error: errors.append(str(error)))
                page.add_init_script("window.__TAURI_INTERNALS__={invoke:async(cmd)=>{throw new Error('Unexpected mocked IPC: '+cmd);}};")
                url=f'http://127.0.0.1:{server.server_port}/'
                page.goto(url)
                picker=page.get_by_role('combobox',name='Часовой пояс')
                expect(picker).to_contain_text('Как в системе')
                assert page.locator('select').count()==0
                ids=json.loads((ROOT/'desktop/src/timezoneIds.json').read_text())['ids']
                assert set(page.evaluate('__timezoneOptions.map(o=>o.id)'))==set(ids)
                picker.click()
                expect(page.get_by_role('option')).to_have_count(len(set(ids))+1)
                page.get_by_role('textbox',name='Поиск в списке').fill('Алматы')
                expect(page.get_by_role('option')).to_have_count(1)
                page.get_by_role('option',name='Алматы · Asia/Almaty',exact=True).click()
                expect(picker).to_contain_text('Asia/Almaty')
                expect(page.get_by_text('Перезапустится только эта супер-вкладка; её страницы перезагрузятся.',exact=True)).to_be_visible()
                page.get_by_role('button',name='Сохранить',exact=True).click()
                assert page.evaluate('__submitted[9]')=='Asia/Almaty'
                picker.click();page.get_by_role('textbox',name='Поиск в списке').fill('Как в системе')
                page.get_by_role('option',name='Как в системе',exact=True).click()
                page.get_by_role('button',name='Сохранить',exact=True).click()
                assert page.evaluate('__submitted[9]')==''
                page.goto(url+'?timezone=Asia%2FAlmaty')
                expect(page.get_by_role('combobox',name='Часовой пояс')).to_contain_text('Алматы')
                expect(page.get_by_text('Для всех вкладок этой супер-вкладки.',exact=True)).to_be_visible()
                page.get_by_role('combobox',name='Часовой пояс').click()
                page.get_by_role('textbox',name='Поиск в списке').fill('UTC')
                page.get_by_role('option',name='Всемирное время · UTC',exact=True).click()
                page.get_by_role('button',name='Сохранить',exact=True).click()
                assert page.evaluate('__submitted[9]')=='UTC'
                page.goto(url+'?new')
                expect(page.get_by_role('combobox',name='Часовой пояс')).to_contain_text('Как в системе')
                page.get_by_role('textbox',name='Название',exact=True).fill('Новая проверка')
                page.get_by_role('combobox',name='Часовой пояс').click()
                page.get_by_role('textbox',name='Поиск в списке').fill('Asia/Almaty')
                page.get_by_role('option',name='Алматы · Asia/Almaty',exact=True).click()
                page.get_by_role('button',name='Создать',exact=True).click()
                assert page.evaluate('__submitted[9]')=='Asia/Almaty'
                page.goto(url+'?busy&timezone=Asia%2FAlmaty')
                expect(page.get_by_role('combobox',name='Часовой пояс')).to_be_disabled()
                assert not errors,errors
                browser.close()
                print(json.dumps({'status':'PASS','checks':['system-default','all-iana-ids-present','custom-search-ru-almaty','super-submit-exact-iana-id','reset-system-empty','saved-zone-restored','utc-id','new-super-submit','disabled-while-applying'],'limits':['Mocked IPC; native per-Super CEF timezone acceptance is separate']},ensure_ascii=False))
        finally:
            server.shutdown();server.server_close()

if __name__=='__main__': run()
