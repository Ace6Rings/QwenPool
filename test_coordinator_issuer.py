# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Real local TCP, synthetic verified WHOIS, no network changes."""
import ipaddress,json,pathlib,socket,tempfile,unittest,sys,time,contextlib,os
from unittest.mock import patch
import coordinator_issuer as issuer
import coordinator_keys as keys
import identity,quicknet,device_wire as wire,hub,pool
OWN=dict(id='owner',tail='team',ip='127.0.0.1',user='1',name='Owner',is_owner=True)
PEER=dict(id='caller',tail='team',ip='127.0.0.2',user='2',name='Caller',online=True)
class IssuerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        for m in (wire,quicknet):
            p=patch.object(m,'TAIL',ipaddress.ip_network('127.0.0.0/8'));p.start();self.addCleanup(p.stop)
        self.store=identity.Store(pathlib.Path(self.tmp.name)/'local')
        self.peers=[PEER.copy()]
        self.proofs=[]
        def whois(ip,port):
            self.proofs.append((ip,port))
            return issuer.PeerProof('caller','2',ip)
        self.authority=issuer.Authority(OWN,self.store,whois,snapshot=lambda:(OWN,self.peers[:]))
        self.service=issuer.Service(self.authority)
        self.addCleanup(self.service.close)
        with socket.socket() as sock:
            sock.bind((OWN['ip'],0));port=sock.getsockname()[1]
        p=patch.object(wire,'WIRE',port);p.start();self.addCleanup(p.stop)
    def test_real_tcp_exact_approval_epoch_usage_and_revoke(self):
        # Even a broad role callback cannot create an issuer grant on its own.
        with hub.serve(OWN,lambda ip,role:'caller' if ip==PEER['ip'] and role=='user' else None,lambda *_:None,key_service=self.service,verify_connection=self.authority.verify_connection):
            with self.assertRaises(RuntimeError):wire.issue_key(PEER,OWN,lambda:True,'test')
            self.store.remember(OWN,PEER,'hub-user')
            ident,bearer,ttl=wire.issue_key(PEER,OWN,lambda:True,'test',ttl_seconds=120,max_output=32)
            self.assertEqual(ttl,120)
            self.assertTrue(all(ip==PEER['ip'] and 1<=port<=65535 for ip,port in self.proofs))
            meta=self.service.ledger.operator_snapshot()[0]
            self.assertEqual(meta['id'],ident);self.assertNotIn(bearer,json.dumps(meta))
            self.assertNotIn(PEER['ip'],json.dumps(meta))
            # Existing bearer remains usable by possession after issuer goes offline,
            # while daemon still reports exact authorized device in its network map.
            self.peers=[dict(PEER,online=False)]
            self.assertEqual(self.service.ledger.visible_models(bearer),['qwenpool/auto'])
            with self.assertRaises(RuntimeError):wire.issue_key(PEER,OWN,lambda:True,'offline')
            self.peers=[PEER.copy()]
            self.assertTrue(wire.revoke_key(PEER,OWN,lambda:True,ident))
            with self.assertRaises(keys.KeyDenied):self.service.ledger.visible_models(bearer)
            _,fresh,_=wire.issue_key(PEER,OWN,lambda:True,'replacement')
            self.store.revoke(OWN,PEER,'hub-user')
            self.store.remember(OWN,PEER,'hub-user')
            with self.assertRaises(keys.KeyDenied):self.service.ledger.visible_models(fresh)
            _,new,_=wire.issue_key(PEER,OWN,lambda:True,'new')
            self.peers=[]
            with self.assertRaises(keys.KeyDenied):self.service.ledger.visible_models(new)
        self.assertTrue(self.service.ledger._closed)
    def test_forged_identity_and_fields_rejected(self):
        self.store.remember(OWN,PEER,'hub-user')
        with hub.serve(OWN,lambda *_:'caller',lambda *_:None,key_service=self.service,verify_connection=self.authority.verify_connection):
            with patch.object(self.authority,'whois',return_value=issuer.PeerProof('other','2',PEER['ip'])):
                with self.assertRaises(RuntimeError):wire.issue_key(PEER,OWN,lambda:True,'test')
            with self.assertRaises(RuntimeError):
                wire._request(PEER,OWN,lambda:True,{'action':'issue_key','name':'test','origin':'forged'})
            with self.assertRaises(RuntimeError):
                wire.issue_key(PEER,OWN,lambda:True,'bad',max_output=513)
            self.assertEqual(self.service.ledger.operator_snapshot(),[])
    def test_remote_invalid_utf8_receipt_is_explicitly_quarantined(self):
        self.store.remember(OWN,PEER,'hub-user')
        brokers=[]
        with hub.serve(OWN,lambda ip,role:'caller' if ip==PEER['ip'] and role=='user' else None,
                       lambda *_:None,key_service=self.service,on_start=brokers.append,verify_connection=self.authority.verify_connection):
            def bad(*_):return {'reply':'\ud800','usage':{'input_tokens':3,'output_tokens':2},'release_mode':'synthetic'}
            with brokers[0].local_receipt_worker('qwenpool/demo','synthetic',lambda:True,bad):
                _,bearer,_=wire.issue_key(PEER,OWN,lambda:True,'test')
                payload={'model':'qwenpool/auto','messages':[{'role':'user','content':'fixture'}],'max_tokens':16}
                status,body=wire.key_rpc(PEER,OWN,lambda:True,bearer,payload)
                self.assertEqual(status,502)
                self.assertEqual(self.service.ledger.operator_snapshot()[0]['uncertain'],1)
    def test_opt_in_remote_key_restart_and_revocation(self):
        self.store.remember(OWN,PEER,'hub-user')
        root=pathlib.Path(self.tmp.name)/'persistent'
        def service():
            a=issuer.Authority(OWN,self.store,self.authority.whois,snapshot=lambda:(OWN,self.peers[:]))
            return issuer.Service(a,persistence_root=root)
        @contextlib.contextmanager
        def serve(svc):
            port=wire.WIRE
            if os.name=='nt':
                with socket.socket() as sock:
                    sock.bind((OWN['ip'],0));port=sock.getsockname()[1]
            with patch.object(wire,'WIRE',port),hub.serve(OWN,lambda ip,role:'caller' if ip==PEER['ip'] and role=='user' else None,lambda *_:None,key_service=svc,verify_connection=svc.authority.verify_connection):
                with socket.socket() as other:
                    if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):other.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                    else:other.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                    with self.assertRaises(OSError):other.bind((OWN['ip'],port));other.listen(1)
                yield
        first=service()
        with serve(first):ident,bearer,_=wire.issue_key(PEER,OWN,lambda:True,'persisted',ttl_seconds=120)
        second=service()
        self.assertEqual(second.ledger.visible_models(bearer),['qwenpool/auto'])
        with serve(second):
            restored=wire.list_issued_keys(PEER,OWN,lambda:True)
            self.assertEqual([r['id'] for r in restored],[ident])
            self.assertNotIn(bearer,json.dumps(restored))
            self.assertTrue(wire.revoke_key(PEER,OWN,lambda:True,ident))
        third=service()
        try:
            with self.assertRaises(keys.KeyDenied):third.ledger.visible_models(bearer)
        finally:third.close()
    def test_persistent_local_owner_key_exact_device_binding(self):
        root=pathlib.Path(self.tmp.name)/'owner-persistent'
        def make(own=OWN):
            a=issuer.Authority(own,self.store,lambda *_:None,snapshot=lambda:(own,[]))
            return issuer.Service(a,persistence_root=root)
        first=make();ident,bearer=first.issue_local();first.close()
        second=make();self.assertEqual(second.ledger.visible_models(bearer),['qwenpool/auto']);second.close()
        changed=dict(OWN,id='other-owner')
        with self.assertRaises(keys.KeyDenied):make(changed)
        third=make();third.operator_revoke(ident);third.close()
        final=make()
        try:
            with self.assertRaises(keys.KeyDenied):final.ledger.visible_models(bearer)
        finally:final.close()
    def test_native_whois_parser_requires_exact_ip_and_identity(self):
        raw={'Node':{'StableID':'caller','User':2,'Addresses':['127.0.0.2/32']},'UserProfile':{'ID':2}}
        self.assertEqual(issuer.parse_whois(json.dumps(raw).encode(),PEER['ip']),issuer.PeerProof('caller','2',PEER['ip']))
        self.assertIsNone(issuer.parse_whois(json.dumps(raw).encode(),'127.0.0.3'))
        raw['Node']['Tags']=['tag:test']
        self.assertIsNone(issuer.parse_whois(json.dumps(raw).encode(),PEER['ip']))


class BoundedWhoisTests(unittest.TestCase):
    def test_capture_hard_limit_before_child_exit(self):
        started=time.monotonic()
        with self.assertRaises(pool.PoolError):
            issuer._bounded_call([sys.executable,'-B','-c','import sys,time;sys.stdout.buffer.write(b"x"*131072);sys.stdout.flush();time.sleep(10)'],3,4096)
        self.assertLess(time.monotonic()-started,8)
    def test_small_output_and_stderr_ceiling(self):
        self.assertEqual(issuer._bounded_call([sys.executable,'-B','-c','print("ok")'],3,4096).strip(),b'ok')
        with self.assertRaises(pool.PoolError):
            issuer._bounded_call([sys.executable,'-B','-c','import sys;sys.stderr.buffer.write(b"x"*65536);sys.stderr.flush()'],3,4096)
    def test_path_identity_rejects_symlink(self):
        if sys.platform.startswith('win'):self.skipTest('POSIX symlink fixture')
        with tempfile.TemporaryDirectory() as tmp:
            p=pathlib.Path(tmp)/'file';p.write_text('test')
            link=p.with_name('link');link.symlink_to(p)
            with self.assertRaises(ValueError):issuer._path_identity(link)

class PinnedStatusTests(unittest.TestCase):
    def test_status_uses_exact_verified_program_no_path_fallback(self):
        from test_identity import node
        from unittest.mock import Mock
        program=pathlib.Path('/fixture/tailscale')
        pinned=issuer.PinnedWhois.__new__(issuer.PinnedWhois);pinned.program=program;pinned._verified_identity=Mock(return_value='identity');pinned._after=Mock()
        state=dict(BackendState='Running',Self=node(1,Capabilities=['https://tailscale.com/cap/is-owner']),CurrentTailnet={'StableID':'t'},Peer={'b':node(2,Online=False,InNetworkMap=True)})
        with patch.object(issuer,'_bounded_call',return_value=json.dumps(state).encode()) as call,patch.object(quicknet,'_status',side_effect=AssertionError('Unpinned status forbidden')):
            own,peers=pinned.snapshot(include_offline=True);self.assertTrue(own['is_owner']);self.assertFalse(peers[0]['online'])
            call.assert_called_once_with([str(program),'status','--json'],8,2*1024*1024);pinned._after.assert_called_once_with('identity')
        for raw in (b'{"BackendState":"Running","BackendState":"Stopped"}',b'{"BackendState":"Stopped"}',b'x'*(2*1024*1024+1)):
            with patch.object(issuer,'_bounded_call',return_value=raw):
                with self.assertRaises(ValueError):pinned.snapshot()
        pinned._verified_identity.side_effect=ValueError('Changed')
        with patch.object(issuer,'_bounded_call') as call:
            with self.assertRaises(ValueError):pinned.snapshot()
            call.assert_not_called()
    def test_directory_only_uses_provided_verified_snapshot(self):
        import hub_ui
        from unittest.mock import Mock
        own=dict(id='owner',tail='team',ip='100.64.0.1',user='1',name='Owner',is_owner=True)
        peer=dict(id='caller',tail='team',ip='100.64.0.2',user='2',name='Caller');snapshot=Mock(return_value=(own,[peer]))
        with patch('identity.snapshot',side_effect=AssertionError('Unpinned lookup forbidden')),patch('identity.Store') as store:
            store.return_value.denied.return_value=False;store.return_value.trusted.return_value=True
            d=hub_ui.Directory(snapshot=snapshot);self.assertEqual(d.authorize(peer['ip'],'user'),'caller');self.assertGreaterEqual(snapshot.call_count,2)
    def test_duplicate_whois_fields_rejected(self):
        raw=b'{"Node":{"StableID":"a","StableID":"b","Addresses":["100.64.0.2/32"]},"UserProfile":{"ID":2}}'
        self.assertIsNone(issuer.parse_whois(raw,'100.64.0.2'))
