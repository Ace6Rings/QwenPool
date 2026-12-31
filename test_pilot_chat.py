# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Drive the real disposable demo through both local pages. No external hosts."""
import contextlib, io, os, re, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import pilot

class Chat(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('QWENPOOL_TEST_CHROMIUM'),'Optional local browser integration')
    def test_demo(self):
        from playwright.sync_api import sync_playwright,expect
        output=io.StringIO()
        def interact(_):
            host,caller=re.findall(r'(http://127.0.0.1:\d+/) +[^:]+: (\S+)',output.getvalue())
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(executable_path=os.environ['QWENPOOL_TEST_CHROMIUM'],
                                                  chromium_sandbox=True,headless=True)
                try:
                    worker=browser.new_page()
                    client=browser.new_page(viewport={'width':390,'height':844})
                    for page,(url,key),field in [(worker,host,'#ownerkey'),(client,caller,'#token')]:
                        page.route('**/*',lambda route,request,origin=url:route.continue_()
                                   if route.request.url.startswith(origin) else route.abort())
                        page.goto(url)
                        page.locator(field).fill(key)
                        page.locator(field).press('Enter')
                    for index in range(2):
                        client.bring_to_front()
                        client.locator('#send').fill('Synthetic message '+str(index))
                        client.locator('#submit').click(timeout=6000)
                        worker.bring_to_front()
                        expect(worker.locator('#request')).to_contain_text('Synthetic message '+str(index),timeout=8000)
                        worker.locator('#allow').click(timeout=4000)
                        client.bring_to_front()
                        expect(client.get_by_text('Synthetic quickstart passed. No real model ran.',exact=True)).to_have_count(index+1,timeout=8000)
                finally:
                    browser.close()
        with tempfile.TemporaryDirectory(dir=Path.cwd().parent) as tmp, patch.dict(os.environ,QWENPOOL_RELEASE_MODE='synthetic'),contextlib.redirect_stdout(output),patch('builtins.input',interact):
            pilot.smoke(Path(tmp)/'private',2,interactive=True)

