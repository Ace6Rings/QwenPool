# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Playwright smoke of all three user UI entry points in a synthetic loopback fleet."""
import tempfile,threading,uuid,shutil,json
from pathlib import Path
import pool
from playwright.sync_api import sync_playwright
from test_pool import worker_config,server,wait,request
def backend(j,c,emit,cancel):
    if j.request.get("stream"):
        emit(json.dumps({"id":"fixture","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"role":"assistant","content":"UI synthetic answer"},"finish_reason":"stop"}]}));return None
    return {"choices":[{"message":{"content":"UI synthetic answer"}}]}
def main():
    with tempfile.TemporaryDirectory(prefix="qwen-browser-test-") as td:
        root=Path(td);w=pool.Worker(root/"worker",0,backend);h=server(w,"worker");c=pool.Coordinator(root/"coord",0)
        ad=server(c,"admin");gw=server(c,"gateway");c.port=gw.server_port
        try:
            with sync_playwright() as p:
                chromium=shutil.which("chromium") or shutil.which("google-chrome")
                browser=p.chromium.launch(executable_path=chromium,headless=True)
                page=browser.new_page(viewport={"width":780,"height":850});errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{h.server_port}/")
                page.locator("#ownerkey").fill(w.ui);page.locator("#ownersignin").click();page.wait_for_selector("#ownerpanel",state="visible")
                page.locator("#endpoint").fill("http://127.0.0.1:8096/v1")
                page.locator("#model").fill("synthetic-qwen")
                page.locator("#alias").fill("fixture-fast")
                page.locator("#projects").fill("fixture")
                page.locator("#consent").check()
                page.get_by_role("button",name="Save permissions").click()
                page.wait_for_timeout(200)
                assert w.config["model"]=="synthetic-qwen",page.locator("#error").text_content()
                page.locator("#autoconsent").check();page.locator("#session").click()
                wait(lambda:w.status()["state"]=="online")
                page.goto(f"http://127.0.0.1:{ad.server_port}/")
                page.locator("#ownerkey").fill(c.ui);page.locator("#ownersignin").click();page.wait_for_selector("#ownerpanel",state="visible")
                page.get_by_text("Grant a new project").click()
                page.locator("#projectid").fill("fixture");page.locator("#scope").fill("synthetic local project");page.locator("#share").check()
                page.once("dialog",lambda dialog:dialog.accept())
                page.get_by_role("button",name="Create approved project").click()
                wait(lambda:c.projects.get("fixture"));project=c.add_caller({"name":"browser synthetic","project":"fixture","lanes":["interactive"],"confirmed":True})
                from test_pool import fixture_remember
                fixture_remember(w,project["id"],project["name"],"fixture")
                n=pool.Remote(str(uuid.uuid4()),"Mock PC","127.0.0.1",22,"fixture","","","",["fixture"], local_rpc=w.rpc)
                c.nodes[n.id]=n;c.ping(n)
                page.wait_for_timeout(1900);assert "ONLINE" in page.locator("#counts").text_content()
                # Caller in simulated phone-sized browser.
                page.set_viewport_size({"width":390,"height":844})
                page.goto(f"http://127.0.0.1:{gw.server_port}/")
                page.locator("#token").fill(project["token"]);page.locator("#connect").click()
                page.wait_for_selector("#panel",state="visible")
                page.locator("#send").fill("Test chat")
                page.locator("#submit").click()
                page.wait_for_function("document.querySelector('#messages').textContent.includes('UI synthetic answer')",timeout=10000)
                assert not errors,errors
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                # No browser persistence of bearer/chat.
                assert page.evaluate("localStorage.length===0 && sessionStorage.length===0")
                page.locator("#logout").click();page.wait_for_selector("#login",state="visible")
                browser.close()
                print("PASS: worker permissions/resume, admin project/count, authenticated phone-width caller chat, streaming response, logout and no local/session storage")
        finally:
            c.close()
            for q in [gw,ad,h]:q.shutdown();q.server_close()
if __name__=="__main__":main()
