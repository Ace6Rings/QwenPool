# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import concurrent.futures,threading,unittest
from unittest.mock import patch,Mock
import hub
import device_wire as wire

class Routing(unittest.TestCase):
    def test_two_callers_share_global_host_reservation(self):
        h=hub._Coordinator(lambda ip,role:'caller' if role=='user' else ip,lambda *_:None)
        for i in range(8):
            node=f'host-{i}';host=hub._Host(Mock(),node,node,'qwenpool/demo');h.hosts[node]=host
        active=set();lock=threading.Lock();barrier=threading.Barrier(8)
        def exchange(host,request,valid,*,reserved=False):
            self.assertTrue(reserved);self.assertTrue(host.io.locked())
            with lock:
                self.assertNotIn(host.node,active);active.add(host.node)
            try:
                barrier.wait(2)
                return {'reply':'ok'}
            finally:
                with lock:active.remove(host.node)
                host.io.release()
        req={'action':'chat_auto','model':'qwenpool/auto','messages':[{'role':'user','content':'test'}],'max_tokens':32}
        with patch.object(h,'exchange',side_effect=exchange):
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                futures=[ex.submit(h.route_auto,req,'caller-ip-'+str(i%2),'caller-'+str(i%2),lambda:True) for i in range(8)]
                out=[f.result() for f in futures]
        self.assertEqual(len({r['host'] for r in out}),8)
        self.assertTrue(all(r['reply']=='ok' for r in out))
        self.assertTrue(all(not x.io.locked() for x in h.hosts.values()))

    def test_no_retry_after_ambiguous_dispatch(self):
        h=hub._Coordinator(lambda ip,role:ip,lambda *_:None)
        for i in range(2):
            node=f'host-{i}';h.hosts[node]=hub._Host(Mock(),node,node,'qwenpool/demo')
        req={'action':'chat_auto','model':'qwenpool/auto','messages':[{'role':'user','content':'test'}]}
        def uncertain(host,request,valid,*,reserved=False):
            host.io.release();return {'error':'uncertain'}
        with patch.object(h,'exchange',side_effect=uncertain) as exchange:
            self.assertEqual(h.route_auto(req,'caller','caller',lambda:True),{'error':'uncertain'})
            self.assertEqual(exchange.call_count,1)
            self.assertIn('error',h.route_auto(req,'caller','caller',lambda:False))
            self.assertEqual(exchange.call_count,1)

    def test_new_auto_frame_strict(self):
        req={'action':'chat_auto','model':'qwenpool/auto','messages':[{'role':'user','content':'test'}],'max_tokens':32}
        self.assertTrue(wire._allowed_auto(req))
        self.assertFalse(wire._allowed_auto(dict(req,session='0'*32)))
        self.assertFalse(wire._allowed_auto(dict(req,max_tokens=513)))
        self.assertFalse(wire._allowed_auto(dict(req,model='qwenpool/local-model')))
