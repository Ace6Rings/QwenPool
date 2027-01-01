# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Loopback-only OpenAI-compatible adapter forwarding coordinator bearer keys.

The coordinator, not this client, owns key creation, revocation and usage.
There is no direct routing fallback, no public listener and no stored bearer.
"""
import http.server,json,re,secrets,threading,time
import coordinator_gateway as cg
import device_wire as wire

class ForwardServer(cg.Gateway):
    request_queue_size=64
    def __init__(self,rpc,*,port=0):
        self.rpc=rpc
        self.slots=threading.BoundedSemaphore(32)
        http.server.ThreadingHTTPServer.__init__(self,('127.0.0.1',port),ForwardHandler)
        self.expected_host=f'127.0.0.1:{self.server_port}'

class ForwardHandler(cg.Handler):
    def _bearer(self):
        if (self.headers.get_all('Host') != [self.server.expected_host]
                or any(k in self.headers for k in ('Origin','Transfer-Encoding','Expect','X-Forwarded-For','Forwarded','Tailscale-User-Login','Tailscale-App-Capabilities'))
                or len(self.headers.get_all('Authorization',[]))!=1):
            raise ValueError()
        value=self.headers.get('Authorization','')
        if not re.fullmatch(r'Bearer qp2-[a-f0-9]{24}-[A-Za-z0-9_-]{43}',value):
            raise ValueError()
        return value[7:]
    def _forward(self,key,payload=None):
        try:status,body=self.server.rpc(key,payload)
        except Exception:
            return self._fail(503,'Coordinator unavailable or execution uncertain. Do not blindly retry.')
        if status!=200:
            return self._send(status,body)
        if payload is None or payload.get('stream') is not True:
            return self._send(200,body)
        try:
            meta={k:body[k] for k in ('id','created','model')}
            message=body['choices'][0]['message']
            if not isinstance(message.get('content'),str):raise ValueError()
            def chunk(choices,extra=None):
                return 'data: '+json.dumps(dict(meta,object='chat.completion.chunk',choices=choices,**(extra or {})),ensure_ascii=True)+'\n\n'
            out=chunk([{'index':0,'delta':message,'finish_reason':None}])+chunk([{'index':0,'delta':{},'finish_reason':body['choices'][0]['finish_reason']}])
            if payload.get('stream_options',{}).get('include_usage') is True:
                out+=chunk([],{'usage':body['usage']})
            return self._send(200,out+'data: [DONE]\n\n',True)
        except (KeyError,TypeError,ValueError):
            return self._fail(502,'Invalid coordinator completion.')
    def do_GET(self):
        try:key=self._bearer()
        except ValueError:return self._fail(401,'Coordinator bearer key required.')
        self._input_timer.cancel()
        if self.path!='/v1/models':return self._fail(404,'Not found.')
        return self._forward(key)
    def do_POST(self):
        try:key=self._bearer()
        except ValueError:return self._fail(401,'Coordinator bearer key required.')
        if self.path!='/v1/chat/completions':return self._fail(404,'Not found.')
        try:
            lengths=self.headers.get_all('Content-Length',[])
            types=self.headers.get_all('Content-Type',[])
            if len(lengths)!=1 or not re.fullmatch(r'[0-9]{1,7}',lengths[0]) or not 0<int(lengths[0])<=cg.MAX_BODY:
                raise ValueError()
            if len(types)!=1 or not re.fullmatch(r'application/json(?:;\s*charset=utf-8)?',types[0],re.I):
                raise ValueError()
            raw=self.rfile.read(int(lengths[0]))
            if len(raw)!=int(lengths[0]):raise ValueError()
            cg._validate(raw)
            if time.monotonic()>=self._input_deadline:raise ValueError()
            payload=json.loads(raw)
        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,OSError):
            return self._fail(400,'Unsupported or invalid bounded request.')
        self._input_timer.cancel()
        return self._forward(key,payload)

class Session:
    """One approved coordinator, one local proxy; no persistent credential."""
    def __init__(self,own,peer,valid,stop,*,port=0):
        self.own,self.peer=dict(own),dict(peer)
        self.valid,self.stop=valid,stop
        self.lock=threading.Lock();self.closed=False;self._entries={}
        self._requests=0;self._active=0;self._errors=0;self._latency=0;self._tokens=0
        if not valid() or stop.is_set():raise RuntimeError('Coordinator not approved.')
        self.server=ForwardServer(self.rpc,port=port)
        self.url=f'http://127.0.0.1:{self.server.server_port}/v1'
        self.thread=threading.Thread(target=self.server.serve_forever,args=(.1,),daemon=True)
        self.thread.start()
    def rpc(self,bearer,payload=None):
        if self.closed or self.stop.is_set() or not self.valid():
            raise RuntimeError('Coordinator connection no longer authorized.')
        started=time.monotonic()
        with self.lock:
            if payload is not None:self._requests+=1;self._active+=1
        code=None;data=None
        try:
            code,data=wire.key_rpc(self.own,self.peer,self.valid,bearer,payload,self.stop)
            return code,data
        finally:
            with self.lock:
                if payload is not None:
                    self._active-=1;self._latency+=time.monotonic()-started
                    if code!=200:self._errors+=1
                    elif isinstance(data,dict):
                        usage=data.get('usage')
                        n=usage.get('total_tokens') if isinstance(usage,dict) else None
                        if type(n)is int and n>=0:self._tokens+=n
    def issue(self,name='session',*,ttl_seconds=3600,max_active=4,max_output=512,models=None):
        if self.closed or self.stop.is_set():raise RuntimeError('Client stopped.')
        ident,bearer,ttl=wire.issue_key(self.own,self.peer,self.valid,name or 'session',ttl_seconds=ttl_seconds,max_active=max_active,max_output=max_output,models=models,cancelled=self.stop)
        with self.lock:self._entries[ident]={'id':ident,'name':name or 'session','created':time.strftime('%Y-%m-%d %H:%M'),'expires':time.monotonic()+ttl}
        return ident,bearer
    def revoke(self,ident):
        if not wire.revoke_key(self.own,self.peer,self.valid,ident,self.stop):
            raise RuntimeError('Revocation not confirmed.')
        with self.lock:self._entries.pop(ident,None)
    def list_keys(self):
        if self.closed or self.stop.is_set():raise RuntimeError('Client stopped.')
        return wire.list_issued_keys(self.own,self.peer,self.valid,self.stop)
    def key_count(self):
        with self.lock:return len(self._entries)
    def revoke_all(self):
        for item in self.list_keys():self.revoke(item['id'])
    def is_running(self):return not self.closed
    def metrics_snapshot(self):
        with self.lock:
            return dict(requests=self._requests,active=self._active,errors=self._errors,avg_latency=self._latency/max(1,self._requests-self._active),tokens=self._tokens,calling_hosts=0)
    def close(self):
        if self.closed:return
        self.closed=True
        self.stop.set()
        self.server.shutdown();self.server.server_close();self.thread.join(2)
        # Keys are coordinator-owned; closing a local adapter intentionally does
        # not revoke them, and never leaves their bearer in this process's table.
        with self.lock:self._entries.clear()
