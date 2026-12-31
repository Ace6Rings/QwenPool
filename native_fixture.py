# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Exercise a native bundle with isolated synthetic local processes only."""
import argparse, concurrent.futures, json, socket, subprocess, tempfile, time
from pathlib import Path
from test_pool import call_http

def newport():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0));return s.getsockname()[1]
def wait(fn):
    end=time.monotonic()+15
    while time.monotonic()<end:
        if v:=fn():return v
        time.sleep(.1)
    raise RuntimeError('Fixture timed out')
def api(port,method,path,data=None,**kw):
    code,body,_=call_http(port,method,path,data,**kw)
    assert code==200,(path,code,body[:150])
    return json.loads(body)
def main():
    p=argparse.ArgumentParser();p.add_argument('exe');a=p.parse_args();exe=Path(a.exe).resolve()
    assert subprocess.check_output([str(exe),'--version'],text=True).strip()=='Qwen Pool 0.1.6-rc1'
    with tempfile.TemporaryDirectory(prefix='pool-native-fixture-') as tmp:
        root=Path(tmp); procs=[]; dp,wp,gp,ap=[newport() for _ in range(4)]
        def launch(*args,owner=False):
            x=subprocess.Popen([str(exe),*map(str,args)],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf-8');procs.append(x)
            first=x.stdout.readline();assert first, 'Process failed to start'
            if owner:
                line=x.stdout.readline();assert 'Owner dashboard key' in line
                return line.split(':',1)[1].strip()
        try:
            launch('demo-model','--port',dp)
            wk=launch('worker','--state',root/'worker','--port',wp,'--no-browser',owner=True)
            ck=launch('coordinator','--state',root/'coordinator','--port',gp,'--admin-port',ap,'--no-browser',owner=True)
            assert call_http(wp,'GET','/api/state')[0]==401
            assert wk.encode() not in call_http(wp,'GET','/')[1]
            assert ck.encode() not in call_http(ap,'GET','/')[1]
            settings={'endpoint':f'http://127.0.0.1:{dp}/v1','model':'synthetic-demo','alias':'demo','projects':['fixture'],'max_tokens':64,'context':8192,'max_seconds':30,'estimated_tps':40,'task_modes':['interactive'],'tools':False,'efforts':['off'],'consent':True,'expected_revision':0}
            saved=api(wp,'POST','/api/settings',settings,xtoken=wk)
            api(wp,'POST','/api/resume',{'session':False,'expected_revision':saved['settings_revision'],'expected_admission_revision':saved['admission_revision']},xtoken=wk)
            api(ap,'POST','/api/projects/add',{'id':'fixture','scope':'synthetic only','allow_share':True},xtoken=ck)
            api(ap,'POST','/api/workers/local',{'port':wp,'projects':['fixture'],'owner_confirmed':True},xtoken=ck)
            caller=api(ap,'POST','/api/callers/add',{'name':'synthetic','project':'fixture','lanes':['interactive'],'max_jobs':2,'confirmed':True},xtoken=ck)
            token=caller['token']
            relay=subprocess.run([str(exe),'relay','--state',str(root/'worker'),'--port',str(wp)],input=b'{"op":"status"}',capture_output=True,timeout=10)
            assert relay.returncode==0 and json.loads(relay.stdout)['state']=='online'
            bad=subprocess.run([str(exe),'relay','--state',str(root/'worker'),'--port',str(wp)],input=b'{"op":"shell"}',capture_output=True,timeout=10)
            assert bad.returncode!=0
            wait(lambda:any(row['id']=='qwenpool/auto' for row in api(gp,'GET','/v1/models',token=token)['data']))
            with concurrent.futures.ThreadPoolExecutor() as ex:
                f=ex.submit(call_http,gp,'POST','/v1/chat/completions',{'model':'qwenpool/auto','messages':[{'role':'user','content':'synthetic-private-fixture'}],'max_tokens':16,'stream':True},token=token)
                j=wait(lambda:api(wp,'GET','/api/state',xtoken=wk)['pending'])
                assert j['principal']['name']=='synthetic'
                api(wp,'POST','/api/approve',{'id':j['id'],'allow':True,'remember':False},xtoken=wk)
                code,body,_=f.result(timeout=20)
                assert code==200 and b'Synthetic quickstart passed. No real model ran.' in body and b'data: [DONE]' in body
            assert call_http(gp,'GET','/api/audit',token=token)[0]==404
            assert call_http(wp,'GET','/api/audit')[0]==401
            audit=api(wp,'GET','/api/audit',xtoken=wk);assert 'synthetic' in json.dumps(audit)
            assert 'synthetic-private-fixture' not in json.dumps(audit) and token not in json.dumps(audit)
            print('PASS: frozen demo/worker/coordinator/relay, owner login, named caller and explicit host consent, SSE, audit isolation, shell refusal')
        finally:
            for x in reversed(procs):
                x.terminate()
                try:x.wait(timeout=5)
                except subprocess.TimeoutExpired:x.kill();x.wait(timeout=5)
                x.stdout.close()
if __name__=='__main__':main()
