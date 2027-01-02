# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Static and synthetic JS logic checks; no network or actual browser required."""
import hashlib,json,re,shutil,subprocess,tempfile,unittest
from pathlib import Path
from build_native import source_manifest
ROOT=Path(__file__).resolve().parent
def script(name):
    return re.search(r"<script>(.*?)</script>",(ROOT/name).read_text(encoding="utf-8"),re.S)[1]
class UiPackagingTests(unittest.TestCase):
    def test_ids_and_no_unsafe_html(self):
        for name in ("admin.html","caller.html","worker.html"):
            html=(ROOT/name).read_text(encoding="utf-8")
            ids=re.findall(r'\bid="([^"]+)"',html)
            with self.subTest(name=name):
                self.assertEqual(len(ids),len(set(ids)))
                self.assertTrue(set(re.findall(r"\$\('([^']+)'\)",script(name)))<=set(ids))
                self.assertNotRegex(script(name),r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|eval)\b")
    def test_editor_layout_contract(self):
        page=(ROOT/"caller.html").read_text(encoding="utf-8")
        self.assertLess(page.index('id="sidebar"'),page.index('<main class="chat">'))
        self.assertLess(page.index('id="send"'),page.index('id="model"'))
        self.assertLess(page.index('id="model"'),page.index('id="submit"'))
        self.assertIn('class="composer-box"',page)
        self.assertIn('aria-controls="sidebar" aria-expanded="false"',page)
        self.assertIn('.status-side.open{display:block}',page)
        self.assertIn('@media(prefers-color-scheme:dark)',page)
        self.assertIn('side.inert=mobile.matches&&!open',script("caller.html"))
        self.assertIn("document.querySelector('.chat').inert=mobile.matches&&open",script("caller.html"))
    @unittest.skipUnless(shutil.which("node"),"Node not installed")
    def test_javascript_syntax(self):
        for name in ("admin.html","caller.html","worker.html"):
            r=subprocess.run(["node","--check"],input=script(name),text=True,capture_output=True,timeout=10)
            self.assertEqual(r.returncode,0,r.stderr)
    @unittest.skipUnless(shutil.which("node"),"Node not installed")
    def test_caller_limit_sse_and_lock(self):
        harness=r'''
const vm=require("node:vm"),assert=require("node:assert/strict");
class E {
 addEventListener(){} setAttribute(){}
 constructor(){this.classList={toggle:()=>{}};this._value='';this.options=[];this.children=[];this.textContent='';this.hidden=false;this.max=32768}
 get value(){return this._value||this.options[0]?.value||''} set value(x){this._value=String(x)}
 replaceChildren(){this.options=[];this.children=[];this._value=''}
 append(...x){this.children.push(...x);this.options.push(...x)}
}
const elements=new Map();const get=x=>{if(!elements.has(x))elements.set(x,new E);return elements.get(x)};
const ctx=vm.createContext({assert,matchMedia:()=>({matches:false,addEventListener:()=>{}}),document:{querySelector:get,getElementById:get,createElement:()=>new E,addEventListener:()=>{},hidden:false},crypto:{getRandomValues:a=>a},window:{addEventListener:()=>{},location:{origin:"http://127.0.0.1:8765"}},setInterval:()=>{},Map,console});
vm.runInContext(process.argv[1],ctx);vm.runInContext(process.argv[2],ctx);
'''
        checks=r"""
modelcaps={auto:{max_tokens:4096,default_output:512,auto_reasoning:true},'bulk.fast':{max_tokens:2048,default_output:1024,auto_reasoning:true}};
$('model').value='qwenpool/auto';efforts();assert.equal($('limit').value,'512');
$('limit').value=768;efforts();assert.equal($('limit').value,'768');
$('model').value='qwenpool/bulk.fast';efforts();assert.equal($('limit').value,'1024');
$('model').value='qwenpool/auto';efforts();assert.equal($('limit').value,'768');
modelcaps.auto.max_tokens=600;efforts();assert.equal($('limit').value,'600');
assert.equal(sseData('data: one\ndata: two'),'one\ntwo');
assert.equal(sseData(': waiting'),'');
token='synthetic';messages=[{role:'user',content:'synthetic'}];lockCaller();
assert.equal(token,'');assert.equal(messages.length,0);assert.equal($('panel').hidden,true);
"""
        r=subprocess.run(["node","-e",harness,script("caller.html"),checks],capture_output=True,text=True,timeout=10)
        self.assertEqual(r.returncode,0,r.stderr)
    def test_source_manifest_pass_and_reject(self):
        with tempfile.TemporaryDirectory(prefix="qwenpack-synthetic-") as td:
            root=Path(td);file=root/"fixture.py";file.write_bytes(b"synthetic\n")
            allow=root/"public_source_files.json";allow.write_text(json.dumps({"files":["fixture.py","public_source_files.json"]}),encoding="utf-8")
            hashes=source_manifest(root)
            self.assertEqual(hashes["fixture.py"],hashlib.sha256(b"synthetic\n").hexdigest())
            manifest=root/"SHA256SUMS.txt";manifest.write_text("".join(h+"  "+n+"\n" for n,h in hashes.items()),encoding="utf-8")
            self.assertEqual(hashes,source_manifest(root))
            file.write_bytes(b"changed\n")
            with self.assertRaises(ValueError):source_manifest(root)
            file.write_bytes(b"synthetic\n")
            manifest.write_text(manifest.read_text()+next(iter(hashes.values()))+"  fixture.py\n",encoding="utf-8")
            with self.assertRaises(ValueError):source_manifest(root)
            manifest.unlink()
            allow.write_text(json.dumps({"files":["../outside"]}),encoding="utf-8")
            with self.assertRaises(ValueError):source_manifest(root)
if __name__=="__main__":unittest.main()
