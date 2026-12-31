# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Standalone, isolated mock caller UI browser fixture. No live pool, model, keys or external request."""
import base64,hashlib,json,os,re,shutil,threading,time,uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import unittest
TOKEN='synthetic-fixture-only'; JOB='11111111-1111-4111-8111-111111111111'
CAPS={'auto':{'efforts':['off','low','medium'],'auto_reasoning':True,'max_tokens':8192,'default_output':4096},'swift-iq3':{'efforts':['off','low'],'auto_reasoning':True,'max_tokens':8192,'default_output':4096}}
HTML=Path(__file__).with_name('caller.html').read_bytes()
SCRIPT_HASH=base64.b64encode(hashlib.sha256(re.search(rb'<script>(.*?)</script>',HTML,re.S).group(1)).digest()).decode()
class Mock(BaseHTTPRequestHandler):
 protocol_version='HTTP/1.0'
 def log_message(self,*_):pass
 def response(self,status,obj):
  data=json.dumps(obj).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
 def authorized(self):
  if self.headers.get('Authorization')!='Bearer '+TOKEN or self.server.revoke:
   self.response(401,{'error':{'message':'Authorization expired'}});return False
  return True
 def do_GET(self):
  if self.path=='/':
   self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Security-Policy',f"default-src 'none'; script-src 'sha256-{SCRIPT_HASH}'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'");self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(HTML);return
  if not self.authorized():return
  if self.path=='/api/caller-state':
   self.response(200,{'counts':{'total':3,'online':1,'busy':1,'offline':1,'paused':0},'lanes':['interactive'],'max_jobs':4,'models':CAPS,'jobs':[]});return
  if self.path=='/api/opencode-config':
   self.response(200,{'providers':{'qwenpool':{'settings':{'baseURL':'placeholder'}}}});return
  self.response(404,{'error':{'message':'Not found'}})
 def do_POST(self):
  if not self.authorized():return
  body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  if self.path=='/api/cancel':
   self.server.cancels.append(body);self.server.cancel_event.set();self.response(200,{'ok':True});return
  if self.path!='/v1/chat/completions':self.response(404,{});return
  self.server.payloads.append(body);request=body['messages'][-1]['content']
  self.send_response(200);self.send_header('Content-Type','text/event-stream; charset=utf-8');self.send_header('X-QwenPool-Job-ID',JOB);self.end_headers()
  def data(o):
   raw=b'data: '+json.dumps(o).encode()+b'\r\n\r\n'
   # Deliberate splits include CRLF boundaries.
   for piece in (raw[:17],raw[17:-1],raw[-1:]):self.wfile.write(piece);self.wfile.flush()
  try:
   if request=='fail':data({'choices':[{'delta':{'content':'partial failure'}}]});data({'error':{'message':'fixture failure'}});return
   if request=='cancel':
    data({'choices':[{'delta':{'content':'partial cancel'}}]});self.server.cancel_event.wait(8);return
   data({'choices':[{'delta':{'reasoning_content':'reason literal <script>window.bad=4</script>'}}]})
   data({'choices':[{'delta':{'content':'Literal <img src=x onerror="window.bad=2">\n```html\n<script>window.bad=3</script>\n```\nDone'}}]})
   data({'usage':{'prompt_tokens':13,'completion_tokens':8,'total_tokens':21},'choices':[]})
   self.wfile.write(b'data: [DONE]');self.wfile.flush()
  except (BrokenPipeError,ConnectionResetError):pass

class UiPilotTests(unittest.TestCase):
 def test_transient_credentials(self):
  for name in ('worker','admin','caller'):
   script=Path(__file__).with_name(name+'.html').read_text(encoding='utf8').split('<script>')[1]
   self.assertIn("window.addEventListener('pagehide'",script)
   for api in ('localStorage','sessionStorage','indexedDB','document.cookie'):
    self.assertNotIn(api,script)
   self.assertIn("redirect:'error'",script)
   self.assertIn("credentials:'omit'",script)
   self.assertIn("cache:'no-store'",script)

 def test_release_indicator(self):
  page=Path(__file__).with_name('worker.html').read_text(encoding='utf8')
  self.assertIn('showRelease(d);',page)
  self.assertIn('d.execution_quarantined',page)
  self.assertIn("$('resume').disabled=held",page)
  self.assertIn("$('session').disabled=held",page)
  self.assertIn("$('allow').disabled=!d.pending||!!d.execution_quarantined",page)
  self.assertIn("$('remembercaller').checked=false",page)

 @unittest.skipUnless(os.environ.get('QWENPOOL_TEST_CHROMIUM'),'Optional headless browser fixture. Set QWENPOOL_TEST_CHROMIUM to run.')
 def test_responsive_browser(self):
  main()

def main():
 from playwright.sync_api import sync_playwright,expect
 srv=ThreadingHTTPServer(('127.0.0.1',0),Mock);srv.daemon_threads=True;srv.payloads=[];srv.cancels=[];srv.cancel_event=threading.Event();srv.revoke=False
 thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start();url=f'http://127.0.0.1:{srv.server_port}'
 try:
  with sync_playwright() as p:
   executable=os.environ.get('QWENPOOL_TEST_CHROMIUM') or shutil.which('chromium') or shutil.which('google-chrome')
   browser=p.chromium.launch(executable_path=executable,headless=True,chromium_sandbox=True)
   page=browser.new_page(viewport={'width':1280,'height':900});errors=[];foreign=[];page.on('pageerror',lambda e:errors.append(str(e)))
   def route(r):
    if r.request.url.startswith(url+'/'):r.continue_()
    else:foreign.append(r.request.url);r.abort()
   page.route('**/*',route)
   page.goto(url+'/');page.locator('#token').fill(TOKEN);page.locator('#token').press('Enter');page.wait_for_selector('#panel',state='visible');expect(page.locator("#counts")).to_contain_text("PCs 3")
   assert page.locator('#sidebar').is_visible();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
   page.locator('#model').select_option('qwenpool/swift-iq3');page.locator('#reason').select_option('low');page.locator('#purpose').select_option('code');page.locator('#send').fill('successful');page.locator('#send').press('Control+Enter')
   page.wait_for_selector('.code-block');expect(page.locator("#submit")).to_be_enabled()
   assert page.locator('.code-block').text_content()=='<script>window.bad=3</script>';assert page.locator('.message-content img').count()==0;assert page.evaluate('window.bad === undefined');assert 'Input 13 tokens' in page.locator('.metrics').text_content();assert srv.payloads[-1]['model']=='qwenpool/swift-iq3' and srv.payloads[-1]['reasoning_effort']=='low' and srv.payloads[-1]['pool_purpose']=='code';assert 'tools' not in srv.payloads[-1]
   # Textarea line break does not submit, keyboard Ctrl+Enter submits.
   page.locator('#send').fill('fail');page.locator('#send').press('Shift+Enter');assert len(srv.payloads)==1;page.locator('#send').press('Control+Enter');expect(page.locator("#error")).to_contain_text("fixture failure")
   expect(page.locator("#submit")).to_be_enabled();assert 'Incomplete response' in page.locator('#messages').text_content()
   page.locator('#send').fill('cancel');page.locator('#submit').click();expect(page.locator("#messages")).to_contain_text("partial cancel");page.locator('#stop').click();expect(page.locator("#submit")).to_be_enabled();assert srv.cancels==[{'id':JOB}]
   # New successful request cannot include failed/canceled text or user turns.
   page.locator('#send').fill('again');page.locator('#submit').click();expect(page.locator("#submit")).to_be_enabled();assert [m['content']for m in srv.payloads[-1]['messages']if m['role']=='user']==['successful','again']
   # A disappearing effort/model must block sending, never implicitly downgrade.
   swift=CAPS['swift-iq3']
   try:
    CAPS['swift-iq3']=dict(swift,efforts=['off'])
    expect(page.locator('#submit')).to_be_disabled(timeout=5000)
    expect(page.locator('#reason')).to_have_value('low')
    del CAPS['swift-iq3']
    expect(page.locator('#availability')).to_contain_text('Selected model unavailable',timeout=5000)
    expect(page.locator('#model')).to_have_value('qwenpool/swift-iq3')
    expect(page.locator('#submit')).to_be_disabled()
   finally:
    CAPS['swift-iq3']=swift
   expect(page.locator('#submit')).to_be_enabled(timeout=5000)
   expect(page.locator('#reason')).to_have_value('low')
   # Narrow mobile viewport, controls/timeline/no horizontal overflow, drawer and Escape.
   page.set_viewport_size({'width':390,'height':844});assert not page.locator('#sidebar').is_visible();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('#status-toggle').click();assert page.locator('#sidebar').is_visible();assert page.locator('#status-toggle').get_attribute('aria-expanded')=='true';page.keyboard.press('Escape');assert not page.locator('#sidebar').is_visible();assert page.locator('#send').is_visible()
   assert page.evaluate('localStorage.length===0 && sessionStorage.length===0');assert not foreign,foreign;assert not errors,errors
   srv.revoke=True;page.wait_for_selector('#login',state='visible',timeout=5000);assert 'Authorization expired' in page.locator('#loginerror').text_content();assert page.locator('#messages .bubble').count()==0;assert page.evaluate('localStorage.length===0 && sessionStorage.length===0')
   browser.close();print('PASS: responsive desktop+390px mobile, keyboard, model/purpose/effort, literal XSS code, usage, split CRLF and EOF SSE, failed context exclusion, exact cancellation, session expiry, no browser storage/external requests')
 finally:srv.shutdown();srv.server_close();thread.join(2)
if __name__=='__main__':main()
