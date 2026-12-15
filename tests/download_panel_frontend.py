"""Frontend-only download popup contract; native layering is tested separately."""
import functools,http.server,json,pathlib,threading,os
from playwright.sync_api import sync_playwright,expect
root=pathlib.Path(__file__).resolve().parents[1]
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(http.server.SimpleHTTPRequestHandler,directory=str(root/'desktop/dist')))
threading.Thread(target=server.serve_forever,daemon=True).start()
mock=r'''window.__events={};window.__callbacks={};window.__calls=[];let seq=0;
window.__rows=[{id:'one',super_id:'fixture',name:'test.zip',path:'/private/test.zip',percent:25,received:256,total:1024,speed:128,status:'Загружается'}];
window.__TAURI_INTERNALS__={metadata:{currentWindow:{label:'menu-1'},currentWebview:{label:'menu-1'}},transformCallback:f=>{window.__callbacks[++seq]=f;return seq;},unregisterCallback:()=>{},invoke:async(cmd,args)=>{
 window.__calls.push({cmd,args});
 if(cmd==='popup_menu_data')return {view:'downloads',items:[{text:'Все загрузки',enabled:true}],theme:{colors:{'--fon':[12,16,24],'--fon2':[18,23,32],'--fon3':[30,38,50],'--tekst':[220,230,240],'--tiho':[150,160,180],'--kraj':[50,60,70],'--akcent':[70,140,230]},font_family:'sans-serif',font_size:14}};
 if(cmd==='popup_downloads_list')return window.__rows;
 if(cmd==='popup_download_action'){
  if(window.__hold===args.id)await new Promise(resolve=>window.__release=resolve);
  if(window.__failure)throw new Error(window.__failure);
 }
 if(cmd==='plugin:event|listen'){window.__events[args.event]=args.handler;return 1;}
 return null;
}};
window.__update=rows=>{window.__rows=rows;const cb=window.__events['zagruzki-izmenilis'];if(cb)window.__callbacks[cb]({event:'zagruzki-izmenilis',id:1,payload:null});};'''
try:
 with sync_playwright() as pw:
  browser=pw.chromium.launch(channel=os.environ.get('NEXUSBRO_PLAYWRIGHT_CHANNEL','chrome') or None,headless=True,args=['--no-sandbox'])
  page=browser.new_page(viewport={'width':416,'height':252});page.add_init_script(mock)
  errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
  page.goto(f'http://127.0.0.1:{server.server_port}/?popup=menu')
  expect(page.get_by_role('dialog',name='Загрузки')).to_be_visible()
  progress=page.get_by_role('progressbar');expect(progress).to_have_attribute('value','25')
  expect(page.get_by_text('128 Б/с',exact=False)).to_be_visible()
  assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
  assert page.locator('.downloads-panel-list').evaluate('e=>e.scrollHeight<=e.clientHeight'), 'one file should fit without internal scrolling'
  page.get_by_role('button',name='Пауза',exact=True).click()
  assert page.evaluate("__calls.some(c=>c.cmd==='popup_download_action'&&c.args.id==='one'&&c.args.superId==='fixture'&&c.args.action==='pause')")
  page.evaluate("__update([{...__rows[0],received:768,percent:75}])")
  expect(progress).to_have_attribute('value','75')
  page.evaluate("__update([{...__rows[0],total:0,percent:-1}])")
  assert not progress.get_attribute('value')
  page.evaluate("__update([{...__rows[0],status:'Готово'}])")
  expect(progress).to_have_count(0)
  page.get_by_role('button',name='Открыть файл',exact=True).click()
  page.get_by_role('button',name='Показать в папке',exact=True).click()
  assert page.evaluate("['open','folder'].every(a=>__calls.some(c=>c.cmd==='popup_download_action'&&c.args.action===a))")
  # Short popup, large text, two filenames that differ only at the end.
  page.set_viewport_size({'width':320,'height':360})
  names=['Годовой отчёт за '+('2026_'*12)+ext for ext in ('.txt','.exe')]
  page.evaluate("""names=>{
   document.documentElement.style.setProperty('--font-size-ui','20px');
   __update(names.map((name,i)=>({...__rows[0],name,id:String(i)})));
  }""",names)
  for name in names:
   row=page.get_by_role('article',name=name,exact=True)
   title=row.locator('.download-filename')
   expect(title).to_have_attribute('title',name)
   assert title.text_content()==name
   assert title.evaluate("""e=>{
    const [stem,ext]=e.children;
    return stem.scrollWidth>stem.clientWidth && ext.scrollWidth<=ext.clientWidth &&
      ext.getBoundingClientRect().right<=e.getBoundingClientRect().right+1;
   }""")
   expect(row.get_by_role('button',name='Открыть файл')).to_have_accessible_description(name,timeout=1500)
  listing=page.locator('.downloads-panel-list')
  assert listing.evaluate('e=>e.scrollWidth<=e.clientWidth')
  # A pending action keeps keyboard focus and only blocks that file.
  first=page.get_by_role('article',name=names[0]).get_by_role('button',name='Открыть файл')
  other=page.get_by_role('article',name=names[1]).get_by_role('button',name='Открыть файл')
  page.evaluate("window.__hold='0'")
  first.focus()
  page.keyboard.press('Enter')
  expect(first).to_be_disabled()
  expect(first).to_be_focused()
  page.keyboard.press('Enter')
  assert page.evaluate("__calls.filter(c=>c.cmd==='popup_download_action'&&c.args.id==='0').length")==1
  other.click()
  expect(first).to_be_disabled()
  page.evaluate("window.__failure='Нет доступа '.repeat(80);__release()")
  alert=page.get_by_role('alert')
  expect(alert).to_be_visible()
  assert listing.evaluate('e=>e.clientHeight>80')
  assert alert.evaluate('e=>e.scrollHeight>e.clientHeight')
  page.evaluate('__update([__rows[0]])')
  expect(page.get_by_role('article')).to_have_count(1)
  expect(alert).to_be_visible()
  page.evaluate('window.__hold=null;window.__failure=null')
  first.click()
  expect(alert).to_have_count(0)
  page.get_by_role('button',name='Все загрузки',exact=True).click()
  assert page.evaluate("__calls.some(c=>c.cmd==='popup_menu_choose'&&c.args.index===0)")
  assert not page.evaluate("__calls.some(c=>c.cmd==='pokazat_dvizhki')")
  assert not errors,errors
  shortcut=browser.new_page(viewport={'width':416,'height':252});shortcut.add_init_script(mock)
  shortcut.goto(f'http://127.0.0.1:{server.server_port}/?popup=menu')
  expect(shortcut.get_by_role('dialog',name='Загрузки')).to_be_visible()
  shortcut.get_by_role('button',name='Закрыть загрузки').focus()
  shortcut.keyboard.press('Control+j')
  shortcut.wait_for_function("__calls.some(c=>c.cmd==='popup_menu_choose'&&c.args.index===0)")
  shortcut.close()
  browser.close()
 print(json.dumps({'frontend_only':True,'known_advances':True,'unknown_indeterminate':True,'completed_actions':True,'long_names_keep_extensions':True,'keyboard_busy_per_file':True,'bounded_error_survives_refresh':True,'full_library_footer':True,'cef_hide_not_requested':True}))
finally:server.shutdown();server.server_close()
