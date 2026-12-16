"""Render the production format! template with synthetic data, without loading a profile."""
import json
import os
from pathlib import Path
import re
from playwright.sync_api import sync_playwright

source = (Path(__file__).resolve().parents[1] / "desktop/src-tauri/src/cef_start_page.rs").read_text()
template = source.split('r#"<!doctype html>', 1)[1].split('</html>"#', 1)[0]
palettes = {key: values for names, values in re.findall(r'^        (.+?) => \(([^)]+)\)', source.split('fn palette(')[1].split('fn render_html')[0], re.M) for key in names.split(" | ")}


def render(theme, private=False):
    colors = json.loads('[' + palettes.get(json.dumps(theme), palettes['_']) + ']')
    data = dict(theme=theme, search='google', private_mode=private, super_name='Длинный профиль '*16,
                super_route='Выход '*40, tiles=[dict(url='https://example.test/', host='example.test', title='Название '*15)])
    return '<!doctype html>' + template.format(**dict(zip(('bg','card','border','text','muted','accent'),colors)),
                                               json=json.dumps(data)) + '</html>'


with sync_playwright() as pw:
    browser = pw.chromium.launch(channel=os.getenv('NEXUSBRO_PLAYWRIGHT_CHANNEL','chrome') or None)
    for theme in ('temnaya','grafit','okean','sliva','svetlaya','pesok','nexus','sistemnaya'):
        page = browser.new_page(viewport=dict(width=460,height=560), color_scheme='light')
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.evaluate("""() => {
          window.active = new Map();
          const start = window.setInterval, stop = window.clearInterval;
          window.setInterval = (f,t) => {const id=start(f,t);active.set(id,t);return id};
          window.clearInterval = id => {active.delete(id);stop(id)};
          window.hidePage = hidden => {
            Object.defineProperty(document,'hidden',{value:hidden,configurable:true});
            document.dispatchEvent(new Event('visibilitychange'));
            return [...active.values()];
          };
        }""")
        page.set_content(render(theme))
        assert not errors, errors
        assert page.locator('#badge').evaluate('e=>e.scrollWidth<=e.clientWidth+1'), theme
        assert page.locator('.tile').count()==1
        assert page.evaluate(r"""() => {
          const lum = c => {
            const v=c.match(/\d+/g).slice(0,3).map(n=>n/255).map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4);
            return .2126*v[0]+.7152*v[1]+.0722*v[2]+.05;
          };
          const s=getComputedStyle(document.querySelector('form button'));
          const ratio=lum(s.color)/lum(s.backgroundColor);
          return Math.max(ratio,1/ratio)>=4.5;
        }"""), theme
        if theme=='sistemnaya':
            assert page.evaluate("getComputedStyle(document.body).backgroundColor")=='rgb(248, 249, 251)'
            page.emulate_media(color_scheme='dark')
            page.wait_for_function("getComputedStyle(document.body).backgroundColor==='rgb(12, 17, 22)'", timeout=2500)
        if theme=='nexus':
            for _ in range(3):
                assert page.evaluate("hidePage(true)")==[]
                assert sorted(page.evaluate("hidePage(false)"))==[75,15000]
            page.locator('#rainToggle').click()
            assert page.evaluate('hidePage(false)')==[15000]
        page.close()
    page = browser.new_page()
    page.set_content(render('nexus',private=True))
    assert page.locator('.tile').count()==0
    assert page.locator('#secTitle').inner_text().lower()=='приватный режим'
    browser.close()
print('Start page: 8 themes, contrast, long labels, visibility timers and private view passed')
