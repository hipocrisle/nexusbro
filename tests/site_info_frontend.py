"""Real React site-info interaction checks with isolated mocked IPC.
No external TLS connection, actual certificate acceptance or native layering claim.
"""
import functools,http.server,json,pathlib,subprocess,tempfile,threading,os
from playwright.sync_api import sync_playwright,expect
ROOT=pathlib.Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='nexus-site-info-ui-') as td:
 p=pathlib.Path(td)
 entry='''import React from 'react';import{createRoot}from'react-dom/client';import{SiteInfoButton}from'./src/SiteInfo';import './src/tasks046.css';import './src/App.css';import './src/softDesign.css';const root=createRoot(document.getElementById('root'));window.tab={id:1,adres:'https://example.test/',browser_id:31,route_generation:2,zagruzka:false};window.change=(v)=>{window.tab={...window.tab,...v};root.render(<div className="navigaciya"><SiteInfoButton owner="work" tab={window.tab} onError={e=>window.uiError=e}/></div>)};window.change({});'''
 build="import{build}from'esbuild';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);await build({stdin:{contents:x.entry,resolveDir:process.cwd(),loader:'tsx'},bundle:true,format:'iife',outfile:x.output,jsx:'automatic'});"
 subprocess.run(['node','--input-type=module','-e',build],cwd=ROOT/'desktop',input=json.dumps({'entry':entry,'output':str(p/'ui.js')}),text=True,check=True,timeout=30)
 (p/'index.html').write_text('<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="ui.css"><div id="root"></div><script src="ui.js"></script>')
 class H(http.server.SimpleHTTPRequestHandler):
  def log_message(self,*a):pass
 server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(H,directory=p));threading.Thread(target=server.serve_forever,daemon=True).start()
 try:
  with sync_playwright() as pw:
   browser=pw.chromium.launch(channel=os.environ.get('NEXUSBRO_PLAYWRIGHT_CHANNEL','chrome') or None,headless=True,args=['--no-sandbox']);page=browser.new_page(viewport={'width':1000,'height':800});errors=[];external=[]
   page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:external.append(r.url) if not r.url.startswith(f'http://127.0.0.1:{server.server_port}/') else None)
   page.add_init_script('''window.__TAURI_EVENT_PLUGIN_INTERNALS__={unregisterListener:()=>{}};window.calls=[];window.requests=[];window.callbacks={};window.events={};let cb=0;window.__TAURI_INTERNALS__={metadata:{currentWindow:{label:'main'},currentWebview:{label:'main'}},transformCallback:f=>{callbacks[++cb]=f;return cb},unregisterCallback:()=>{},invoke:async(cmd,args)=>{calls.push({cmd,args});if(cmd==='plugin:event|listen'){events[args.event]=args.handler;return 1;}if(cmd==='obychnaya_komanda'){requests.push(args);return null;}return null;}};
window.reply=(i,extra={},owner='work')=>{const r=requests[i].komanda;callbacks[events['stranica-ui']]({event:'stranica-ui',id:1,payload:{super_id:owner,data:{tip:'site-info',request:r.request,id:r.id,browser_id:r.expected_browser,route_generation:r.expected_route_generation,expected_url:r.expected_url,state:'https',secure_connection:true,cert_status:65536,cert_error:false,content_status:0,tls_version:'TLS 1.3',reputation:'unknown',certificate:{subject_cn:'example.test',issuer_cn:'Fixture CA',issuer_org:['Fixture CA'],valid_from_unix_ms:1700000000000,valid_to_unix_ms:1900000000000,serial_hex:'AA:BB',sha256:'AA:BB:CC'},...extra}}});};''')
   page.goto(f'http://127.0.0.1:{server.server_port}/');page.wait_for_function('requests.length===1')
   page.evaluate("reply(0,{},'other-owner')");expect(page.locator('.site-info-button')).to_have_class('site-info-button unavailable')
   page.evaluate('reply(0)');expect(page.locator('.site-info-button')).to_have_class('site-info-button https')
   page.locator('.site-info-button').click();page.wait_for_function('requests.length===2');expect(page.get_by_role('dialog')).to_be_visible();page.evaluate('reply(1)')
   expect(page.locator('.site-info-dialog')).to_have_attribute('data-site-info-state','https');expect(page.get_by_text('Репутация сайта не проверена')).to_be_visible();expect(page.get_by_text('Движок не сообщил ошибок',exact=True)).to_be_visible()
   initial=page.get_by_role('dialog').bounding_box();page.get_by_role('button',name='Сертификат',exact=True).click();expect(page.locator('[data-site-info-sha256]')).to_have_text('AA:BB:CC');assert page.get_by_role('dialog').bounding_box()==initial
   page.get_by_role('button',name='Соединение',exact=True).click()
   page.set_viewport_size(dict(width=320,height=360))
   page.evaluate("document.documentElement.dataset.tema='svetlaya'")
   content=page.locator('.site-info-content')
   content.evaluate('e=>e.scrollTop=e.scrollHeight')
   assert content.evaluate('e=>e.scrollTop>0&&e.scrollWidth<=e.clientWidth')
   initial=page.get_by_role('dialog').bounding_box();page.get_by_role('button',name='Сертификат',exact=True).click();expect(page.locator('[data-site-info-sha256]')).to_have_text('AA:BB:CC');assert page.get_by_role('dialog').bounding_box()==initial
   assert content.evaluate('e=>e.scrollTop===0&&e.clientHeight>=110')
   if dest:=os.getenv('NEXUSBRO_UI_ARTIFACTS'):
    page.get_by_role('dialog').screenshot(path=str(pathlib.Path(dest)/'site-info-320.png'))
   page.set_viewport_size(dict(width=1000,height=800))
   page.keyboard.press('Escape');expect(page.get_by_role('dialog')).to_have_count(0);page.wait_for_function("calls.some(c=>c.cmd==='pokazat_dvizhki'&&c.args.vidno===true)")
   page.evaluate("change({id:2,browser_id:32,adres:'http://example.test/',route_generation:3})");page.wait_for_function('requests.length===3');page.evaluate('reply(1)');expect(page.locator('.site-info-button')).to_have_class('site-info-button unavailable');page.evaluate("reply(2,{state:'http',certificate:undefined,cert_error:undefined})");expect(page.locator('.site-info-button')).to_have_class('site-info-button http')
   page.locator('.site-info-button').click();page.wait_for_function('requests.length===4');page.evaluate("reply(3,{state:'http',certificate:undefined,cert_error:undefined})");expect(page.get_by_text('Соединение не зашифровано',exact=True)).to_be_visible()
   page.evaluate('change({zagruzka:true})');expect(page.get_by_role('dialog')).to_have_count(0);expect(page.locator('.site-info-button')).to_be_disabled()
   page.evaluate("change({zagruzka:false,adres:'about:blank'})");page.wait_for_function('requests.length===5');page.evaluate("reply(4,{state:'internal',certificate:undefined})");expect(page.locator('.site-info-button')).to_have_class('site-info-button internal')
   page.locator('.site-info-button').click();page.wait_for_function('requests.length===6');page.evaluate("reply(5,{state:'internal',certificate:undefined})");expect(page.get_by_text('Внутренняя страница браузера',exact=True)).to_be_visible();page.get_by_role('button',name='Сертификат',exact=True).click();expect(page.get_by_text('Сертификат не предоставлен',exact=True)).to_be_visible()
   geometry=[]
   for width in [1000,768,375,320]:
    page.set_viewport_size({'width':width,'height':800});rect=page.get_by_role('dialog').bounding_box();assert rect['x']>=0 and rect['x']+rect['width']<=width
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    assert page.locator('.site-info-content').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
    geometry.append({'width':width,'rect':rect})
   assert not errors,errors
   assert not external,external
   print(json.dumps({'status':'PASS','checks':['actualReact','ownerBinding','staleRequestReject','tabBrowserRouteBinding','nativeVisibilityHideRestore','TLSInformationalFlags','certificateFields','stableTabGeometry','HTTP','internalNoCertificate','navigationClose','320NoOverflow','noExternalRequests'],'geometry':geometry},ensure_ascii=False))
   browser.close()
 finally:server.shutdown();server.server_close()
