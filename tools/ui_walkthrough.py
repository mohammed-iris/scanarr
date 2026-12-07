"""Browser walkthrough of the main screens with mocked API data.

Usage: python tools/ui_walkthrough.py [screenshot folder]   (needs playwright and Chrome; CHROME=path to override)
Fails with a non-zero exit if a check or a page error fails."""
import json, mimetypes
from playwright.sync_api import sync_playwright
import os, sys
S=os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','app','static')+'/'
OUT=sys.argv[1] if len(sys.argv)>1 else '/tmp'
CHROME=os.environ.get('CHROME','/usr/bin/google-chrome')
html=open(S+'index.html').read()
unsorted={"approve":True,"check":{"state":"idle"},"items":[
 {"id":1,"label":"Night.of.the.Living.Dead.1968.1080p.BluRay.x264","kind":"movies","reason":"","status":"pending","size":7.5e9,"nsfw":False,"hash":"a","ts":0,
  "info":{"title":"Night of the Living Dead","year":1968,"language":"English","tmdb_id":10331,"poster":None},
  "items":[{"src_name":"x.mkv","dst_rel":"Movies/English/Night of the Living Dead (1968)/Night of the Living Dead (1968).mkv","kind":"movies"}]},
 {"id":2,"label":"Kumbalangi.Nights.2019.720p.WEB-DL","kind":"movies","reason":"","status":"pending","size":1.1e9,"nsfw":False,"hash":"b","ts":0,
  "info":{"title":"Kumbalangi Nights","year":2019,"language":"Malayalam","tmdb_id":572334},
  "items":[{"src_name":"k.mkv","dst_rel":"Movies/Malayalam/Kumbalangi Nights (2019)/Kumbalangi Nights (2019).mkv","kind":"movies"}]},
 {"id":3,"label":"MylfLabs.24.11.30.Some.Name.XXX.1080p","kind":"xxx","reason":"","status":"pending","size":1.4e9,"nsfw":True,"hash":"c","ts":0,"info":{"title":"MylfLabs - Some Name"},
  "items":[{"src_name":"m.mp4","dst_rel":"Extras/MylfLabs/MylfLabs - Some Name (2024-11-30).mp4","kind":"xxx"}]},
 {"id":4,"label":"home_video_final_v2.mp4","kind":"movies","reason":"no TMDb match for 'home video final v2'","status":"pending","size":6.4e8,"nsfw":False,"hash":"","ts":0,"info":{"title":"home video final v2"},
  "items":[{"src_name":"h.mp4","dst_rel":"Movies/home video final v2/home video final v2.mp4","kind":"movies"}]},
 {"id":6,"label":"Untitled List Sandesham Full Movie","kind":"movies","reason":"no year for 'Sandesham'","status":"pending","size":1.5e9,"nsfw":False,"hash":"","ts":0,"info":{"title":"Sandesham","language":"Malayalam"},
  "items":[{"src_name":"s.mp4","dst_rel":"Movies/Malayalam/Sandesham/Sandesham.mp4","kind":"movies"}]},
 {"id":5,"label":"Severance S02E01.mkv","kind":"tv","reason":"","status":"returned","size":2e9,"nsfw":False,"hash":"","ts":0,"info":{"title":"Severance","year":2022,"language":"English","season":2},
  "items":[{"src_name":"s.mkv","dst_rel":"TV/English/Severance/Season 02/Severance S02E01 - Hello.mkv","kind":"tv"}]}],
 "fixes":[{"index":0,"from":"Movies/MylfLabs/MylfLabs.mp4","to":"Extras/MylfLabs/MylfLabs.mp4","why":"NSFW in Movies"}],
 "fetching":[{"label":"Nosferatu.1922.Restored.720p","size":1.2e9,"why":"getting details"}]}
folders={"ts":1764800000,"folders":[{"name":"Movies","kind":"movies","count":412,"path":"/data/completed/Movies"},{"name":"TV","kind":"tv","count":38,"path":"/x"},{"name":"Extras","kind":"xxx","count":39,"path":"/x"},{"name":"Unsorted","kind":"unsorted","count":7,"path":"/x"}]}
browse={"path":"TV/English","host":"/data/completed/TV/English","items":[{"name":n,"dir":True,"size":0,"mtime":1764000000} for n in ["Breaking Bad","Chernobyl","Cosmos A Spacetime Odyssey","Fargo","Severance"]]+[{"name":"notes.txt","dir":False,"size":1200,"mtime":1764000000}]}
matches=[{"title":"Kumbalangi Nights","year":2019,"id":572334,"poster":None},{"title":"Kumbalangi","year":2014,"id":1,"poster":None}]
health={"version":"1.9.2","torrent":{"ok":True,"label":"Torrent sites","count":3,"names":["Knaben","The Pirate Bay","YTS"],"failing":[]},"qbit":{"ok":True},"worker":{},"progress":{},"reviews":5,"subs_pending":0,"watch_hits":0,"folders":{}}
def h(r, req=None):
    u=r.request.url
    J=lambda o:r.fulfill(body=json.dumps(o),content_type='application/json')
    if u.endswith('/'): return r.fulfill(body=html,content_type='text/html')
    if '/static/' in u:
        f=S+u.split('/static/')[1]; return r.fulfill(body=open(f,'rb').read(),content_type=mimetypes.guess_type(f)[0] or 'application/octet-stream')
    if '/api/events' in u: return r.fulfill(status=404,body='')
    if '/api/library/unsorted' in u: return J(unsorted)
    if '/matches' in u: return J(matches)
    if '/api/folders' in u: return J(folders)
    if '/api/browse' in u: return J(browse)
    if '/api/health' in u: return J(health)
    if '/api/youtube/jobs' in u: return J({"jobs":[],"counts":{}})
    if '/api/downloads' in u: return J({"torrents":[],"dl_speed":0,"up_speed":0})
    if '/api/memory' in u: return J({"path":"/config/scanarr-memory.json","size":2048,"rules":3,"organized":41})
    if '/api/settings' in u: return J({"indexers":[],"subtitle_languages":["en","ml"],"qbit":{},"youtube":{},"categories":{},"subfolders":{},"torznab":[]})
    return J({})
FAILS=[]
def check(name, ok):
    print(('ok   ' if ok else 'FAIL ')+name)
    if not ok: FAILS.append(name)

with sync_playwright() as p:
    b=p.chromium.launch(executable_path=CHROME)
    pg=b.new_page(viewport={'width':1320,'height':760})
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)[:200]))
    pg.route('**/*',h); pg.goto('http://t/'); pg.wait_for_timeout(600)
    pg.screenshot(path=OUT+'/w1.png')
    pg.click('#actbar button[data-g="library"]'); pg.wait_for_timeout(400)
    check('Collection selection bar idle', pg.inner_text('#fselcount')=='None selected')
    pg.evaluate("openPath(['TV','English'])"); pg.wait_for_timeout(400)
    pg.click('#ftable tbody tr[data-i="1"] td:nth-child(3)'); pg.click('#ftable tbody tr[data-i="3"] td:nth-child(3)',modifiers=['Shift'])
    check('Shift-click selects a range in Collection', pg.inner_text('#fselcount')=='3 selected')
    pg.screenshot(path=OUT+'/w2.png')
    pg.click('.gtabs[data-g="library"] button:nth-child(2)'); pg.wait_for_timeout(600)
    pg.click('#side .li:has-text("TV")'); pg.wait_for_timeout(500)       # a Collection folder, clicked from the Unsorted tab
    check('Collection folder opens from the Unsorted tab', pg.is_visible('#fselbar') and 'TV' in pg.inner_text('#fcrumb'))
    pg.click('.gtabs[data-g="library"] button:nth-child(2)'); pg.wait_for_timeout(500)
    check('selection bar visible with nothing selected', pg.is_visible('#uselbar') and pg.inner_text('#uselcount')=='None selected')
    check('Organize disabled with nothing selected', pg.is_disabled('#ugo'))
    check('no Select all Pending button; Refresh is an icon like Collection', pg.query_selector('#uselp') is None and pg.inner_text('#uscan')=='⟳')
    pg.click('#ulist #uall'); pg.wait_for_timeout(200)
    check('Set language is in the selection bar with languages', len(pg.query_selector_all('#ulang option'))>5 and not pg.is_disabled('#ulang'))
    pg.click('#ulist .urow:has(.ust.fix) .two'); pg.wait_for_timeout(200)
    check('a Fix row can be edited (sent to Unsorted)', pg.query_selector('#fedit') is not None)
    pg.click('#ulist #uall'); pg.wait_for_timeout(100)
    check('header checkbox selects every row', pg.inner_text('#uselcount').endswith(' selected') and not pg.inner_text('#uselcount').startswith('None'))
    check('Organize counts only the ready ones (incl. no year, not blocked ones)', pg.inner_text('#ugo').startswith('Organize 6'))
    pg.click('#uselbar .tb.txt'); pg.wait_for_timeout(200)
    pg.click('#ulist [data-k="r6"] .two'); pg.wait_for_timeout(200)
    check('no-year item can be organized', not pg.is_disabled('#ugo') and not pg.is_disabled('#pgo'))
    check('Wrong match? greyed without TMDb key', pg.is_disabled('#pmatch'))
    pg.click('#ulist [data-k="r4"] .two'); pg.wait_for_timeout(200)
    check('item with a real problem blocks Organize this', pg.is_disabled('#pgo'))
    pg.click('#ulist [data-k="r2"] .two'); pg.wait_for_timeout(200)
    print('organize btn:', pg.inner_text('#ugo'))
    pg.screenshot(path=OUT+'/w3.png')
    pg.screenshot(path=OUT+'/w4.png',clip={'x':0,'y':0,'width':1320,'height':760})
    pg.click('#actbar button[data-g="downloads"]'); pg.wait_for_timeout(300)
    pg.click('.gtabs[data-g="downloads"] button:nth-child(2)'); pg.wait_for_timeout(300)
    pg.screenshot(path=OUT+'/w5.png',clip={'x':0,'y':0,'width':1320,'height':300})
    pg.evaluate("show('settings')"); pg.wait_for_timeout(500)
    pg.evaluate("setTab('System')"); pg.wait_for_timeout(300)
    pg.evaluate("document.getElementById('s-backup').scrollIntoView()"); pg.wait_for_timeout(300)
    pg.screenshot(path=OUT+'/w6.png')
    m=b.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
    m.on('pageerror',lambda e: errs.append('m:'+str(e)[:200]))
    m.route('**/*',h); m.goto('http://t/'); m.wait_for_timeout(600)
    m.evaluate("show('unsorted')"); m.wait_for_timeout(600)
    m.evaluate("U.sel=new Set(['r1','r2']);renderUnsorted()"); m.wait_for_timeout(200)
    m.screenshot(path=OUT+'/m1.png')
    m.evaluate("U.cur='r2';renderUnsorted()"); m.wait_for_timeout(300)
    m.screenshot(path=OUT+'/m2.png')
    check('no page errors', not errs)
    if errs: print(errs)
    b.close()
sys.exit(1 if FAILS else 0)
