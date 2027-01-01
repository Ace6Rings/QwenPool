# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Source-only private browser preview. Not connected to the live owner GUI.

Bind only the verified coordinator's exact private Tailscale IPv4 address.
Actual socket WHOIS plus explicit application role are mandatory for every
request. No forwarded identity, cookies, external resources, or public bind.
HTTP is a preview over the encrypted overlay; production TLS/network policy
qualification is separate. Never configure Serve, Funnel, or a firewall here.
"""
import http.server,ipaddress,json,re,secrets,socket,threading,time
from pathlib import Path
import coordinator_gateway as cg
import coordinator_issuer as issuer
from coordinator_keys import KeyDenied
import quicknet
import device_wire as wire

ASSETS={'/':('mobile_caller.html','text/html; charset=utf-8'),
        '/app.js':('mobile_caller.js','text/javascript; charset=utf-8'),
        '/app.css':('mobile_caller.css','text/css; charset=utf-8')}

class PrivateBrowser(cg.Gateway):
    def __init__(self,service,broker,*,port=18768,explicit_preview=False):
        if explicit_preview is not True:raise ValueError('Explicit private preview required.')
        if type(service) is not issuer.Service:raise ValueError('Verified coordinator service required.')
        address=service.authority.own['ip']
        if ipaddress.IPv4Address(address) not in quicknet.TAIL:
            raise ValueError('Only the exact private coordinator address is supported.')
        if type(port)is not int or not 0<=port<=65535:raise ValueError('Invalid private port.')
        if service.authority._local_grant() is None:raise ValueError('Coordinator identity not verified.')
        self.service,self.broker=service,broker
        self.ledger=service.ledger
        self.slots=threading.BoundedSemaphore(16)
        self.running=True
        http.server.ThreadingHTTPServer.__init__(self,(address,port),BrowserHandler)
        self.expected_host=f'{address}:{self.server_port}'
        self.origin='http://'+self.expected_host
    def catalog(self):
        return self.broker.receipt_catalog()
    def server_close(self):
        self.running=False
        super().server_close()

class BrowserHandler(cg.Handler):
    def _guard(self,post=False):
        h=self.headers
        if h.get_all('Host')!=[self.server.expected_host] or any(h.get_all(x) for x in (
            'Transfer-Encoding','Expect','Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto',
            'Tailscale-User-Login','Tailscale-App-Capabilities','Cookie')):
            raise KeyDenied('Invalid private browser request.')
        origin=h.get_all('Origin',[])
        if (post and origin!=[self.server.origin]) or (not post and origin not in ([],[self.server.origin])):
            raise KeyDenied('Invalid origin.')
        if h.get_all('Sec-Fetch-Site',[]) not in ([],['same-origin'],['none']):
            raise KeyDenied('Cross-site request refused.')
        grant=self.server.service.authority.issue_grant(self.connection)
        if grant is None or not self.server.running:raise KeyDenied('Device not authorized.')
        self._grant=grant
    def transport_authorized(self):
        try:return self.server.running and self.server.service.authority.issue_grant(self.connection)==self._grant
        except Exception:return False
    def _auth(self):
        self._guard(self.command=='POST')
        headers=self.headers.get_all('Authorization',[])
        if len(headers)!=1 or not re.fullmatch(r'Bearer qp2-[a-f0-9]{24}-[A-Za-z0-9_-]{43}',headers[0]):
            raise KeyDenied('Invalid key.')
        key=headers[0][7:]
        models=self.server.ledger.visible_models(key)
        return key,sorted(set(models).intersection(self.server.catalog()))
    def dispatch_completion(self,hold,messages):
        return self.server.broker.dispatch_receipt(hold,messages,
            lambda:self.transport_authorized() and self.server.ledger.reservation_authorized(hold),caller_alias=self._grant.alias)
    def end_headers(self):
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        super().end_headers()
    def _asset(self):
        try:self._guard()
        except Exception:return self._fail(401,'Approved device required.')
        if self.headers.get_all('Authorization',[]):return self._fail(400,'Unexpected authorization.')
        file,kind=ASSETS[self.path]
        try:
            data=(Path(__file__).resolve().parent/file).read_bytes()
            if len(data)>128*1024:raise ValueError()
            if not self.transport_authorized():return self._fail(401,'Access changed.')
        except (OSError,ValueError):return self._fail(503,'Browser preview unavailable.')
        self._input_timer.cancel()
        timer=cg._bounded_shutdown(self.connection,3)
        try:
            self.send_response(200);self.send_header('Content-Type',kind)
            self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff');self.send_header('Connection','close')
            self.end_headers();self.wfile.write(data);self.wfile.flush()
        finally:timer.cancel();self.close_connection=True
    def do_GET(self):
        if self.path in ASSETS:return self._asset()
        if self.path=='/api/issued-keys':
            try:
                self._guard()
                if self.headers.get_all('Authorization',[]):raise KeyDenied('Unexpected authorization.')
                data=self.server.ledger.issuer_snapshot(self.connection)
                if not self.transport_authorized():raise KeyDenied('Access changed.')
            except Exception:return self._fail(401,'Approved issuer required.')
            self._input_timer.cancel();return self._send(200,{'keys':data})
        return super().do_GET()
    def _key_action(self):
        try:self._guard(post=True)
        except Exception:return self._fail(401,'Approved issuer required.')
        try:
            if self.headers.get_all('Authorization',[]):raise ValueError()
            lengths=self.headers.get_all('Content-Length',[]);types=self.headers.get_all('Content-Type',[])
            if len(lengths)!=1 or not re.fullmatch(r'[0-9]{1,4}',lengths[0]) or not 1<=int(lengths[0])<=4096:raise ValueError()
            if types!=['application/json']:raise ValueError()
            body=self.rfile.read(int(lengths[0]))
            if len(body)!=int(lengths[0]) or time.monotonic()>=self._input_deadline:raise ValueError()
            obj=json.loads(body.decode('utf-8'),object_pairs_hook=cg._pairs,parse_constant=cg._nonfinite)
            if not isinstance(obj,dict):raise ValueError()
            if self.path=='/api/issue-key':
                if set(obj)!={'name','models'} and set(obj)!={'name'}:raise ValueError()
                if not isinstance(obj['name'],str) or not 1<=len(obj['name'])<=64 or not all(c.isprintable() for c in obj['name']):raise ValueError()
                payload=dict(action='issue_key',name=obj['name'],ttl_seconds=3600,max_active=2,max_input=4096,max_output=512,models=obj.get('models',['qwenpool/auto']))
                if not wire._key_request(payload):raise ValueError()
            else:
                if set(obj)!={'id'} or not isinstance(obj['id'],str) or not re.fullmatch('[a-f0-9]{24}',obj['id']):raise ValueError()
                payload=dict(action='revoke_key',key_id=obj['id'])
        except (ValueError,KeyError,TypeError,UnicodeError,OSError,RecursionError):return self._fail(400,'Invalid bounded request.')
        self._input_timer.cancel()
        if not self.transport_authorized():return self._fail(401,'Access changed.')
        result=self.server.service.handle(self.connection,payload)
        if not self.transport_authorized():return self._fail(401,'Access changed.')
        if 'error' in result:return self._fail(403,'Key request denied or unavailable.')
        return self._send(200,result)
    def do_POST(self):
        if self.path in ('/api/issue-key','/api/revoke-key'):return self._key_action()
        return super().do_POST()
