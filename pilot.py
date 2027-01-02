# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Portable friend pilot. No credentials, external connections or machine setup required for check."""
import argparse
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

import pool
import demo_model

BASE = Path(__file__).resolve().parent


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def integrity():
    entries = json.loads((BASE/'public_source_files.json').read_text(encoding='utf-8'))['files']
    sums = {}
    for line in (BASE/'SHA256SUMS.txt').read_text(encoding='utf-8').splitlines():
        digest, name = line.split('  ', 1)
        require(name not in sums, 'Repeated manifest entry')
        sums[name] = digest
    require(set(entries) == set(sums), 'File list mismatch')
    for name in entries:
        path = BASE/name
        require(path.resolve().is_relative_to(BASE) and not path.is_symlink()
                and hashlib.sha256(path.read_bytes()).hexdigest() == sums[name],
                'Changed or missing file: '+name)
    print('PASS  Packaged source checksums')


@contextlib.contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


def call(port, path, token=None, payload=None, timeout=15):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer '+token
    try:
        conn.request('GET' if payload is None else 'POST', path,
                     None if payload is None else pool.as_json(payload), headers)
        reply = conn.getresponse()
        return reply.status, reply.read()
    finally:
        conn.close()


def probe(port,token):
    require(len(token)==43 and all(c.isascii() and (c.isalnum() or c in '-_') for c in token),
            'Use an individual caller token')
    code,raw=call(port,'/v1/models',token)
    require(code==200 and any(item.get('id')=='qwenpool/demo' for item in json.loads(raw)['data']),
            'Authorized demo worker not available. Check caller grant and host status.')
    print('PASS  Authorized demo worker discovered. Approve the test on the host.')
    code,raw=call(port,'/v1/chat/completions',token,dict(
        model='qwenpool/demo',messages=[dict(role='user',content='QwenPool synthetic pilot check')],
        max_tokens=64,stream=False),timeout=90)
    require(code==200 and json.loads(raw)['choices'][0]['message']['content']==
            'Synthetic quickstart passed. No real model ran.', 'Demo reply was not confirmed')
    print('PASS  Approved synthetic reply returned through the caller gateway')


def smoke(root, count, interactive=False):
    """Actual HTTP at all three boundaries, synthetic model and disposable grants."""
    with contextlib.ExitStack() as stack:
        backend = stack.enter_context(serving(demo_model.ThreadingHTTPServer(
            ('127.0.0.1', 0), demo_model.DemoHandler)))
        worker = pool.Worker(root/'worker', 0)
        stack.callback(worker._state_owner.close)
        stack.callback(worker.stop_maintenance)
        worker.update(dict(endpoint=f'http://127.0.0.1:{backend}/v1',
                           model='synthetic-demo', alias='demo', projects=['pilot'],
                           max_tokens=512, context=8192, max_seconds=30, estimated_tps=30,
                           tools=False, efforts=['off'], consent=True, task_modes=['interactive']))
        worker.resume({})
        stack.callback(worker.pause)
        port = stack.enter_context(serving(pool.PoolHTTP(0,worker,'worker')))
        coord = pool.Coordinator(root/'coordinator', 0)
        stack.callback(coord.close)
        gateway = stack.enter_context(serving(pool.PoolHTTP(0,coord,'gateway')))
        coord.add_project(dict(id='pilot', scope='Disposable test only', allow_share=True))
        grant = coord.add_caller(dict(name='Disposable tester',project='pilot',
                                lanes=['interactive'],confirmed=True,max_jobs=1))
        token = grant['token']
        node = coord.add_local(dict(owner_confirmed=True,projects=['pilot'],port=port))
        coord.ping(coord.nodes[node['id']])
        until = time.monotonic()+6
        while coord.status(coord.nodes[node['id']])!='online':
            require(time.monotonic()<until,'Worker status was not confirmed')
            time.sleep(.05)
        require(call(gateway,'/v1/models')[0] in (401,403), 'Anonymous caller admitted')
        require(call(gateway,'/v1/models',token)[0] == 200, 'Authorized discovery failed')
        print('PASS  Local worker registration and private model discovery')
        if interactive:
            print('Temporary loopback demo. Use synthetic input only. No model runs.')
            print(f'1. Host    http://127.0.0.1:{port}/   Owner key: {worker.ui}')
            print(f'2. Caller  http://127.0.0.1:{gateway}/   Caller token: {token}')
            print('3. Send a message as caller, then switch to the host tab and approve it.')
            print('Keep both credentials private. Each is valid only for this demo.')
            try:
                input('Press Enter here to end the demo and discard its state. ')
            except (EOFError, KeyboardInterrupt):
                pass
            return
        stop = threading.Event()
        approved = []
        def approve_fixture():
            while not stop.wait(.02):
                with worker.lock:
                    for job in list(worker.jobs.values()):
                        if job.state=='approval' and job.principal['id']==grant['id']:
                            worker.approve(dict(id=job.id,allow=True))
                            approved.append(job.id)
        approver = threading.Thread(target=approve_fixture,daemon=True)
        approver.start()
        stack.callback(approver.join,2)
        stack.callback(stop.set)
        for i in range(count):
            streaming = bool(i%2)
            if i==0:
                probe(gateway,token)
            else:
                code, raw = call(gateway,'/v1/chat/completions',token,dict(
                    model='qwenpool/auto',stream=streaming,max_tokens=64,
                    messages=[dict(role='user',content='Disposable fixture')]))
                require(code==200 and b'Synthetic quickstart passed.' in raw,
                        f'Fixture job {i+1} failed (HTTP {code}). Check the local runtime and state permissions.')
                require(not streaming or b'[DONE]' in raw, 'Incomplete streaming reply')
            until = time.monotonic()+6
            peer = coord.nodes[node['id']]
            while peer.reserved or peer.drain_caller:
                require(time.monotonic()<until, 'Coordinator did not release the reservation')
                time.sleep(.05)
            require(worker.status()['accepting'] and not worker.execution_path.exists(),
                    'Release unconfirmed, next job blocked')
        require(len(set(approved))==count, 'Host approval count mismatch')
        print(f'PASS  {count} individually approved jobs, streamed and ordinary replies, slot reuse')
        coord.change_caller(dict(id=grant['id'],confirmed=True,enabled=False))
        require(call(gateway,'/v1/models',token)[0] in (401,403), 'Revocation failed')
        print('PASS  Revoked caller denied')
    restarted = pool.Coordinator(root/'coordinator',0)
    try:
        with serving(pool.PoolHTTP(0,restarted,'gateway')) as gw:
            require(call(gw,'/v1/models',token)[0] in (401,403), 'Revocation lost after restart')
    finally:
        restarted.close()
    print('PASS  Revocation survived coordinator restart')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['applet','hub','devices','host-ui','local','share','join','check','demo','worker','coordinator','fixture','fixture-host','probe'])
    parser.add_argument('--jobs',type=int,choices=range(2,101),default=4,metavar='2..100')
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--strict-metadata',action='store_true',help='Require exact dedicated model and per-slot context metadata (worker only)')
    args = parser.parse_args()
    if args.strict_metadata and args.mode!='worker':parser.error('--strict-metadata requires worker mode')
    integrity()
    print('QwenPool',pool.VERSION)
    if args.mode == 'applet':
        import applet
        return applet.main([])
    if args.mode == 'hub':
        import hub_ui
        hub_ui.main()
        return 0
    if args.mode in ('devices', 'host-ui'):
        try:
            import devices_ui
        except ImportError as exc:
            raise RuntimeError('Install Python with Tk support. Missing module: '+str(exc.name)) from None
        devices_ui.main('host' if args.mode == 'host-ui' else 'user')
        return 0
    if args.mode in ('local','share','join'):
        import quick
        try:
            quick.run(args.mode)
        except (KeyboardInterrupt, EOFError):
            print('Session closed.')
        except OSError as exc:
            if getattr(exc, 'winerror', None) in (10048,10013):
                raise RuntimeError('Port busy or blocked. Close other quick sessions and check local access.') from None
            raise
        return 0
    if args.mode=='probe':
        import getpass
        require(sys.stdin.isatty(),'Use an interactive console')
        probe(8765,getpass.getpass('Individual caller token (hidden): ').strip())
        return 0
    if args.mode in ('check','demo'):
        os.environ['QWENPOOL_RELEASE_MODE']='synthetic'
        # Verify privacy before writing even short-lived synthetic keys.
        with tempfile.TemporaryDirectory(prefix='qwenpool-',dir=BASE.parent if os.name=='nt' else None) as tmp:
            root=Path(tmp)/'private'
            pool.private_dir(root)
            smoke(root,args.jobs,interactive=args.mode=='demo')
        print('Local synthetic checks complete. No real model or remote peer was tested.')
        return 0
    if args.mode=='fixture':
        return demo_model.main([])
    if args.mode=='worker':
        print('Requires a dedicated, keyed, loopback llama.cpp server with /slots.')
        os.environ['QWENPOOL_RELEASE_MODE']='llama-slots-strict' if args.strict_metadata else 'llama-slots'
    elif args.mode=='fixture-host':
        os.environ['QWENPOOL_RELEASE_MODE']='synthetic'
    role='worker' if args.mode=='fixture-host' else args.mode
    state=pool.default_state(role).parent.parent/'QwenPoolPilotRC1'/role
    pool.private_dir(state)
    print('Pilot state:',state)
    return pool.main([role,'--state',str(state)]+(['--no-browser'] if args.no_browser else []))


if __name__=='__main__':
    try:
        sys.exit(main())
    except (pool.PoolError,OSError,RuntimeError,ValueError,http.client.HTTPException) as error:
        print('STOP:',error,file=sys.stderr)
        sys.exit(1)
