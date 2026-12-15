"""Measure physical mouse dispatch to a distinct OS pixel on owned CI fixtures."""
import json
import math
import os
import statistics
import subprocess
import sys
import time

from security_native import js_wait, require, call
from tab_routes import switch_super


def color(owner, tab):
    return (35 + owner * 22, 75 + tab * 43, 170)


def summary(values):
    ordered = sorted(values)
    return dict(n=len(values), median_ms=round(statistics.median(values), 2),
                p95_ms=ordered[math.ceil(.95 * len(values))-1], samples_ms=values)


def click(point, client):
    if sys.platform == 'win32':
        import pyautogui
        pyautogui.click(*point, _pause=False)
    else:
        subprocess.run(['xdotool', 'mousemove', *map(str, point), 'click', '--delay', '0', '1'],
                       env={**os.environ, 'DISPLAY': client.display}, check=True, timeout=3)


def measure(client, report, stage, guard):
    import mss
    timings = report['latency'] = {}
    timings['launch_to_controls_ms'] = round((time.time()-stage)*1000, 2)
    if sys.platform == 'win32':
        import pyautogui
    capture = {} if sys.platform == 'win32' else {'display':client.display}
    cold, first, ordinary, supers = [], [], [], []
    with mss.mss(**capture) as screen:
        def select(owner, tab, is_super, samples):
            label = 'soak-' + str(owner)
            selector = f'.vkladka[data-super-id="{label}"]' if is_super else f'.obychnaya[data-id="{tab+1}"]'
            timings['phase'] = ['super' if is_super else 'ordinary', owner, tab, len(samples)]
            query = '''(()=>{const e=document.querySelector(SELECTOR),p=document.querySelector('.pole');
              if(!e||!p)return null;
              e.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
              const r=e.getBoundingClientRect(),b=p.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
              if(!e.contains(document.elementFromPoint(x,y)))return null;
              return [x,y,b.x+90,b.y+130,devicePixelRatio]})()'''.replace('SELECTOR', json.dumps(selector))
            x,y,px,py,scale = js_wait(client,query,'Latency control unavailable',12)
            origin = client.command('plugin:window|inner_position',label='main')
            def absolute(x,y):
                return round(origin['x']+scale*x),round(origin['y']+scale*y)
            target = absolute(x,y)
            left,top = absolute(px,py)
            area = dict(left=left,top=top,width=1,height=1)
            expected = color(owner,tab)
            def painted():
                rgb = screen.grab(area).pixel(0,0)
                return all(abs(a-b)<=3 for a,b in zip(rgb,expected))
            require(not painted(), 'Expected page already visible before dispatch')
            start = time.perf_counter()
            click(target,client)
            while not painted():
                require(time.perf_counter()-start < 12, 'Target paint timed out')
                time.sleep(.003)
            samples.append(round((time.perf_counter()-start)*1000,2))
            js_wait(client, f'''document.querySelector('.vkladka.aktivna')?.dataset.superId==='{label}' &&
                document.querySelector('.obychnaya[aria-selected=true]')?.dataset.id==='{tab+1}' ''',
                'Displayed page differs from selected tab', 10)
            require(call(client,'aktivnaya') == label, 'Incorrect native owner')
            time.sleep(.15)

        for index in (1,2,3):
            guard()
            timings['phase'] = ['cold',index]
            start = time.perf_counter()
            switch_super(client,'soak-'+str(index))
            cold.append(round((time.perf_counter()-start)*1000,2))
            for tab in (1,2):
                select(index,tab,False,first)
        for i in range(24):
            if i%6==0:
                guard()
            select(3,1+i%2,False,ordinary)
        for i in range(24):
            if i%6==0:
                guard()
            select(1+i%3,2,True,supers)
    for name,values in [('cold_super_including_driver',cold),('first_page',first),
                        ('warm_tab',ordinary),('warm_super',supers)]:
        timings[name] = summary(values)
    timings['phase']='finished'
