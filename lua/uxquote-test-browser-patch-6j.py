from pathlib import Path
from playwright.sync_api import sync_playwright
P=Path(__file__).parent
base=P.parent
with sync_playwright() as p:
 b=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
 page=b.new_page(viewport={'width':1200,'height':900})
 page.set_content('<html><head></head><body><div id="mw-panel"></div><ol id="content">'+(P/'fixtures.html').read_text()+'''<li id="legacy"><div class="vsSwitcher" data-toggle-category="legacy"><span class="vsToggleElement"></span><span class="vsHide">hidden</span><span class="vsShow">visible</span></div></li><li id="nested"><div class="vsSwitcher" data-toggle-category="outer"><span class="vsToggleElement"></span><div class="vsSwitcher" data-toggle-category="inner"><span class="vsToggleElement"></span><span class="vsHide vsReserveSpace">nested</span></div></div></li></ol></body></html>''')
 page.add_style_tag(path=str(P/'Gadget-Site.css'))
 page.add_style_tag(content='body{font:16px Arial,sans-serif} #content{width:900px} .usex-lines{margin-block:0} .usex-line{margin-inline-start:1.6em}')
 page.add_script_tag(path='/usr/share/javascript/jquery/jquery.min.js')
 page.evaluate('''() => { const storage={}; window.mw={cookie:{get:()=>null,set:()=>{}},storage:{get:k=>storage[k],set:(k,v)=>storage[k]=v},config:{get:()=>0},hook:()=>({add:()=>{}})}; }''')
 page.add_script_tag(path=str(base/'Gadget-VisibilityToggles.js'))
 page.add_script_tag(path=str(P/'Gadget-defaultVisibilityToggles.js'))
 page.evaluate('''() => document.querySelectorAll('.vsSwitcher').forEach(x=>viewSwitching(x))''')
 for width in [900,360,240]:
  page.locator('#content').evaluate('(e,w)=>e.style.width=w+"px"',width)
  for case in ['false','true','auto']:
   root=page.locator('#case-'+case)
   toggle=root.locator('.NavToggle')
   button=toggle.locator('a')
   annotation=root.locator('.vsReserveSpace')
   link=annotation.locator('a')
   assert button.get_attribute('aria-expanded')=='false'
   assert annotation.evaluate('e=>getComputedStyle(e).visibility')=='hidden'
   assert annotation.evaluate('e=>getComputedStyle(e).display')!='none'
   assert not link.is_visible()
   start=toggle.bounding_box()
   button.click()
   assert button.get_attribute('aria-expanded')=='true'
   assert link.is_visible()
   end=toggle.bounding_box()
   assert abs(start['x']-end['x'])<0.1 and abs(start['y']-end['y'])<0.1 and abs(start['width']-end['width'])<0.1,(width,case,start,end)
   button.click()
   assert button.get_attribute('aria-expanded')=='false'
   print('PASS',width,case,'stable position and width, hidden link, two clicks')
 legacy=page.locator('#legacy'); assert not legacy.locator('.vsHide').is_visible(); legacy.locator('a').click(); assert legacy.locator('.vsHide').is_visible() and not legacy.locator('.vsShow').is_visible()
 assert legacy.locator('.vsStableLabel').count()==0
 print('PASS legacy switch unchanged')
 nested=page.locator('#nested'); nested.locator('.NavToggle a').first.click(); assert nested.locator('.vsReserveSpace').evaluate('e=>getComputedStyle(e).visibility')=='hidden'
 print('PASS nested switch not affected by outer switch')
 page.locator('#p-visibility-example-details').click()
 assert all(page.locator('#case-'+c+' .NavToggle a').get_attribute('aria-expanded')=='true' for c in ['false','true','auto'])
 page.locator('#p-visibility-example-details').click()
 assert all(page.locator('#case-'+c+' .NavToggle a').get_attribute('aria-expanded')=='false' for c in ['false','true','auto'])
 print('PASS actual sidebar category toggle')
 b.close()
