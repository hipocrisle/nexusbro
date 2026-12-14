"""Read the actual owned downloads WebView; never inject download state."""
import sys
from security_native import require,wait_for

def connect_popup(device,timeout=10):
 def find():
  if sys.platform=='win32':
   from tab_routes import WindowsClient
   try:return WindowsClient(device.inspector,required_label_prefix='menu-')
   except (ConnectionError,OSError):return None
  from client import Client
  for index in range(2):
   candidate=None;keep=False
   try:
    candidate=Client(display=device.display,port=device.inspector,page_index=index,
                     exclude_path=getattr(getattr(device,'client',None),'inspector_path',None))
    label=candidate.js('window.__TAURI_INTERNALS__?.metadata.currentWindow.label')
    if isinstance(label,str) and label.startswith('menu-'):
     keep=True;return candidate
   except (ConnectionError,OSError):pass
   finally:
    if candidate is not None and not keep:candidate.close()
  return None
 return wait_for(find,'Automatic owned downloads panel did not open',timeout)

def progress(popup,name,known,timeout=8):
 import json
 selector='Array.from(document.querySelectorAll(".downloads-panel article")).find(e=>e.querySelector(".download-filename")?.textContent==='+json.dumps(name)+')'
 expression='(()=>{const row='+selector+';const p=row?.querySelector("progress");if(!p)return null;const r=p.getBoundingClientRect();return {value:p.hasAttribute("value")?Number(p.value):null,width:r.width,height:r.height,visible:r.width>250&&r.height>0,hidden:document.hidden}})()'
 fact=wait_for(lambda:popup.js(expression),'Real popup progressbar missing',timeout)
 require(fact['visible'] and not fact['hidden'],'Popup progressbar is not visible')
 require((fact['value'] is not None)==known,'Known/unknown real popup progress mismatch')
 return fact

def close_panel(popup,device):
 # Physical Escape; focus must belong to this actual popup document.
 require(popup.js('document.hasFocus()') is True,'Downloads popup does not own real focus')
 if sys.platform=='win32':
  import pyautogui
  pyautogui.press('esc')
 else:
  import os,subprocess
  subprocess.run(['xdotool','key','Escape'],env={**os.environ,'DISPLAY':device.display},check=True,timeout=5)
 popup.close()

def page_still_painted(client,device):
 from security_native import call
 from PIL import ImageGrab
 label=client.js('window.__TAURI_INTERNALS__.metadata.currentWindow.label')
 origin=call(client,'plugin:window|inner_position',label=label)
 point=client.js('(()=>{const r=document.querySelector(".pole").getBoundingClientRect();return {x:r.x+16,y:r.bottom-16,k:devicePixelRatio||1}})()')
 require(point['y']>500,'Owned page too short for unobscured bottom-edge pixel probe')
 x=round(origin['x']+point['x']*point['k']);y=round(origin['y']+point['y']*point['k'])
 image=ImageGrab.grab(bbox=(x,y,x+1,y+1),**({'xdisplay':device.display} if sys.platform!='win32' else {}))
 pixel=image.getpixel((0,0))[:3]
 require(max(abs(a-b) for a,b in zip(pixel,(18,52,86)))<=3,'CEF page went blank while downloads popup was open')
 return True
