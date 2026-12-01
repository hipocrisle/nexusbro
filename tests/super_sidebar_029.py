"""Супер-рейка 0.2.29: подсказка только с именем и без фантомного скроллбара.

Разбор 0.2.28: скрытые ::after-боксы подсказок раздували scrollHeight рейки
(лишний вертикальный ползунок при нескольких суперах), а hover рисовал
гигантский узкий текст (proxy-URI + статусы, зажатые max-width:100% в ширину
панели). Здесь закреплено: при нескольких суперах вертикального переполнения
нет; подсказка — короткое имя своей строки, position:fixed у края рейки, шире
свёрнутой рейки, внутри viewport; при многих суперах колесо и клавиатура
прокручивают список без видимого ползунка, строки не скрываются.
Запускается в CI после сборки frontend; native-окно здесь не проверяется.
"""
import functools,http.server,json,pathlib,threading,os
from playwright.sync_api import sync_playwright,expect
root=pathlib.Path(__file__).resolve().parents[1]
class FrontendServer(http.server.SimpleHTTPRequestHandler):
 def do_GET(self):
  if self.path=='/favicon.ico':self.send_response(204);self.end_headers();return
  super().do_GET()
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(FrontendServer,directory=str(root/'desktop/dist')))
threading.Thread(target=server.serve_forever,daemon=True).start()
PROXY='vless://0123456789abcdef0123@node.example.test:443?security=reality&encryption=none&flow=xtls-rprx-vision&pbk=verylongpublickeymaterial1234567890&sni=mask.example.test&fp=chrome#Imported%20node%20with%20a%20very%20long%20display%20name'
# Тот же IPC-контракт, что и в frontend_controls.py; отличаются только
# spisok/nastrojki/aktivnaya — суперы генерируются по window.__superCount,
# каждый несёт огромный proxy-URI (негативная проверка подсказки).
mock=r'''window.__TAURI_EVENT_PLUGIN_INTERNALS__={unregisterListener:()=>{},listen:async()=>()=>{},once:async()=>()=>{}};window.__saved=null;window.__calls=[];window.__args=[];window.__active='super-0';window.__callbacks={};window.__events={};let cb=0;
window.__TAURI_INTERNALS__={metadata:{currentWindow:{label:'main'},currentWebview:{label:'main'}},transformCallback:(f)=>{window.__callbacks[++cb]=f;return cb;},unregisterCallback:()=>{},invoke:async(cmd,args)=>{
 window.__calls.push(cmd);window.__args.push({cmd,args});
 if(cmd==='browser_lock_status')return {locked:false,exists:false,revision:0};
 if(cmd==='nastrojki_poluchit')return {tema:'temnaya',shrift:'system',razmer_shrifta:14,plotnost:'udobno',masshtab_stranic:100,vyhody:[],panel_shirina:180,panel_svernuta:!!window.__collapsed,novaya_stranica:'about:blank',poisk:'duckduckgo',avtoobnovleniya:false,apparatnoe_uskorenie:false};
 if(cmd==='nastrojki_sohranit'){window.__saved=args.nastrojki;return args.nastrojki;}
 if(cmd==='spisok'){const names=['Работа','Личное','Приватная Super'];const n=window.__superCount||3;
  return Array.from({length:n},(_,i)=>({id:'super-'+i,nazvanie:names[i]||('Площадка '+String(i+1)+' с очень длинным именем вкладки'),adres:'about:blank',proxy:i===0?'':(window.__PROXY||''),zapushchena:i===0,sohranena:false,privatnaya:i===2,cvet:''}));}
 if(cmd==='sohranennye')return [];
 if(cmd==='obychnye_spisok')return {aktivnaya:1,vkladki:[{id:1,adres:'about:blank',zagolovok:'One',zakreplena:false,otlozhena:true}]};
 if(cmd==='aktivnaya')return window.__active;
 if(cmd==='dvizhok_est')return true;
 if(cmd==='biblioteka_podskazki')return [];
 if(cmd==='biblioteka_spisok')return [];
 if(cmd==='zagruzki_spisok')return [];
 if(cmd==='set_status')return {mode:'Напрямую',node:'',running:true,starting:false,tunnel_running:false,proxy_running:true};
 if(cmd==='schet_rezki')return [0,0];
 if(cmd==='uzly_podpiski')return [];
 if(cmd==='plugin:app|version')return 'test';
 if(cmd==='plugin:event|listen'){window.__events[args.event]=args.handler;return 1;}
 return null;
}};'''
def init_script(count,collapsed):
 return "window.__superCount=%d;window.__collapsed=%s;window.__PROXY=%s;"%(count,'true' if collapsed else 'false',json.dumps(PROXY))+mock
try:
 with sync_playwright() as pw:
  browser=pw.chromium.launch(channel=os.environ.get('NEXUSBRO_PLAYWRIGHT_CHANNEL','chrome') or None,headless=True,args=['--no-sandbox'])
  errors=[]
  def boot(count,collapsed,width,height):
   page=browser.new_page(viewport={'width':width,'height':height})
   page.add_init_script(init_script(count,collapsed))
   page.on('pageerror',lambda e:errors.append(str(e)))
   page.goto(f'http://127.0.0.1:{server.server_port}')
   page.locator('.vkladka[data-super-id="super-0"]').wait_for()
   if collapsed:page.locator('.okno.panel-svernuta').wait_for()
   page.wait_for_timeout(150)
   return page
  def hint_css(page,sid):
   return page.locator('.vkladka[data-super-id="'+sid+'"]').evaluate(
    "e=>{const p=getComputedStyle(e,'::after');return {content:p.content,position:p.position,left:parseFloat(p.left),top:parseFloat(p.top),width:parseFloat(p.width),maxWidth:parseFloat(p.maxWidth),visibility:p.visibility,pointer:p.pointerEvents}}")
  def hover_hint(page,sid):
   page.locator('.vkladka[data-super-id="'+sid+'"]').hover()
   page.wait_for_function("(sid)=>{const e=document.querySelector('.vkladka[data-super-id='+JSON.stringify(sid)+']');const p=e&&getComputedStyle(e,'::after');return p&&p.visibility==='visible'&&Number(p.opacity)>.99}",arg=sid)
   return hint_css(page,sid)
  def spisok_metrics(page):
   return page.evaluate("()=>{const s=document.querySelector('.spisok');return {over:s.scrollHeight-s.clientHeight,wide:s.scrollWidth-s.clientWidth,gutter:s.offsetWidth-s.clientWidth,count:s.querySelectorAll('.vkladka[data-super-id]').length}}")

  # Сцена 1: мало суперов, невысокое окно — фантомного переполнения нет.
  page=boot(5,False,900,420)
  m=spisok_metrics(page)
  assert m['count']==5,m
  assert m['over']<=1,('phantom vertical overflow returned',m)
  assert m['wide']<=1,m
  rows=page.evaluate("()=>[...document.querySelectorAll('.vkladka[data-super-id]')].map(e=>({id:e.dataset.superId,hint:e.getAttribute('data-super-hint'),name:e.getAttribute('data-super-name'),title:e.getAttribute('title'),innerTitles:e.querySelectorAll('[title]').length}))")
  assert len(rows)==5,rows
  for r in rows:
   assert isinstance(r['hint'],str) and isinstance(r['name'],str),r
   for field in (r['hint'],r['name']):
    assert 'vless' not in field and 'node.example.test' not in field and 'прямое соединение' not in field,('proxy/status leak',r)
   assert r['title'] is None and r['innerTitles']==0,('native title is forbidden',r)
  assert rows[0]['name']=='Работа' and rows[0]['hint'].startswith('Работа'),rows[0]
  assert rows[2]['name']=='Приватная Super — приватная супер-вкладка',rows[2]
  assert rows[2]['hint'].startswith('Приватная Super'),rows[2]
  assert rows[4]['name'].startswith('Площадка 5'),rows[4]
  rail=page.locator('.reika').bounding_box()
  rail_right=rail['x']+rail['width']
  h1=hover_hint(page,'super-1')
  assert h1['position']=='fixed',h1
  assert 'Личное' in h1['content'] and 'Работа' not in h1['content'],('same-row name',h1)
  assert 'vless' not in h1['content'] and 'прямое соединение' not in h1['content'],h1
  assert h1['pointer']=='none',h1
  assert h1['left']>=rail_right-1.5,(rail,h1)
  assert h1['left']+h1['width']<=900+0.5,('horizontal viewport overflow',h1)
  assert 8<=h1['top']<=420-39,('vertical viewport clamp',h1)
  h0=hover_hint(page,'super-0')
  assert 'Работа' in h0['content'] and 'Личное' not in h0['content'],('same-row name',h0)
  h4=hover_hint(page,'super-4')
  assert 'Площадка 5' in h4['content'],h4
  assert h4['width']<=320.5 and h4['left']+h4['width']<=900+0.5,h4
  page.close()

  # Сцена 2: много суперов — список прокручивается колесом и клавиатурой,
  # видимого ползунка нет, строки не скрываются.
  page2=boot(40,False,1280,820)
  m=spisok_metrics(page2)
  assert m['count']==40,m
  assert m['over']>100,('many supers must scroll',m)
  assert m['gutter']==0,('visible scrollbar gutter',m)
  page2.locator('.spisok').hover()
  page2.mouse.wheel(0,400)
  page2.wait_for_timeout(150)
  st=page2.evaluate("document.querySelector('.spisok').scrollTop")
  assert st>0,('wheel scroll lost',st)
  page2.locator('.vkladka[data-super-id="super-0"]').focus()
  for i in (1,2,3):
   page2.keyboard.press('Tab')
   active=page2.evaluate("document.activeElement&&document.activeElement.dataset?document.activeElement.dataset.superId||'':''")
   assert active=='super-%d'%i,('keyboard order',i,active)
  page2.locator('.vkladka[data-super-id="super-39"]').focus()
  page2.wait_for_timeout(100)
  m2=page2.evaluate("()=>{const s=document.querySelector('.spisok'),last=document.querySelector('.vkladka[data-super-id=\\\"super-39\\\"]'),sr=s.getBoundingClientRect(),lr=last.getBoundingClientRect();return {st:s.scrollTop,listTop:sr.top,listBottom:sr.bottom,rowTop:lr.top,rowBottom:lr.bottom}}")
  assert m2['st']>100,('focus did not scroll the list',m2)
  assert m2['rowTop']>=m2['listTop']-1 and m2['rowBottom']<=m2['listBottom']+1,('focused row not revealed',m2)
  assert spisok_metrics(page2)['count']==40,'rows must never be hidden'
  h39=hover_hint(page2,'super-39')
  assert 'Площадка 40' in h39['content'],h39
  assert 8<=h39['top']<=820-39,('vertical clamp after scroll',h39)
  assert h39['left']+h39['width']<=1280+0.5,h39
  page2.close()

  # Сцена 3: свёрнутая рейка — hover показывает полное имя шире рейки.
  page3=boot(5,True,1280,820)
  rail=page3.locator('.reika').bounding_box()
  assert rail['width']<=53,rail
  rail_right=rail['x']+rail['width']
  krat=page3.locator('.vkladka[data-super-id="super-0"] .kratkoe-imya')
  expect(krat).to_be_visible()
  assert krat.inner_text()=='Раб',krat.inner_text()
  assert not page3.locator('.vkladka[data-super-id="super-0"] .imya').is_visible()
  m=spisok_metrics(page3)
  assert m['over']<=1,('phantom vertical overflow in collapsed rail',m)
  h=hover_hint(page3,'super-4')
  assert 'Площадка 5' in h['content'] and 'длинным именем' in h['content'],('full name in collapsed hover',h)
  assert h['maxWidth']>=300,('hint width still constrained to the rail',h)
  assert h['width']>rail['width'],('painted hint narrower than the rail',h,rail)
  assert h['left']>=rail_right-1.5 and h['left']+h['width']<=1280+0.5,h
  assert 8<=h['top']<=820-39,h
  h2=hover_hint(page3,'super-2')
  assert 'Приватная Super' in h2['content'] and 'приватная' in h2['content'],('private indicator',h2)
  page3.close()

  assert not errors,errors
  print(json.dumps({'few_supers_no_phantom_scroll':True,'hint_name_only_no_proxy':True,'hint_fixed_wider_than_rail':True,'same_row_name':True,'viewport_clamped':True,'many_supers_wheel_keyboard_scroll':True,'no_visible_thumb':True,'collapsed_full_name':True,'native_title_absent':True}))
  browser.close()
finally:
 server.shutdown()
