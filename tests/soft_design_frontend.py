"""Bounded UI checks of real settings/protection components, with mocked IPC.

This is not native CEF layering, real network blocking, certificate validation,
or a browser release acceptance. Fixtures contain deliberately unusual values
so replacing real journal data with prototype demo numbers fails these checks.
"""
import functools
import http.server
import json
import os
import pathlib
import re
import subprocess
import tempfile
import threading
from playwright.sync_api import sync_playwright, expect

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENTRY = r'''
import React,{useState} from 'react';
import {createRoot} from 'react-dom/client';
import Nastrojki,{poUmolchaniyu} from './src/Nastrojki';
import Blokirovki from './src/Blokirovki';
import SecuritySettings from './src/SecuritySettings';
import BackupDialog from './src/BackupDialog';
import PopupMenu from './src/PopupMenu';
import './src/App.css';
import './src/softDesign.css';
const journal={vklyuchena:true,zarezano:17,udaleny_elementy:3,propushcheno:101,pravila_vsego:83,
 summy:[['doubleclick.net',11],['google-analytics.com',6]],
 zapisi:[{domen:'ad.doubleclick.net',pravilo:'doubleclick.net',metod:'CONNECT',vremya_ms:1733270400000,kolichestvo:11},
 {domen:'google-analytics.com',pravilo:'google-analytics.com',metod:'CEF',vremya_ms:1733270401000,kolichestvo:6},
 {domen:'article.example.test',pravilo:'page-ad-selector',metod:'DOM',vremya_ms:1733270402000,kolichestvo:3}]};
function Host(){
 const [value,setValue]=useState({...poUmolchaniyu});
 const [open,setOpen]=useState(true);
 React.useLayoutEffect(()=>{document.documentElement.dataset.tema=new URLSearchParams(location.search).get('theme')||value.tema;},[value.tema]);
 window.__externalSettings=patch=>setValue(previous=>({...previous,...patch}));window.__externalState=value;
 const mode=new URLSearchParams(location.search).get('mode')||'settings';
 const save=async(n)=>{window.__saveCalls.push(structuredClone(n));window.__inFlight++;window.__maxInFlight=Math.max(window.__maxInFlight,window.__inFlight);
  await new Promise(resolve=>setTimeout(resolve,window.__saveDelay||30));
  window.__inFlight--;if(window.__rejectSaves){throw new Error('Проверочный отказ записи');}
  window.__saved=structuredClone(n);setValue(n);
 };
 if(mode==='menu')return <PopupMenu/>;
 return <div className='okno' style={{'--reika-w':'180px'}}><aside className='reika'/><main className='kolonka'><div className='polosa'/><div className='pole'/></main>
 {open&&(mode==='security'?<SecuritySettings onClose={()=>setOpen(false)}/>:
 mode==='backup'?<BackupDialog onClose={()=>setOpen(false)}/>:
 mode==='settings'?<Nastrojki value={value} onSave={save} onClose={()=>{window.__closed++;setOpen(false);}}/>:
 mode==='protection'?<Blokirovki journal={new URLSearchParams(location.search).has('empty')?{...journal,zarezano:0,udaleny_elementy:0,propushcheno:0,summy:[],zapisi:[]}:journal} name='Проверочный профиль' onClose={()=>{window.__closed++;setOpen(false);}}/>:null)}</div>;
}
createRoot(document.getElementById('root')).render(<Host/>);
'''
INIT = r'''
window.__saveCalls=[];window.__saved=null;window.__closed=0;window.__inFlight=0;window.__maxInFlight=0;window.__rejectSaves=false;
window.__TAURI_INTERNALS__={invoke:async(cmd,args)=>{
 const name='Проект_'+ 'длинноеимя'.repeat(8);
 if(cmd==='security_vault')return {exists:true,unlocked:true};
 if(cmd==='security_passwords')return [];
 if(cmd==='security_account')return {configured:true,logged_in:true,username:'fixture',server:'https://example.test'};
 if(cmd==='security_sync'&&args.action==='run')throw new Error('Проверочный отказ синхронизации');
 if(cmd==='security_sync'&&args.action==='status')return {selection:{settings:true,bookmarks:false,supers:[],passwords:[]},available_supers:[{id:'one',name}]};
 if(cmd==='security_sync'&&args.action==='history')return {entries:Array.from({length:25},(_,i)=>({entry_id:String(i),name:name+i,created_at:1795000000000,currently_exists:false}))};
 if(cmd==='security_sync'&&args.action==='history_preview')return {entry_id:args.data.entry_id,name:name+args.data.entry_id,restores_saved_only:true};
 if(cmd==='security_backup'&&args.action==='preview_config')return {kind:'config',token:'mock',supers:[{id:'one',name}],local_routes:[],local_supers:[]};
 if(cmd==='plugin:event|emit')return null;
 if(cmd==='plugin:app|version')return __APP_VERSION__;
 if(cmd==='popup_menu_data'&&location.search.includes('matrix')){
   const colors={};
   for(const name of ['--fon','--fon2','--fon3','--tekst','--tiho','--kraj','--akcent']){
     const hex=getComputedStyle(document.documentElement).getPropertyValue(name).trim();
     colors[name]=hex.slice(1).match(/../g).map(pair=>parseInt(pair,16));
   }
   return {items:[{text:'Новое окно\tCtrl+N',enabled:true},{text:'Недоступно',enabled:false},null,
    {text:'✓ Показывать закладки',enabled:true},{text:'Настройки',enabled:true},null,
    {text:'Закрыть окно\tCtrl+Shift+W',enabled:true}],theme:{colors,font_family:'sans-serif',font_size:14}};
 }
 if(cmd==='popup_menu_choose')window.__chosen=args.index;
 if(cmd==='popup_menu_data')return {items:[{text:'Новое окно',enabled:true},{text:'Недоступно',enabled:false},null,{text:'Закрыть окно\tCtrl+Shift+W',enabled:true}],theme:{colors:{'--fon2':[43,44,49],'--tekst':[234,235,239],'--tiho':[161,164,174],'--kraj':[65,67,75],'--fon3':[54,56,63]},font_family:'sans-serif',font_size:14}};
 if(cmd==='popup_menu_ready'||cmd==='popup_menu_choose'||cmd==='popup_menu_dismiss')return null;
 throw new Error('Unexpected mocked command: '+cmd);
}};
'''


def geometry(page, selector):
    return page.locator(selector).evaluate('e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}}')


def assert_contained(page):
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), 'Document horizontal overflow'
    for selector in ('.settings-content', '.settings-layout', '.protection-workspace', '.protection-journal-tools'):
        loc = page.locator(selector)
        if loc.count():
            assert loc.evaluate('e=>e.scrollWidth<=e.clientWidth+1'), selector+' horizontal overflow'


def check_theme_layout(page, artifact_dir):
    nav = page.get_by_role('navigation', name='Разделы настроек')
    for width, rail, columns in [(1100, 180, 4), (1100, 320, 2), (900, 180, 2), (900, 400, 2), (768, 180, 2), (720, 180, 2), (700, 320, 1)]:
        page.set_viewport_size({'width':width,'height':650})
        page.locator('.okno').evaluate("(e,w)=>e.style.setProperty('--reika-w',w+'px')",rail)
        assert_contained(page)
        assert page.locator('.theme-grid').evaluate("e=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==columns, (width,rail)
        assert page.locator('.theme-option').evaluate_all("bs=>bs.every(b=>b.scrollWidth<=b.clientWidth+1)")
        assert nav.locator('[aria-current=page]').count()==1
        if width==900 and rail==400:
            icons = []
            for name in ('Приватность', 'Пароли, аккаунт и синхронизация'):
                button = nav.get_by_role('button', name=name, exact=True)
                expect(button).to_be_visible()
                expect(button.locator('span')).to_be_hidden()
                expect(button.locator('svg')).to_be_visible()
                icons.append(button.locator('svg path').get_attribute('d'))
            assert all(icons) and icons[0]!=icons[1], 'Compact privacy and password icons must differ'
        if width==1100 and rail==180:
            assert nav.get_by_role('button',name='Вкладки и поиск').locator('span').evaluate(
                'e=>e.offsetHeight<=parseFloat(getComputedStyle(e).lineHeight)+1')
        selected = page.locator('.theme-option[aria-pressed=true]')
        assert selected.locator('svg').count()==1
        assert selected.evaluate("""b=>{
            const tick=b.querySelector('svg').getBoundingClientRect();
            const swatch=b.querySelector('.theme-swatch').getBoundingClientRect();
            return tick.top>=swatch.bottom && tick.right<=b.getBoundingClientRect().right;
        }""")
    page.locator('.okno').evaluate("e=>e.style.setProperty('--reika-w','180px')")
    page.set_viewport_size({'width':1100,'height':800})
    for name, theme in [('Светлая','svetlaya'),('Графит','grafit')]:
        page.get_by_role('button',name=name,exact=True).click()
        page.wait_for_function("theme=>document.documentElement.dataset.tema===theme",arg=theme)
        if artifact_dir:
            page.locator('.settings-workspace').screenshot(animations='disabled',path=str(pathlib.Path(artifact_dir)/f'settings-{theme}.png'))
    page.set_viewport_size({'width':900,'height':540})
    nav.get_by_role('button',name='Горячие клавиши').click()
    content = page.locator('.settings-content')
    assert content.evaluate("e=>{e.scrollTop=e.scrollHeight;return e.scrollTop>0}")
    nav.get_by_role('button',name='Внешний вид').click()
    assert content.evaluate('e=>e.scrollTop')==0, 'Previous section scroll hid title'


def check_settings_pages(page, url, artifacts):
    for theme in ('temnaya','grafit','nexus','okean','sliva','pesok','svetlaya','sistemnaya'):
        page.set_viewport_size({'width':900,'height':560})
        for mode in ('settings','security','backup'):
            page.goto(f'{url}?mode={mode}&theme={theme}')
            page.locator('.okno').evaluate("e=>e.style.setProperty('--reika-w','400px')")
            dialog=page.get_by_role('dialog')
            expect(dialog).to_be_visible()
            if mode=='security':
                dialog.get_by_role('button',name='Синхронизация',exact=True).click()
                expect(dialog.get_by_text('Что синхронизировать')).to_be_visible()
            if artifacts and theme in ('nexus','svetlaya'):
                dialog.screenshot(path=str(pathlib.Path(artifacts)/f'{mode}-compact-{theme}.png'),animations='disabled')
            if mode=='security':
                dialog.locator('summary').filter(has_text='Корзина и история').click()
                dialog.get_by_role('button',name='Показать историю').click()
                trigger=dialog.get_by_role('button',name='Посмотреть восстановление').first
                trigger.click()
                preview=dialog.get_by_role('region',name='Предпросмотр восстановления')
                expect(preview).to_be_in_viewport(timeout=1500)
                if artifacts and theme in ('nexus','svetlaya'):
                    dialog.screenshot(path=str(pathlib.Path(artifacts)/f'history-{theme}.png'),animations='disabled')
                preview.get_by_role('button',name='Отмена').click()
                expect(trigger).to_be_focused()
                dialog.get_by_role('button',name='Синхронизировать сейчас').click()
                expect(dialog.get_by_role('alert')).to_contain_text('Проверочный отказ синхронизации')
                expect(dialog.get_by_role('alert')).to_be_in_viewport(timeout=1000)
                dialog.get_by_role('button',name='Пароли',exact=True).click()
                assert page.locator('.security-content').evaluate('e=>e.scrollTop===0')
            if mode=='backup':
                dialog.get_by_role('button',name='Импортировать настройки').click()
                expect(dialog.get_by_role('heading',name='Предпросмотр импорта')).to_be_in_viewport()
                expect(dialog.get_by_role('checkbox')).not_to_be_checked()
                expect(dialog.get_by_role('button',name='Подтвердить импорт')).to_be_disabled()
            assert dialog.locator('.settings-content,.security-content,fieldset').evaluate_all(
                'nodes=>nodes.length>0&&nodes.every(e=>e.scrollWidth<=e.clientWidth+1)'), (theme,mode)


def run():
    results = []
    with tempfile.TemporaryDirectory(prefix='nexusbro-soft-ui-') as directory:
        folder = pathlib.Path(directory)
        build = '''import {build} from 'esbuild';const c=JSON.parse(await new Promise(resolve=>{let s='';process.stdin.on('data',d=>s+=d);process.stdin.on('end',()=>resolve(s));}));await build({stdin:{contents:c.entry,resolveDir:process.cwd(),loader:'tsx'},bundle:true,format:'iife',outfile:c.output,jsx:'automatic'});'''
        subprocess.run(['node','--input-type=module','-e',build],input=json.dumps({'entry':ENTRY,'output':str(folder/'ui.js')}),text=True,cwd=ROOT/'desktop',check=True,timeout=30)
        (folder/'index.html').write_text('<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="ui.css"><div id="root"></div><script src="ui.js"></script>')
        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self,*_):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=folder))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel=os.environ.get('NEXUSBRO_PLAYWRIGHT_CHANNEL','chrome') or None,headless=True,args=['--no-sandbox'])
                page=browser.new_page(viewport={'width':1100,'height':800})
                errors=[];external=[]
                page.on('pageerror',lambda e: errors.append(str(e)))
                url=f'http://127.0.0.1:{server.server_port}/'
                page.on('request',lambda r: external.append(r.url) if not r.url.startswith(url) else None)
                version=json.loads((ROOT/'desktop/src-tauri/tauri.conf.json').read_text(encoding='utf-8'))['version']
                page.add_init_script(INIT.replace('__APP_VERSION__', json.dumps(version)))
                page.goto(url)
                expect(page.get_by_role('dialog',name='Настройки NexusBro')).to_be_visible()
                assert page.get_by_role('button',name='Сохранить',exact=True).count()==0
                assert page.get_by_role('button',name='Сброс',exact=True).count()==0
                assert page.evaluate('__saveCalls.length')==0, 'Initial mount must not save'
                for key in ['Shift+Tab']+['Tab']*24:
                    page.keyboard.press(key)
                    assert page.evaluate("!!document.activeElement.closest('.nastrojki-okno')"), 'Settings keyboard focus escaped workspace'
                themes=['Полночь','Светлая','Графит','Nexus','Океан','Слива','Песок','Как в системе']
                for name in themes:
                    expect(page.get_by_role('button',name=name,exact=True)).to_be_visible()
                page.get_by_role('button',name='Графит',exact=True).click()
                page.wait_for_function("__saved&&__saved.tema==='grafit'")
                expect(page.get_by_role('dialog',name='Настройки NexusBro')).to_be_visible()
                page.get_by_role('combobox',name='Шрифт интерфейса').click()
                expect(page.get_by_role('listbox')).to_be_visible()
                page.keyboard.press('End')
                saved=page.locator('.vybor-popup [aria-selected=true]')
                highlighted=page.locator('.vybor-popup [data-highlight=true]')
                expect(highlighted).to_have_css('outline-style','solid')
                assert saved.evaluate("el=>getComputedStyle(el,'::after').borderBottomWidth==='2px'")
                page.keyboard.press('Home')
                page.get_by_role('option',name='Arial',exact=True).click()
                page.wait_for_function("__saved.shrift==='arial'")
                assert page.get_by_role('listbox').count()==0
                for width in (1100,900,768):
                    page.set_viewport_size({'width':width,'height':800})
                    first=geometry(page,'.nastrojki-okno')
                    for section in ('Внешний вид','Вкладки и поиск','Сеть и VPN','Приватность','Обновления и версия'):
                        page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name=section,exact=True).click()
                        assert geometry(page,'.nastrojki-okno')==first, section+' shifted workspace'
                        assert_contained(page)
                results.append('settings-preserved-themes/autosave/custom-select/stable-sections')
                artifact_dir=os.environ.get('NEXUSBRO_UI_ARTIFACTS')
                if artifact_dir:
                    pathlib.Path(artifact_dir).mkdir(parents=True,exist_ok=True)
                    page.set_viewport_size({'width':1100,'height':800})
                    page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name='Внешний вид',exact=True).click()
                    page.screenshot(animations='disabled',path=str(pathlib.Path(artifact_dir)/'settings.png'))
                page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name='Внешний вид',exact=True).click()
                check_theme_layout(page, artifact_dir)
                results.append('settings-adaptive-grid/selection/section-scroll/compact-nav')
                page.evaluate('window.__saveDelay=200')
                page.get_by_role('button',name='Nexus',exact=True).click()
                page.get_by_role('button',name='Слива',exact=True).click()
                page.get_by_role('button',name='Песок',exact=True).click()
                page.get_by_role('button',name='Закрыть настройки',exact=True).click()
                page.wait_for_function('__closed===1')
                assert page.evaluate('__saved.tema')=='pesok', 'Closing lost latest setting'
                assert page.evaluate('__maxInFlight')==1, 'Writes ran concurrently'
                results.append('settings-latest-write/close-flush/serialized-writes')
                page.goto(url)
                page.evaluate('window.__rejectSaves=true')
                page.get_by_role('button',name='Графит',exact=True).click()
                expect(page.get_by_role('alert')).to_contain_text('Проверочный отказ записи')
                page.get_by_role('button',name='Закрыть настройки',exact=True).click()
                page.wait_for_function('__inFlight===0')
                expect(page.get_by_role('dialog',name='Настройки NexusBro')).to_be_visible()
                assert page.evaluate('__closed')==0
                page.evaluate('window.__rejectSaves=false')
                page.get_by_role('button',name='Повторить',exact=True).click()
                page.wait_for_function("__saved&&__saved.tema==='grafit'")
                expect(page.get_by_role('alert')).to_have_count(0)
                page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name='Вкладки и поиск',exact=True).click()
                page.get_by_role('textbox',name='Страница новой вкладки').fill('https://')
                page.get_by_role('button',name='Закрыть настройки',exact=True).click()
                expect(page.get_by_role('dialog',name='Настройки NexusBro')).to_be_visible()
                assert page.evaluate('__saved.novaya_stranica')=='nb-start://newtab'
                page.get_by_role('textbox',name='Страница новой вкладки').fill('https://page.example.test/start')
                page.get_by_role('button',name='Закрыть настройки',exact=True).click()
                page.wait_for_function('__closed===1')
                assert page.evaluate('__saved.novaya_stranica')=='https://page.example.test/start'
                results.append('settings-failure-stays-open/retry/incomplete-url-not-persisted/close-flush-url')
                page.goto(url)
                page.evaluate("__externalSettings({novaya_stranica:'https://external.example.test/from-sync'})")
                page.wait_for_function("__externalState.novaya_stranica==='https://external.example.test/from-sync'")
                page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name='Вкладки и поиск',exact=True).click()
                expect(page.get_by_role('textbox',name='Страница новой вкладки')).to_have_value('https://external.example.test/from-sync')
                page.get_by_role('button',name='Закрыть настройки',exact=True).click()
                page.wait_for_function('__closed===1')
                assert page.evaluate('__saveCalls.length')==0, 'Untouched URL overwrote an external setting'
                assert page.evaluate('__externalState.novaya_stranica')=='https://external.example.test/from-sync'
                page.goto(url)
                page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name='Вкладки и поиск',exact=True).click()
                page.get_by_role('textbox',name='Страница новой вкладки').fill('https://')
                page.evaluate("__externalSettings({novaya_stranica:'https://external.example.test/newer'})")
                page.wait_for_function("__externalState.novaya_stranica==='https://external.example.test/newer'")
                expect(page.get_by_role('textbox',name='Страница новой вкладки')).to_have_value('https://')
                page.get_by_role('button',name='Закрыть настройки',exact=True).click()
                expect(page.get_by_role('dialog',name='Настройки NexusBro')).to_be_visible()
                assert page.evaluate('__saveCalls.length')==0, 'Invalid URL draft was persisted'
                page.get_by_role('textbox',name='Страница новой вкладки').fill('https://local.example.test/completed')
                page.get_by_role('button',name='Закрыть настройки',exact=True).click()
                page.wait_for_function('__closed===1')
                assert page.evaluate('__saved.novaya_stranica')=='https://local.example.test/completed'
                page.goto(url)
                page.evaluate('window.__rejectSaves=true')
                page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name='Вкладки и поиск',exact=True).click()
                page.get_by_role('textbox',name='Страница новой вкладки').fill('https://local.example.test/retry')
                page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name='Внешний вид',exact=True).click()
                expect(page.get_by_role('alert')).to_contain_text('Проверочный отказ записи')
                page.evaluate("__externalSettings({novaya_stranica:'https://external.example.test/rollback'})")
                page.wait_for_function("__externalState.novaya_stranica==='https://external.example.test/rollback'")
                page.get_by_role('navigation',name='Разделы настроек').get_by_role('button',name='Вкладки и поиск',exact=True).click()
                expect(page.get_by_role('textbox',name='Страница новой вкладки')).to_have_value('https://local.example.test/retry')
                page.evaluate('window.__rejectSaves=false')
                page.get_by_role('button',name='Повторить',exact=True).click()
                page.wait_for_function("__saved&&__saved.novaya_stranica==='https://local.example.test/retry'")
                expect(page.get_by_role('alert')).to_have_count(0)
                results.append('settings-external-url-synchronized/no-stale-write/invalid-draft-preserved/failed-pending-retained')
                page.goto(url+'?mode=protection')
                expect(page.get_by_text('Защита и блокировки',exact=True)).to_be_visible()
                for count in ('17','3','101'):
                    expect(page.locator('.protection-statistics strong').filter(has_text=re.compile('^'+count+'$'))).to_be_visible()
                assert page.get_by_text('Пример данных',exact=True).count()==0
                expect(page.get_by_text('Google Ads / DoubleClick',exact=True)).to_be_visible()
                page.get_by_role('button',name='События',exact=True).click()
                search=page.get_by_role('textbox',name='Поиск в журнале защиты')
                search.fill('doubleclick')
                expect(search).to_be_focused()
                expect(search).to_have_css('outline-style','none')
                expect(page.locator('.protection-search')).to_have_css('outline-style','solid')
                expect(page.locator('.protection-entry')).to_have_count(1)
                page.locator('.protection-entry summary').click()
                expect(page.get_by_text('doubleclick.net',exact=True)).to_be_visible()
                expect(page.get_by_text('Список доменов прокси',exact=True)).to_be_visible()
                search.fill('analytics')
                expect(page.locator('.protection-entry')).to_have_count(1)
                page.locator('.protection-entry summary').click()
                expect(page.get_by_text('Правила ресурсов CEF',exact=True)).to_be_visible()
                search.fill('page-ad-selector')
                expect(page.locator('.protection-entry')).to_have_count(1)
                page.locator('.protection-entry summary').click()
                expect(page.get_by_text('Правила очистки страницы',exact=True)).to_be_visible()
                for width in (1100,900,768):
                    page.set_viewport_size({'width':width,'height':800})
                    assert_contained(page)
                results.append('protection-real-fixture-values/filter/source/rules/geometry')
                search.fill('')
                if artifact_dir:
                    page.set_viewport_size({'width':1100,'height':800})
                    page.screenshot(animations='disabled',path=str(pathlib.Path(artifact_dir)/'protection.png'))
                page.goto(url+'?mode=protection&empty')
                expect(page.get_by_text('Заблокированных событий пока нет',exact=True)).to_be_visible()
                for strong in page.locator('.protection-statistics strong').all():
                    expect(strong).to_have_text('0')
                expect(page.locator('.protection-entry')).to_have_count(0)
                results.append('protection-empty-is-zero/no-invented-blocks')
                page.goto(url+'?mode=menu')
                expect(page.get_by_role('menuitem',name='Новое окно',exact=True)).to_be_visible()
                expect(page.get_by_role('menuitem',name='Недоступно',exact=True)).to_be_disabled()
                assert page.locator('.nexus-popup-menu').evaluate("e=>getComputedStyle(e).backgroundColor")=='rgb(43, 44, 49)'
                menu=page.get_by_role('menu',name='Меню NexusBro')
                expect(menu).to_be_focused()
                page.keyboard.press('ArrowDown')
                expect(menu.get_by_role('menuitem',name='Новое окно')).to_be_focused()
                page.keyboard.press('ArrowDown')
                last=menu.get_by_role('menuitem',name='Закрыть окно')
                expect(last).to_be_focused()
                expect(last).to_have_css('outline-style','solid')
                expect(last.locator('kbd')).to_have_text('Ctrl+Shift+W')
                results.append('owned-popup-theme/disabled-action/keyboard-focus')
                page.set_viewport_size(dict(width=252,height=202))
                for theme in ('temnaya','grafit','nexus','okean','sliva','pesok','svetlaya','sistemnaya'):
                    page.goto(url+'?mode=menu&matrix&theme='+theme)
                    expect(menu).to_be_focused()
                    assert menu.evaluate('el=>el.scrollHeight===el.clientHeight&&el.scrollWidth===el.clientWidth')
                    first=menu.get_by_role('menuitem',name='Новое окно')
                    first.hover()
                    page.keyboard.press('End')
                    expect(last).to_be_focused()
                    expect(last).to_have_css('outline-style','solid')
                    expect(first).to_have_css('background-color','rgba(0, 0, 0, 0)')
                    assert menu.locator('[data-checked] b').evaluate("e=>getComputedStyle(e).color!==getComputedStyle(e.parentElement).color")
                    if artifact_dir:
                        menu.screenshot(path=str(pathlib.Path(artifact_dir)/f'menu-{theme}.png'),animations='disabled')
                    page.keyboard.press('Home')
                    page.keyboard.press('ArrowDown')
                    expect(menu.locator('[data-checked]')).to_be_focused()
                    page.keyboard.press('Enter')
                    page.wait_for_function('window.__chosen===3',timeout=2000)
                page.set_viewport_size(dict(width=150,height=120))
                last.hover()
                expect(last).to_have_attribute('title','Закрыть окно · Ctrl+Shift+W')
                results.append('owned-popup-eight-themes/selection/ellipsis-hint')
                check_settings_pages(page, url, artifact_dir)
                results.append("settings/security/history/backup-eight-themes")
                assert not errors,errors
                assert not external,external
                browser.close()
        finally:
            server.shutdown();server.server_close()
    print(json.dumps({'status':'PASS','checks':results,'limits':['Mocked IPC; no native CEF/window-layering acceptance','No real site traffic or ad blocking validation']},ensure_ascii=False))


if __name__=='__main__':
    run()
