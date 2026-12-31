# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Real loopback-only, throwaway sshd integration test (no machine settings)."""
import getpass, http.client,json,os,re,shutil,socket,subprocess,sys,tempfile,threading,time,uuid
from pathlib import Path
import pool
from test_pool import worker_config,request,server,wait,fixture_remember
def main():
    sshd=shutil.which("sshd");kg=shutil.which("ssh-keygen")
    if not sshd or not kg:print("SKIP: OpenSSH server/client tools unavailable");return 77
    with tempfile.TemporaryDirectory(prefix="qwenpool-ssh-fixture-") as td:
        root=Path(td);os.chmod(root,0o700)
        for x in ["host","client","bad"]:
            subprocess.run([kg,"-t","ed25519","-N","","-f",str(root/x)],check=True,capture_output=True)
        w=pool.Worker(root/"worker",0,backend=lambda *_:{"choices":[{"index":0,"message":{"role":"assistant","content":"SSH FIXTURE OK"},"finish_reason":"stop"}]})
        w.update(worker_config("fixture",50));fixture_remember(w);w.resume({"session":True,"minutes":1,"approve_all":True});h=server(w,"worker")
        fixed=f"{sys.executable} -I {Path(pool.__file__).resolve()} relay --state {w.root} --port {h.server_port}"
        helper=subprocess.run([sys.executable,str(Path(pool.__file__).resolve().parent/"pairing_info.py"),"--host-public-key",str(root/"host.pub"),"--coordinator-public-key",str(root/"client.pub"),"--coordinator-ip","127.0.0.1","--state",str(w.root),"--port",str(h.server_port)],check=True,capture_output=True,text=True)
        line=next(s for s in helper.stdout.splitlines() if s.startswith("restrict,"))
        auth=root/"authorized_keys";auth.write_text(line+"\n");os.chmod(auth,0o600)
        with socket.socket() as sock:sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        cfg=root/"sshd_config";cfg.write_text(f"""Port {port}
ListenAddress 127.0.0.1
HostKey {root/'host'}
PidFile {root/'sshd.pid'}
AuthorizedKeysFile {auth}
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
PermitRootLogin no
AllowUsers {getpass.getuser()}
AllowTcpForwarding no
AllowAgentForwarding no
X11Forwarding no
PermitTTY no
UsePAM no
StrictModes yes
LogLevel VERBOSE
""")
        log=root/"sshd.log"
        test=subprocess.run([sshd,"-t","-f",str(cfg)],capture_output=True,text=True)
        if test.returncode:print("SKIP: isolated sshd configuration not runnable:",test.stderr.strip());h.shutdown();h.server_close();return 77
        with log.open("wb") as lf:
            proc=subprocess.Popen([sshd,"-D","-e","-f",str(cfg)],stdout=lf,stderr=lf)
            c=pool.Coordinator(root/"coordinator",0)
            try:
                try:wait(lambda:_listen(port),3)
                except AssertionError:
                    print("SKIP: isolated sshd could not bind:",log.read_text(errors="replace")[-500:]);return 77
                p=c.add_project({"id":"fixture","scope":"synthetic only","allow_share":True})
                key=(root/"host.pub").read_text();_,fp=pool.ssh_key(key)
                rid=c.add_remote({"label":"Loopback actual SSH worker","host":"127.0.0.1","port":port,"username":getpass.getuser(),"identity":str(root/"client"),"host_key":key,"verified_fingerprint":fp,"projects":["fixture"],"owner_confirmed":True})["id"]
                n=c.nodes[rid]
                try: status=c.rpc(n,{"op":"status"})
                except pool.PoolError as e:
                    print("SKIP: actual SSH authentication unavailable in this isolated environment:",e,log.read_text(errors="replace")[-1000:]);return 77
                assert status["state"]=="online",status
                # Debug output belongs to this disposable loopback SSH
                # client only. Extract and report cipher names, not logs or keys.
                debug_argv=[("LogLevel=DEBUG1" if value=="LogLevel=ERROR" else value) for value in c.ssh_argv(n)]
                debug=subprocess.run(debug_argv,input=pool.as_json({"op":"status"}),capture_output=True,timeout=8)
                assert debug.returncode==0 and json.loads(debug.stdout)["state"]=="online"
                negotiated={}
                for direction,cipher in re.findall(r"kex: (server->client|client->server) cipher: ([^\s]+)",debug.stderr.decode("utf-8","replace")):
                    negotiated[direction]=cipher
                assert set(negotiated)=={"server->client","client->server"}, "Both negotiated directions must be observable"
                assert set(negotiated.values())<=set(pool.SSH_AEAD_CIPHERS.split(",")), "Only allowlisted AEAD ciphers permitted"
                print("PASS: negotiated AEAD server->client",negotiated["server->client"],"client->server",negotiated["client->server"])
                c.ping(n)
                result,jid=c.run_job("fixture",request(),wait_timeout=30)
                assert result["choices"][0]["message"]["content"]=="SSH FIXTURE OK"
                argv=c.ssh_argv(n);argv[-1]="echo THIS_MUST_NOT_EXECUTE"
                forced=subprocess.run(argv,input=pool.as_json({"op":"status"}),capture_output=True,timeout=8)
                assert forced.returncode==0 and json.loads(forced.stdout)["state"]=="online"
                # Wrong pinned host key must fail even with correct client identity.
                bad=(root/"bad.pub").read_text();badkey,_=pool.ssh_key(bad)
                good=n.known_hosts.read_text();n.known_hosts.write_text(f"[127.0.0.1]:{port} "+badkey+"\n")
                try:
                    c.rpc(n,{"op":"status"})
                except pool.PoolError:pass
                else:raise AssertionError("wrong pinned key was accepted")
                n.known_hosts.write_text(good)
                print("PASS: actual SSH restricted relay, automatic job dispatch, forced-command override, pinned host-key rejection")
                return 0
            finally:
                c.close();proc.terminate()
                try:proc.wait(4)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
                h.shutdown();h.server_close()
def _listen(port):
    try:
        with socket.create_connection(("127.0.0.1",port),.15):return True
    except OSError:return False
if __name__=="__main__":raise SystemExit(main())
