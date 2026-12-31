# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Synthetic loopback-only model for local quickstart; no real model, external IO or prompt logging."""
import argparse,json
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

def compact(d):return json.dumps(d,separators=(",",":")).encode()
class DemoHandler(BaseHTTPRequestHandler):
    def log_message(self,*_):pass
    def setup(self):
        super().setup();self.connection.settimeout(4)
    def out(self,code,data,mime="application/json"):
        self.send_response(code);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
    def do_GET(self):
        if self.path=="/qwenpool/demo-idle":
            # This fixture has no inference engine, queue or accelerator.
            return self.out(200,compact({"fixture":"qwenpool-stateless-v1","nonce":self.headers.get("X-Demo-Nonce")}))
        if self.path!="/v1/models":return self.out(404,b"{}")
        self.out(200,compact({"data":[{"id":"synthetic-demo","object":"model"}],"object":"list"}))
    def do_POST(self):
        if self.path!="/v1/chat/completions":return self.out(404,b"{}")
        try:
            n=int(self.headers.get("Content-Length",0))
            if not 1<=n<=1024*1024:raise ValueError()
            req=json.loads(self.rfile.read(n))
            if req.get("model")!="synthetic-demo":raise ValueError()
        except Exception:return self.out(400,compact({"error":{"message":"Synthetic fixture request invalid"}}))
        text="Synthetic quickstart passed. No real model ran."
        if req.get("stream"):
            event={"id":"synthetic","object":"chat.completion.chunk","model":"synthetic-demo","choices":[{"index":0,"delta":{"role":"assistant","content":text},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":9,"total_tokens":12}}
            return self.out(200,b"data: "+compact(event)+b"\n\ndata: [DONE]\n\n","text/event-stream")
        return self.out(200,compact({"id":"synthetic","object":"chat.completion","model":"synthetic-demo","choices":[{"index":0,"message":{"role":"assistant","content":text},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":9,"total_tokens":12}}))
def main(argv=None):
    p=argparse.ArgumentParser(description="Local synthetic demo; not a real inference engine")
    p.add_argument("--port",type=int,default=8097);a=p.parse_args(argv)
    h=ThreadingHTTPServer(("127.0.0.1",a.port),DemoHandler)
    print("Synthetic demo only — http://127.0.0.1:"+str(h.server_port)+"/v1",flush=True)
    try:h.serve_forever()
    except KeyboardInterrupt:pass
    finally:h.server_close()
    return 0
if __name__=="__main__":raise SystemExit(main())
