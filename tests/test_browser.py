"""Browser acceptance for the editor and catalog using a disposable collection."""

from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from threading import Lock, Thread
from urllib.request import urlopen
import base64
from contextlib import suppress
import json
import os
import platform
import shutil
import subprocess
import time
import unittest
from unittest.mock import patch

from kbforge.app import Handler
from kbforge.diagrams import RENDER_PROCESS_TIMEOUT, RENDER_QUEUE_TIMEOUT
from kbforge.local_settings import native_io_path
from kbforge.network import AddressHTTPServer
from kbforge.publishing import export_html
from kbforge.repository import INITIAL_BODY, Repository, load_article, save_article, write_json
from kbforge.update import StableUpdate
from browser_evidence import BrowserEvidence
from test_diagrams import DIAGRAMS_AVAILABLE, FIXTURES

try:
    from websocket import WebSocketException, WebSocketTimeoutException, create_connection
except ImportError:
    create_connection = None
    WebSocketException = OSError
    WebSocketTimeoutException = TimeoutError

CHROME = os.getenv("KBFORGE_CHROME")
EXAMPLE = Path(__file__).resolve().parents[1] / "example"


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class BrowserNavigating(Exception):
    pass


@unittest.skipUnless(CHROME and create_connection and shutil.which("pandoc"),
                     "Set KBFORGE_CHROME and install Pandoc and websocket-client.")
class BrowserTest(unittest.TestCase):
    def setUp(self):
        self.evidence = BrowserEvidence.install(self)
        temp_root = Path(gettempdir())
        workspace = TemporaryDirectory(dir=native_io_path(temp_root))
        self.addCleanup(self.clean_workspace, workspace)
        self.root = temp_root / Path(workspace.name).name
        collection = self.root / "collection"
        shutil.copytree(EXAMPLE, collection)
        config = Repository(collection).config
        config["catalog"] = {"category_aliases": {"Support desk": ["Field support"]}}
        write_json(collection / "kbforge.yaml", config)
        self.repo = Repository(collection)
        artifacts = getattr(self, "artifact_dir", None)
        evidence = self.evidence

        class BrowserHandler(QuietHandler):
            def do_POST(self):
                route = self.path.partition("?")[0]
                if evidence and route in ("/publications", "/preview"):
                    self.diagnostic_route = route
                    with evidence.request(route):
                        super().do_POST()
                else:
                    super().do_POST()

            def send_response(self, code, message=None):
                if route := getattr(self, "diagnostic_route", ""):
                    evidence.event("http.response", route=route, status=code)
                super().send_response(code, message)

            def log_message(self, format, *args):
                if artifacts:
                    with (artifacts / "http.log").open("a", encoding="utf-8") as log:
                        log.write(format % args + "\n")

        server = self.enterContext(AddressHTTPServer(
            ip_address("127.0.0.1"), 0,
            lambda *args: BrowserHandler(self.repo, "browser-fixture", *args),
        ))
        server.write_lock = Lock()
        server.update_lock = Lock()
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        profile = self.root / "browser"
        startup_log = self.root / "chrome-startup.log"
        self.record("browser.launch")
        with startup_log.open("wb") as log:
            chrome = subprocess.Popen([
                CHROME, "--headless", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
                "--disable-sync", "--disable-component-update", "--no-proxy-server", "about:blank",
            ], stdout=subprocess.DEVNULL, stderr=log)
        self.addCleanup(self.stop, chrome)
        port_file = profile / "DevToolsActivePort"

        def devtools_page():
            if chrome.poll() is not None:
                self.fail(f"Chrome exited with status {chrome.returncode} before DevTools became ready.")
            try:
                lines = port_file.read_text(encoding="utf-8").splitlines()
                if not lines or not lines[0].isdigit():
                    return None
                with urlopen(f"http://127.0.0.1:{lines[0]}/json/list", timeout=1) as response:
                    return next((tab for tab in json.load(response)
                                 if tab.get("type") == "page" and tab.get("webSocketDebuggerUrl")), None)
            except (OSError, ValueError):
                return None

        try:
            page = self.wait(devtools_page, "Chrome to expose a DevTools page", timeout=30)
        except AssertionError as error:
            self.record("browser.startup-failed", chrome_exit=chrome.poll(), port_file=port_file.is_file())
            self.stop(chrome)
            if artifacts:
                startup = startup_log.read_text(encoding="utf-8", errors="replace")
                (artifacts / startup_log.name).write_text(startup, encoding="utf-8")
            self.fail(str(error))
        self.record("browser.devtools-ready")
        self.socket = create_connection(page["webSocketDebuggerUrl"], timeout=10, suppress_origin=True)
        self.addCleanup(self.socket.close)
        self.message_id = 0
        self.addCleanup(self.close_browser, chrome)
        self.record("browser.connected")
        if evidence:
            self.addCleanup(evidence.finish)
            self.record("browser.version", product=self.cdp("Browser.getVersion")["product"])
        if artifacts:
            self.cdp("Emulation.setDeviceMetricsOverride", width=1200, height=900, deviceScaleFactor=1, mobile=False)
            version = self.cdp("Browser.getVersion")
            write_json(artifacts / "browser.json", {"product": version["product"], "protocol": version["protocolVersion"]})
            self.addCleanup(self.capture_artifact, "final")

    def record(self, stage, **fields):
        if self.evidence:
            self.evidence.event(stage, **fields)

    def wait_for_browser_result(self, expression, stage, *, timeout):
        previous = None

        def ready():
            nonlocal previous
            state = self.js(expression)
            if state != previous:
                self.record(stage + ".state", **state)
                previous = state
            self.assertFalse(state["failed"], f"The application reported a failure during {stage}: {state}")
            return state["ready"]

        try:
            self.wait(ready, stage, timeout=timeout)
        except AssertionError:
            self.record(stage + ".assertion", last_state=previous)
            raise

    def capture_artifact(self, label):
        if folder := getattr(self, "artifact_dir", None):
            with suppress(Exception):
                image = self.cdp("Page.captureScreenshot", format="png")
                (folder / f"{label}.png").write_bytes(base64.b64decode(image["data"]))

    @staticmethod
    def stop(chrome):
        if chrome.poll() is not None:
            return
        chrome.terminate()
        try:
            chrome.wait(timeout=5)
        except subprocess.TimeoutExpired:
            chrome.kill()
            chrome.wait(timeout=5)

    def close_browser(self, chrome):
        if chrome.poll() is not None:
            return
        # Let Chromium close its renderer and cache processes before deleting the profile.
        with suppress(OSError, WebSocketException, subprocess.TimeoutExpired):
            self.message_id += 1
            self.socket.send(json.dumps({"id": self.message_id, "method": "Browser.close"}))
            chrome.wait(timeout=5)

    @staticmethod
    def clean_workspace(workspace):
        # Windows can release a Chromium cache handle shortly after its browser process exits.
        for attempt in range(21):
            try:
                workspace.cleanup()
                return
            except PermissionError:
                if os.name != "nt" or attempt == 20:
                    raise
                time.sleep(0.15)

    def wait(self, condition, description, *, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if result := condition():
                    return result
            except (BrowserNavigating, WebSocketTimeoutException):
                # Chrome may pause DevTools while a new document or PDF build is pending.
                pass
            time.sleep(0.05)
        self.fail(f"Timed out waiting for {description}")

    def cdp(self, method, **params):
        self.message_id += 1
        self.socket.send(json.dumps({"id": self.message_id, "method": method, "params": params}))
        while True:
            reply = json.loads(self.socket.recv())
            if reply.get("id") == self.message_id:
                if method == "Runtime.evaluate" and reply.get("error", {}).get("message") in (
                    "Inspected target navigated or closed",
                    "Cannot find default execution context",
                    "Execution context was destroyed.",
                ):
                    raise BrowserNavigating
                self.assertNotIn("error", reply)
                return reply["result"]

    def js(self, expression):
        result = self.cdp("Runtime.evaluate", expression=expression, returnByValue=True)
        self.assertNotIn("exceptionDetails", result)
        return result["result"].get("value")

    def visit(self, url, condition):
        self.cdp("Page.navigate", url=url)
        self.wait(lambda: self.js(f"document.readyState === 'complete' && ({condition})"), url)

    def workspace(self, path, ready):
        url = self.base + path
        self.visit(url, f"location.href === {json.dumps(url)} && ({ready})")

    def click(self, selector):
        self.js(f"document.querySelector({json.dumps(selector)}).click()")

    def test_intelligent_search_original_location_and_responsive_layout(self):
        from tools.search_cases import fixture

        fixture(self.repo)
        self.enterContext(patch.dict(os.environ, KBFORGE_INTELLIGENT_SEARCH="1",
                                     KBFORGE_SEARCH_COLLECTION=str(self.repo.root),
                                     KNOWLEDGE_REVIEW_KEY="s" * 40, KBFORGE_CHAT_DRAFTS="0",
                                     KBFORGE_SEARCH_SEMANTIC="0"))
        def query_pulse(ready="true"):
            self.workspace("/search", f"!!document.querySelector('#search-form').onsubmit && ({ready})")
            self.js("document.querySelector('#search-query').value='PulseLatch';document.querySelector('#search-form').requestSubmit()")
            self.wait(lambda: self.js("document.querySelector('.search-result details')?.textContent.includes('PulseLatch')"),
                      "indexed duplicate passages", timeout=30)

        query_pulse()
        artifacts = os.getenv("KBFORGE_SEARCH_SCREENSHOTS")
        for name, width, scheme in (("desktop", 1440, "light"), ("tablet", 768, "dark"), ("mobile", 390, "dark")):
            if name == "tablet":
                self.repo.config["workspace"] = {"background": "#171d25", "accent": "#9fc0df"}
                write_json(self.repo.root / "kbforge.yaml", self.repo.config)
                self.visit("about:blank", "location.href === 'about:blank'")
                query_pulse("getComputedStyle(document.body).backgroundColor === 'rgb(23, 29, 37)'")
            self.cdp("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
            self.cdp("Emulation.setEmulatedMedia", features=[{"name":"prefers-color-scheme", "value":scheme}])
            self.wait(lambda: self.js(f"window.innerWidth === {width}"), "viewport resize")
            self.assertTrue(self.js("document.documentElement.scrollWidth <= window.innerWidth"))
            if artifacts:
                folder = Path(artifacts)
                folder.mkdir(parents=True, exist_ok=True)
                image = self.cdp("Page.captureScreenshot", format="png")
                (folder / f"{name}-results.png").write_bytes(base64.b64decode(image["data"]))
        self.click("#search-locale")
        self.assertEqual(self.js("document.querySelector('#search-title').textContent"), "智能搜索")
        self.click(".search-result details summary")
        self.click(".search-result details button")
        self.wait(lambda: self.js("!!document.querySelector('.kb-selected')"), "selected source position")
        self.assertEqual(self.js("document.querySelector('.kb-selected').closest('ol').start"), 7)
        self.assertEqual(self.js("document.querySelector('.kb-selected strong').textContent"), "Pulse")
        self.assertEqual(self.js("[...CSS.highlights.get('kb-source')].map(r=>r.toString())"), ["PulseLatch"])
        self.assertTrue(self.js("document.querySelector('.kb-selected').getBoundingClientRect().top < innerHeight"))
        self.assertTrue(self.js("document.documentElement.scrollWidth <= window.innerWidth"))
        if artifacts:
            image = self.cdp("Page.captureScreenshot", format="png")
            (folder / "mobile-zh-source.png").write_bytes(base64.b64decode(image["data"]))
            self.cdp("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
            self.cdp("Emulation.setEmulatedMedia", features=[{"name":"prefers-color-scheme", "value":"dark"}])
            self.js("document.querySelector('.kb-selected').scrollIntoView()")
            image = self.cdp("Page.captureScreenshot", format="png")
            (folder / "desktop-dark-source.png").write_bytes(base64.b64decode(image["data"]))
            timing = self.js("""Object.fromEntries(Object.entries(document.querySelector('#knowledge-search').dataset)
                .filter(([key]) => key.endsWith('Ms')))""")
            (folder / "browser-timings.json").write_text(json.dumps(timing), encoding="utf-8")
        self.click("#search-prev")
        self.assertEqual(self.js("document.querySelector('.kb-selected').closest('ol').start"), 1)
        self.click("#search-clear")
        self.assertFalse(self.js("CSS.highlights.has('kb-source')"))
        self.click("#search-back")
        self.wait(lambda: self.js("!document.querySelector('#search-results-view').hidden"), "restored search")
        self.assertEqual(self.js("document.querySelector('#search-query').value"), "PulseLatch")
        self.assertTrue(self.js("document.querySelector('.search-result details').open"))

        self.js("""window.fetch = () => new Promise(() => {});
                  document.querySelector('#search-query').value='cancel test';
                  document.querySelector('#search-form').requestSubmit();""")
        self.click("#search-cancel")
        self.assertEqual(self.js("document.querySelector('#search-status').textContent"), "搜索已取消。")
        self.assertFalse(self.js("document.querySelector('#search-retry').hidden"))

    def test_chat_progress_cancellation_sources_and_responsive_layout(self):
        self.enterContext(patch.dict(os.environ, KBFORGE_CHAT_COLLECTION=str(self.repo.root),
                                     KNOWLEDGE_REVIEW_KEY="browser-fixture", KBFORGE_CHAT_DRAFTS="1"))
        self.workspace("/chat", "!!document.querySelector('form').onsubmit")
        # Hold responses until explicitly released, including after abort.
        self.js("""window.calls = [];
            window.fetch = (url, opts) => new Promise(resolve => calls.push({resolve, opts}));
            Object.defineProperty(navigator, "clipboard", {value:{writeText: async value => window.copied=value}});
            window.tick = null;
            window.setInterval = callback => {window.tick=callback; return 1};
            window.now = 0;
            Object.defineProperty(performance, "now", {value:() => window.now});""")
        self.input("textarea", "What should I check?")
        self.click('[value="chat"]')
        self.assertTrue(self.js("document.querySelector('form').getAttribute('aria-busy')==='true'"))
        self.assertIn("first request", self.js("document.querySelector('#note').textContent"))
        self.js("window.now=63000; window.tick(); document.querySelector('form').requestSubmit()")
        self.assertEqual(self.js("document.querySelector('#elapsed').textContent"), "63 s")
        self.assertEqual(self.js("calls.length"), 1)
        self.click("#cancel")
        self.assertTrue(self.js("calls[0].opts.signal.aborted"))
        self.click("#retry")
        self.js("calls[0].resolve({ok:true,json:async()=>({answer:'STALE',sources:[],warnings:[]})})")
        self.js("calls[1].resolve({ok:false})")
        self.wait(lambda: self.js("!document.querySelector('#retry').hidden"), "retry action")
        self.assertEqual(self.js("document.querySelector('textarea').value"), "What should I check?")
        self.click("#retry")
        self.js("""const evidence = {title:"<img src=x onerror=alert(1)>", heading:"检查", language:"zh-CN",
                    status:"draft", id:"A".repeat(180), revision:3, excerpt:"<script>unsafe()</script>原文",
                    url:"javascript:alert(1)"};
            calls[2].resolve({ok:true,json:async()=>({answer:"1. Check [1]\\n2. Confirm [1]",
              sources:[evidence,evidence], warnings:[...Array.from({length:15},(_,i)=>i+" PDF coverage is partial."),
              "Embeddings unavailable."],retrieval:{path:"selection"}})})""")
        self.wait(lambda: self.js("document.querySelectorAll('.ref').length===2"), "cited answer")
        self.assertEqual(self.js("document.querySelectorAll('.sources details').length"), 1)
        self.assertFalse(self.js("document.body.innerText.includes('STALE')||!!document.querySelector('article img')"))
        self.assertTrue(self.js("document.querySelector('.coverage summary').textContent.includes('15')"))
        self.assertTrue(self.js("document.querySelector('.notice').innerText.includes('Embeddings')"))
        self.assertIn("Unapproved draft", self.js("document.querySelector('.badge').textContent"))
        self.click(".ref")
        self.assertTrue(self.js("document.querySelector('.sources details').open"))
        self.assertFalse(self.js("!!document.querySelector('details a')"))
        self.assertIn("原文", self.js("document.querySelector('blockquote').textContent"))
        self.click(".actions button")
        self.assertNotIn("[1]", self.js("window.copied"))
        self.click(".actions button:last-child")
        self.assertIn("Revision 3", self.js("window.copied"))
        for width in (1280, 768, 320):
            self.cdp("Emulation.setDeviceMetricsOverride", width=width, height=680, deviceScaleFactor=1, mobile=False)
            self.assertTrue(self.js("""[document.documentElement, document.querySelector('main')].every(
                el=>el.scrollWidth<=el.clientWidth+1) && document.querySelector('textarea').getBoundingClientRect().bottom<=innerHeight"""))
        self.js("document.querySelector('select').value='zh-CN';document.querySelector('select').onchange()")
        self.assertEqual(self.js("document.documentElement.lang"), "zh-CN")
        self.input("textarea", "检查电源")
        self.js("document.querySelector('textarea').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true}))")
        self.assertEqual(self.js("calls.length"), 4)
        self.js("window.dispatchEvent(new Event('pagehide'))")
        self.assertTrue(self.js("calls[3].opts.signal.aborted && !document.querySelector('section')"))

    def test_reader_controls_reject_delayed_and_mixed_responses(self):
        path = self.repo.article_path("FIELD-000001", "en-US")
        meta, body = load_article(path)
        save_article(path, dict(meta, title="Fixture <b>tag</b>"), body)
        self.enterContext(patch.dict(os.environ, KBFORGE_CHAT_COLLECTION=str(self.repo.root),
                                     KNOWLEDGE_REVIEW_KEY="r"*40, KBFORGE_CHAT_READER="1"))
        self.workspace("/article?id=FIELD-000001&language=en-US", "!!document.querySelector('#ask-article')?.onclick")
        self.click("#ask-article")
        self.assertTrue(self.js("document.activeElement.matches('#article-reader textarea')"))
        self.assertFalse(self.js("!!document.querySelector('#article-reader h2 b')"))
        # Hold browser replies even after AbortController signals a disconnect.
        self.js("""window.calls = [];
            window.fetch = (url, opts) => new Promise(resolve => calls.push({url, resolve, opts}));
            Object.defineProperty(navigator, 'clipboard', {value:{writeText: async value => window.copied=value}});
            window.edition = {id:'FIELD-000001',language:'en-US',revision:1,status:'published'};
            window.release = (i, text, version=1) => calls[i].resolve({ok:true,status:200,json:async()=>({
                version,edition,classification:'documentary',notice:'',
                claims:[{source:1,kind:'quotation',prefix:'  2. ',text}],
                sources:[{...edition,title:'<script>',excerpt:text,url:'/article?id=FIELD-000001&language=en-US'}]})});
            window.tick = null;
            window.setInterval = callback => {window.tick=callback; return 1};
            window.now = 0;
            Object.defineProperty(performance, 'now', {value:() => window.now});""")
        field = "#article-reader textarea"
        self.input(field, "Which port?")
        self.js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true}))")
        self.assertTrue(self.js("calls.length===1 && calls[0].url==='/chat/reader' && calls[0].opts.body.has('locator')"))
        self.js("window.now=62000; tick()")
        self.assertIn("62 s", self.js("document.querySelector('#article-reader').innerText"))
        self.click("#reader-cancel")
        self.assertTrue(self.js("calls[0].opts.signal.aborted"))
        self.click("#reader-retry")
        self.js("release(0,'STALE'); release(1,'Inspect [1] and [34]. <img src=x>')")
        self.wait(lambda: self.js("!!document.querySelector('.reader-log details')"), "fresh reply")
        self.assertFalse(self.js("document.body.innerText.includes('STALE') || !!document.querySelector('.reader-log img')"))
        self.assertEqual(self.js("document.querySelectorAll('.reader-log summary').length"), 1)
        self.click(".reader-log .reader-row button")
        self.assertIn("  2. Inspect [1] and [34].", self.js("window.copied"))
        self.click(".reader-log .reader-row button:last-child")
        self.assertIn("Revision 1", self.js("window.copied"))
        self.assertIn("Inspect [1] and [34].", self.js("window.copied"))
        submit = "#article-reader button[type=submit]"
        self.input(field, "And next?")
        self.click(submit)
        self.assertEqual(self.js("JSON.parse(calls[2].opts.body.get('history'))"), ["Which port?"])
        self.js("""const choice = document.querySelector('#article-reader select');
            choice.selectedIndex = 1; choice.onchange(); release(2,'STALE')""")
        self.assertTrue(self.js("calls[2].opts.signal.aborted && !document.querySelector('.reader-log section')"))
        self.input(field, "What about this section?")
        self.click(submit)
        self.assertTrue(self.js("!!calls[3].opts.body.get('section') && calls[3].opts.body.get('history')==='[]'"))
        self.click("#reader-clear")
        self.js("release(3,'STALE')")
        self.assertTrue(self.js("calls[3].opts.signal.aborted && document.querySelector('#article-reader').hidden"))
        self.click("#ask-article")
        self.input(field, "What is the purpose?")
        self.click(submit)
        self.js("""calls[4].resolve({ok:true,status:200,json:async()=>({
            version:1,edition,classification:'explanation',notice:'Check the original.',
            claims:[{source:1,kind:'generated',text:'Explanation.'},{source:1,kind:'quotation',text:'Original.'}],
            sources:[{...edition,title:'Title',excerpt:'Original.',url:'/article?id=FIELD-000001&language=en-US'}]})})""")
        self.wait(lambda: self.js("!!document.querySelector('.reader-log .generated')"), "explanation")
        self.assertEqual(self.js("Array.from(document.querySelectorAll('.reader-kind'), n=>n.textContent)"),
                         ["Generated explanation", "From the article"])
        self.input(field, "Mixed versions?")
        self.click(submit)
        self.js("release(5,'STALE',2)")
        self.wait(lambda: self.js("!!document.querySelector('#article-reader [role=alert]')"), "version rejection")
        self.assertNotIn("STALE", self.js("document.body.innerText"))
        self.assertEqual(self.js("calls.length"), 6)

    def test_reader_english_chinese_and_reauthorization_over_http(self):
        from http.server import ThreadingHTTPServer
        from threading import Event
        from local_knowledge import Engine
        from local_knowledge.__main__ import Handler as Service
        from test_network import running
        from tools.reader_cases import install
        from tools.reader_trial import Imprecise

        self.repo = install(self.root / "reading")
        service = self.enterContext(running(ThreadingHTTPServer(("127.0.0.1", 0), Service)))
        service.keys = {"published": "p"*40, "review": "r"*40}
        provider = Imprecise()
        service.engine = Engine(provider)
        self.enterContext(patch.dict(os.environ, KBFORGE_CHAT_COLLECTION=str(self.repo.root),
                                     KNOWLEDGE_REVIEW_KEY=service.keys["review"], KBFORGE_CHAT_DRAFTS="1",
                                     KNOWLEDGE_READER="1", KNOWLEDGE_PORT=str(service.server_port),
                                     KBFORGE_CHAT_READER="1"))
        field = "#article-reader textarea"
        submit = "#article-reader button[type=submit]"
        ready = "!!document.querySelector('#ask-article')?.onclick"
        url = "/article?id=FIELD-001&language=en-US"

        def size(width, height):
            self.cdp("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)

        def fits():
            self.assertTrue(self.js("""[document.documentElement, document.querySelector('#article-reader'),
                document.querySelector('.reader-log')].every(el => el.scrollWidth<=el.clientWidth+1)"""))

        def ask(question, count=1):
            self.input(field, question)
            self.click(submit)
            self.wait(lambda: self.js(f"document.querySelectorAll('.reader-log section').length==={count}"),
                      "response over workspace/service HTTP", timeout=40)

        size(1360, 940)
        self.workspace(url, ready)
        self.assertIn("trigger events", self.js("document.querySelector('article').innerText"))
        self.click("#ask-article")
        self.click("#article-reader header button")
        self.assertTrue(self.js("document.activeElement.matches('article.publication')"))
        self.assertEqual(provider.calls, 0)
        self.click("#ask-article")
        ask("What does the control lead do?")
        self.assertIn("trigger events", self.js("document.querySelector('.reader-log').innerText"))
        self.assertEqual(provider.calls, 1)
        self.click(".reader-log summary")
        self.assertIn("workstation", self.js("document.querySelector('.reader-log blockquote').innerText"))
        self.wait(lambda: self.js("document.querySelector('#article-reader').innerText.includes('Answer visible')"),
                  "visible answer timing")
        self.js("window.scrollTo(0,0)")
        fits()
        self.capture_artifact("reader-desktop")
        self.click(".reader-log details a")
        self.assertTrue(self.js("!!document.activeElement.closest('article.publication')"))
        ask("Which lead sends trigger events?", 2)
        self.assertIn("control lead", self.js("document.querySelector('.reader-log section:last-child').innerText"))
        size(768, 1024)
        self.js("window.scrollTo(0,0)")
        fits()
        self.capture_artifact("reader-tablet")
        self.click("#reader-clear")
        self.assertFalse(self.js("!!document.querySelector('.reader-log section')"))
        self.click("#ask-article")
        self.click("#article-reader a[href='/catalog']")
        self.wait(lambda: self.js("location.pathname==='/catalog'"), "catalog for source change")
        self.workspace("/article?id=FIELD-014&language=en-US", ready)
        self.click("#ask-article")
        ask("Smoke from Cinder FX-8 twice in 20 seconds. How do I record a tile?")
        self.assertIn("Kiln response card", self.js("document.querySelector('.reader-log').innerText"))
        self.assertNotIn("Save the tile", self.js("document.querySelector('.reader-log').innerText"))
        self.assertIn("FIELD-013", self.js("document.querySelector('.reader-log details a').href"))
        self.assertIn("FIELD-014", self.js("document.querySelector('#article-reader header').innerText"))
        for count in range(2, 7):
            ask("How do I record a tile?", count)
            latest = self.js("document.querySelector('.reader-log section:last-child').innerText")
            self.assertIn("Safety stop", latest)
            self.assertNotIn("Save the tile", latest)
        ask("The smoke is gone. How do I record a tile?", 7)
        self.assertIn("Save the tile", self.js("document.querySelector('.reader-log section:last-child').innerText"))
        self.workspace("/article?id=FIELD-022&language=en-US", ready)
        self.click("#ask-article")
        self.js("""const choice = document.querySelector('#article-reader select');
            choice.value='Issue a duplicate'; choice.onchange()""")
        ask("How do I issue a duplicate slip?")
        response = self.js("document.querySelector('.reader-log').innerText")
        self.assertIn("Choose Duplicate", response)
        self.assertNotIn("Batch 0001", response)
        self.click('.reader-log details:has(a[href$="#issue-a-duplicate"]) summary')
        self.click('.reader-log details a[href$="#issue-a-duplicate"]')
        self.assertEqual(self.js("document.activeElement.textContent"), "Issue a duplicate")
        self.repo.config["workspace"] = {"background": "#142026", "accent": "#72d8cb"}
        write_json(self.repo.root / "kbforge.yaml", self.repo.config)
        size(390, 844)
        self.workspace("/article?id=FIELD-003&language=zh-CN", ready)
        self.assertEqual(self.js("document.querySelector('#ask-article').innerText"), "向本文提问")
        self.click("#ask-article")
        ask("如何校准双耳记录仪？")
        self.assertIn("拔出测试片", self.js("document.querySelector('.reader-log').innerText"))
        self.assertEqual(self.js("getComputedStyle(document.querySelector('#article-reader')).colorScheme"), "dark")
        self.js("document.querySelector('#article-reader').scrollIntoView()")
        fits()
        self.capture_artifact("reader-phone")
        size(320, 650)
        fits()
        self.assertFalse(self.js("document.querySelector('.reader-more').hidden"))
        self.click(".reader-more")
        self.wait(lambda: self.js("document.querySelector('.reader-log').scrollTop>0"), "procedure continuation")
        self.click("#article-reader a[href='/chat']")
        self.wait(lambda: self.js("location.pathname==='/chat' && !!document.querySelector('#conversation')"), "Chat")
        self.assertFalse(self.js("!!document.querySelector('#article-reader')"))

        # Refresh yields a new, empty conversation. A subsequent edit rejects the old locator.
        self.workspace(url, ready)
        self.click("#ask-article")
        ask("What does the control lead do?")
        self.cdp("Page.reload")
        self.wait(lambda: self.js(f"{ready} && document.querySelector('#article-reader').hidden"), "article refresh")
        self.click("#ask-article")
        self.assertFalse(self.js("!!document.querySelector('.reader-log section')"))
        path = self.repo.article_path("FIELD-001", "en-US")
        meta, body = load_article(path)
        save_article(path, dict(meta, revision=2), body)
        self.input(field, "What does the control lead do?")
        self.click(submit)
        self.wait(lambda: self.js("!!document.querySelector('#article-reader [role=alert]')"), "stale locator")
        self.assertFalse(self.js("!!document.querySelector('.reader-log section')"))

        # Revoke draft eligibility while the local writer is running.
        draft = "/article?id=FIELD-021&language=en-US"
        self.workspace(draft, ready)
        self.click("#ask-article")
        self.assertIn("Unapproved draft", self.js("document.querySelector('.reader-badge').innerText"))
        entered, release = Event(), Event()
        original_read = provider.read

        def delayed(data):
            entered.set()
            release.wait(15)
            return original_read(data)

        with patch.object(provider, "read", delayed):
            self.input(field, "How often is the heartbeat sent?")
            self.click(submit)
            try:
                self.assertTrue(entered.wait(30))
                os.environ["KBFORGE_CHAT_DRAFTS"] = "0"
            finally:
                release.set()
            self.wait(lambda: self.js("!!document.querySelector('#article-reader [role=alert]')"), "access revoked")
            self.assertFalse(self.js("!!document.querySelector('.reader-log section')"))
        self.workspace(draft, "!document.querySelector('#ask-article')")
        os.environ["KBFORGE_CHAT_READER"] = "0"
        self.workspace(url, "!document.querySelector('#ask-article')")
        self.assertIn("workstation", self.js("document.querySelector('article').innerText"))

    def test_original_pdf_viewer_zoom_pan_and_download(self):
        from kbforge.pdf import pdf_available
        from test_source_catalog import vector_pdf

        if not pdf_available() or not shutil.which("pdftoppm") or not shutil.which("pdfinfo"):
            self.skipTest("Install the PDF libraries and Poppler for the original page viewer.")
        self.repo.config["templates"]["drawing"] = {"label": "Fictional drawing", "sections": [],
                                                     "presentation": "original-pdf"}
        path = self.repo.article_path("FIELD-000001", "zh-CN")
        metadata, _ = load_article(path)
        original = vector_pdf()
        (path.parent / "assets" / "original.pdf").write_bytes(original)
        save_article(path, {**metadata, "type": "drawing", "original_pdf": "original.pdf", "cover_note": "虚构说明"},
                     "This is a fictional reference.")
        self.workspace("/article?id=FIELD-000001&language=zh-CN", "!!document.querySelector('.drawing-tools')")
        self.assertEqual(self.js("""document.querySelector('[aria-label="Article actions"] a[href*="download=1"]').textContent"""),
                         "Original PDF")
        self.assertFalse(self.js("!!document.querySelector('.original-document a[href^=\"/pdf\"]')"))
        self.click(".drawing-tools button:nth-child(3)")
        self.assertGreater(self.js("document.querySelector('.drawing-viewport').scrollWidth"),
                           self.js("document.querySelector('.drawing-viewport').clientWidth"))
        self.click(".drawing-tools button:nth-child(4)")
        x, y = self.js("""(() => { const v = document.querySelector('.drawing-viewport');
        v.scrollIntoView({block:'center'}); const r = v.getBoundingClientRect();
        return [Math.round(r.left + r.width / 2), Math.round((Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2)]; })()""")
        self.cdp("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        self.cdp("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", buttons=1, clickCount=1)
        self.cdp("Input.dispatchMouseEvent", type="mouseMoved", x=x - 100, y=y, buttons=1)
        self.cdp("Input.dispatchMouseEvent", type="mouseReleased", x=x - 100, y=y, button="left", clickCount=1)
        self.wait(lambda: self.js("document.querySelector('.drawing-viewport').scrollLeft > 0"), "drawing drag")
        self.click(".drawing-tools button:first-child")
        self.assertEqual(self.js("document.querySelector('.drawing-viewport').scrollLeft"), 0)
        self.js("""document.querySelector('.drawing-viewport').dispatchEvent(new KeyboardEvent('keydown', {key:'+'}))""")
        self.assertEqual(self.js("document.querySelector('.drawing-viewport img').style.width"), "125%")
        self.workspace("/publish?id=FIELD-000001&language=zh-CN",
                       """document.querySelector('.toolbar a[href*="download=1"]')?.textContent === 'Original PDF'""")
        self.assertFalse(self.js("!!document.querySelector('.original-document a[href^=\"/pdf\"]')"))
        with urlopen(self.base + "/pdf?id=FIELD-000001&language=zh-CN&download=1", timeout=10) as stream:
            self.assertTrue(stream.headers["Content-Disposition"].startswith("attachment"))
            self.assertEqual(stream.read(), original)

    def input(self, selector, value):
        self.js(f"""(() => {{
            const field = document.querySelector({json.dumps(selector)});
            field.focus();
            field.value = {json.dumps(value)};
            field.dispatchEvent(new Event('input', {{bubbles:true}}));
        }})()""")

    def save(self):
        self.click("#editor-save")
        self.wait(lambda: self.js("location.pathname === '/article' && !!document.querySelector('.publication')"),
                  "the saved article")

    def create(self, title, language, *, translation=""):
        self.workspace("/create", "!!document.querySelector('#field-related-input')")
        self.input("input[name=title]", title)
        self.input("#field-owner-input", "Fictional documentation team")
        self.js(f"""document.querySelector('select[name=type]').value = 'procedure';
            document.querySelector('select[name=language]').value = {json.dumps(language)};
            document.querySelector('select[name=translation]').value = {json.dumps(translation)};""")

    def test_revision_preview_related_chips_and_translation(self):
        editor = "/edit?id=FIELD-000005&language=en-US"
        article = self.repo.article_path("FIELD-000005", "en-US")
        self.create("Check an example display", "en-US")
        self.js("document.querySelector('.create-card details').open = true")
        self.input("#field-related-input", "loaner cable")
        self.assertIn("FIELD-000002", self.js("document.querySelector('#field-related-suggestions').textContent"))
        self.click("#field-related-suggestions [role=option]")
        self.input("#field-related-input", "FIELD-000001,")
        self.click(".create-actions button")
        self.wait(lambda: self.js("location.pathname === '/edit' && !!document.querySelector('#article-editor')"),
                  "the new editor")
        original = article.read_bytes()
        self.assertEqual(load_article(article)[0]["related"], ["FIELD-000002", "FIELD-000001"])
        self.save()
        self.assertEqual(article.read_bytes(), original)

        self.create("示例显示屏", "zh-CN")
        self.assertFalse(self.js("Array.from(document.querySelector('select[name=translation]').options).some(option => option.value === 'FIELD-000005/en-US')"))
        self.workspace(editor, "!!document.querySelector('#editor-modes:not([hidden])')")
        assets = article.parent / "assets"
        shutil.copyfile(EXAMPLE / "articles/FIELD-000001/assets/input-selector.png", assets / "input.png")
        markdown = (
            "## Purpose\n\nFictional display check.\n\n## Steps\n\n"
            "![Example](assets/input.png){width=60%}\n\n"
            "| Check | Result |\n|---|---|\n| Power | On |\n\n"
            "[Start](#purpose) and [More](../FIELD-000002/en-US.md).\n"
        )
        self.assertTrue(self.js("!document.querySelector('#markdown-guide').open"))
        self.click("#markdown-guide summary")
        self.assertIn("## Steps", self.js("document.querySelector('#markdown-guide code').textContent"))
        self.input("#article-markdown", markdown)
        self.click('[data-mode="preview"]')
        self.wait(lambda: self.js("!!document.querySelector('#editor-preview-content article table')"), "branded preview")
        self.assertTrue(self.js("""(() => {
            const preview = document.querySelector('#editor-preview-content article.publication');
            const image = preview.querySelector('img[alt=Example]');
            return preview.querySelector('h1').textContent === 'Check an example display'
                && image.src.startsWith('data:image/png') && image.style.width === '60%'
                && !!preview.querySelector('a[href="#preview-purpose"]')
                && !!preview.querySelector('a[href*="id=FIELD-000002"][target="_blank"]');
        })()"""))
        self.assertEqual(article.read_bytes(), original)
        self.click('[data-mode="split"]')
        self.click('[data-mode="write"]')
        self.assertTrue(self.js("document.querySelector('#markdown-guide').open"))
        self.assertEqual(self.js("document.querySelector('#article-markdown').value"), markdown)
        self.save()
        metadata, _ = load_article(article)
        self.assertEqual(metadata["revision"], 1)
        self.assertNotIn(INITIAL_BODY, metadata)

        authored = article.read_bytes()
        self.workspace(editor, "!!document.querySelector('#field-related-input')")
        self.assertEqual(json.loads(self.js("document.querySelector('#field-related').value")),
                         ["FIELD-000002", "FIELD-000001"])
        self.save()
        self.assertEqual(article.read_bytes(), authored)

        translation = self.repo.article_path("FIELD-000005", "zh-CN")
        self.create("示例显示屏", "zh-CN", translation="FIELD-000005/en-US")
        self.click(".create-actions button")
        self.wait(lambda: self.js("location.search.includes('language=zh-CN') && !!document.querySelector('#article-markdown')"),
                  "the translation editor")
        self.input("#article-markdown", "## Purpose\n\n检查显示屏。\n\n## Steps\n\n确认电源。\n")
        self.save()
        self.assertEqual(load_article(translation)[0]["revision"], 1)
        self.assertEqual(load_article(translation)[0]["source_revision"], 1)

        self.workspace(editor, "!!document.querySelector('#field-related-input')")
        self.js("document.querySelector('#field-related').closest('details').open = true")
        self.click('#field-related + noscript + .classification-control [aria-label="Remove FIELD-000002"]')
        self.save()
        self.assertEqual(load_article(article)[0]["revision"], 2)
        self.assertEqual(load_article(article)[0]["related"], ["FIELD-000001"])
        self.assertEqual(load_article(translation)[0]["source_revision"], 1)
        self.assertTrue(any("Translation is outdated" in message
                            for _, _, message in self.repo.validate(only_id="FIELD-000005")))

    @unittest.skipUnless(DIAGRAMS_AVAILABLE, "Install the pinned local diagram dependencies and Chrome.")
    def test_insert_preview_and_save_mermaid_and_uploaded_svg(self):
        query = "?id=FIELD-000001&language=en-US"
        article = self.repo.article_path("FIELD-000001", "en-US")
        original = article.read_bytes()
        self.workspace("/edit" + query, "!!document.querySelector('#editor-modes:not([hidden])')")
        self.input("#article-markdown", "## Symptoms")
        self.js("const field = document.querySelector('#article-markdown'); field.selectionStart = field.selectionEnd = field.value.length;")
        self.click('[data-format="mermaid"]')
        self.assertIn("flowchart TD", self.js("document.querySelector('#article-markdown').value"))
        self.js("field.selectionStart = field.selectionEnd = field.value.length;")
        source = (FIXTURES / "cabinet.svg").read_bytes()
        encoded = base64.b64encode(source).decode("ascii")
        self.js(f"""(() => {{
            const bytes = Uint8Array.from(atob({json.dumps(encoded)}), char => char.charCodeAt(0));
            const data = new DataTransfer();
            data.items.add(new File([bytes], 'Cabinet.svg', {{type:'image/svg+xml'}}));
            field.dispatchEvent(new DragEvent('drop', {{dataTransfer:data, bubbles:true, cancelable:true}}));
        }})()""")
        self.input("#image-queue input", "Fictional cabinet routes")
        self.input('#image-upload input[name="width"]', "70%")
        self.click('#image-upload button[type="submit"]')
        self.wait(lambda: self.js("field.value.includes('assets/cabinet.svg')"), "the uploaded SVG reference")
        self.assertEqual((article.parent / "assets/cabinet.svg").read_bytes(), source)
        self.assertEqual(article.read_bytes(), original)
        # Let the renderer report its own queue or process failure before the browser deadline.
        preview_deadline = RENDER_QUEUE_TIMEOUT + RENDER_PROCESS_TIMEOUT + 5
        for mode in ("split", "preview"):
            self.record("preview.submit", mode=mode)
            self.click(f'[data-mode="{mode}"]')
            self.wait_for_browser_result("""(() => {
                const panel = document.querySelector('#editor-preview-content');
                const status = document.querySelector('#editor-preview-status').textContent;
                const images = [...panel.querySelectorAll('img[src^="data:image/svg+xml"]')];
                const loaded = images.filter(image => image.complete && image.naturalWidth > 0).length;
                return {ready: !status && images.length === 2 && loaded === 2,
                    failed: status.includes('You can continue editing.') || (!status && panel.textContent.includes('Mermaid diagram:')),
                    rendering: status.startsWith('Rendering'), images: images.length, loaded};
            })()""", f"preview.{mode}", timeout=preview_deadline)
        self.assertTrue(self.js("""(() => {
            const svg = document.querySelector('#editor-preview-content img[alt="Fictional cabinet routes"]');
            const {width,height} = svg.getBoundingClientRect();
            return Math.abs(width / height - 2) < 0.02 && parseFloat(svg.style.width) === 70;
        })()"""))
        self.save()
        self.assertEqual(self.js("""document.querySelectorAll('article.publication img[src^="data:image/svg+xml"]').length"""), 2)
        self.assertIn("flowchart TD", load_article(article)[1])


    def test_import_preview_confirmation_and_trash_recovery(self):
        from test_import_lifecycle import markdown

        source = self.root / "optical-counter.md"
        source.write_bytes(markdown())
        reservations = self.repo.reservations()
        self.workspace("/import", "!!document.querySelector('#import-file')")
        self.cdp("DOM.enable")
        document = self.cdp("DOM.getDocument")["root"]["nodeId"]
        node = self.cdp("DOM.querySelector", nodeId=document, selector="#import-file")["nodeId"]
        self.cdp("DOM.setFileInputFiles", files=[str(source)], nodeId=node)
        self.click("form[data-import-upload] button")
        self.wait(lambda: self.js("document.readyState === 'complete' && document.title.startsWith('Preview import') && !!document.querySelector('.publication')"),
                  "the rendered import preview")
        self.assertEqual(self.repo.reservations(), reservations)
        self.assertIn("fictional optical counter", self.js("document.querySelector('.publication').textContent"))
        self.input("[name=title_0]", "Verify the sample counter")
        self.click("button[form=import-settings]:not([name])")
        self.wait(lambda: self.js("document.querySelector('.publication')?.textContent.includes('Verify the sample counter')"),
                  "the corrected import preview")
        self.assertEqual(self.repo.reservations(), reservations)
        self.click("input[name=confirm]")
        self.click("input[name=confirm] + button, form:has(input[name=confirm]) button")
        self.wait(lambda: self.js("location.pathname === '/article' && location.search.includes('FIELD-000005')"),
                  "the confirmed new article")
        path = self.repo.article_path("FIELD-000005", "en-US")
        original = path.read_bytes()
        self.workspace("/manage?id=FIELD-000005&action=trash", "!!document.querySelector('[name=confirm]')")
        self.click("[name=confirm]")
        self.click("form[action='/manage'] button")
        self.wait(lambda: self.js("location.pathname === '/trash' && document.body?.textContent.includes('FIELD-000005')"),
                  "the trash entry")
        self.assertFalse(path.exists())
        self.click("a[href*='action=restore']")
        self.wait(lambda: self.js("location.search.includes('action=restore') && !!document.querySelector('[name=confirm]')"),
                  "the restore confirmation")
        self.click("[name=confirm]")
        self.click("form[action='/manage'] button")
        self.wait(lambda: self.js("location.pathname === '/article'"), "the restored article")
        self.assertEqual(path.read_bytes(), original)
        self.assertIn("FIELD-000005", self.repo.reservations())

    def test_markdown_revision_proposal_round_trip(self):
        from zipfile import ZipFile

        downloads = self.root / "downloads"
        downloads.mkdir()
        self.cdp("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(downloads))
        article_id = "FIELD-000001"
        article = self.repo.article_path(article_id, "en-US")
        original = article.read_bytes()
        self.workspace("/catalog", "!!document.querySelector('#bulk-selection')")
        self.click(f'.catalog-select[value="{article_id}/en-US"]')
        self.click('#bulk-selection button[formaction="/revision-proposals/export"]')
        export = self.wait(lambda: next(downloads.glob("revision-proposals-*.zip"), None), "the Markdown export")
        revised = self.root / "proposed.zip"
        markdown = f"markdown/{article_id}/en-US.md"
        folder = export.stem + "/"
        with ZipFile(export) as source, ZipFile(revised, "w") as target:
            self.assertEqual(set(source.namelist()), {"manifest.json", markdown})
            target.writestr(folder, b"")
            target.writestr(folder + "manifest.json", source.read("manifest.json"))
            target.writestr(folder + markdown, original + b"\nBrowser-reviewed fictional guidance.\n")
        self.workspace("/revision-proposals", "document.body?.textContent.includes('Awaiting ZIP')")
        self.click('.history-timeline a[href*="batch="]')
        # The file input can appear before the deferred upload handler.
        # Submitting then navigates away without encoding the ZIP.
        self.wait(lambda: self.js("document.readyState === 'complete' && location.search.includes('batch=') && "
                                  "!!document.querySelector('#proposal-zip')"), "the saved export batch")
        self.cdp("DOM.enable")
        document = self.cdp("DOM.getDocument")["root"]["nodeId"]
        field = self.cdp("DOM.querySelector", nodeId=document, selector="#proposal-zip")["nodeId"]
        self.cdp("DOM.setFileInputFiles", nodeId=field, files=[str(revised)])
        self.wait(lambda: self.js("document.querySelector('#proposal-zip').files[0]?.size") == revised.stat().st_size,
                  "the edited ZIP selection")
        self.click("form[data-import-upload] button")

        def staged():
            error = self.js("document.querySelector('[role=alert]')?.textContent")
            self.assertFalse(error, error)
            return self.js("document.body?.textContent.includes('Pending review')")
        self.wait(staged, "the staged proposal")
        self.click('.history-timeline a[href*="article="]')
        self.wait(lambda: self.js("document.querySelector('.proposal-diff')?.textContent.includes('Browser-reviewed fictional guidance')"),
                  "the Markdown diff")
        self.capture_artifact("revision-proposal-diff")
        self.click('button[value="approved"]')
        self.wait(lambda: self.js("document.querySelector('[role=status]')?.textContent === 'Approved'"), "the saved decision")
        self.assertEqual(self.js("document.querySelector('button[value=pending]').textContent"), "Mark as pending review")
        self.click('button[value="pending"]')
        self.wait(lambda: self.js("location.search.includes('article=FIELD-000001') && "
                                  "document.querySelector('[role=status]')?.textContent === 'Pending review'"),
                  "the pending decision on the article review page")
        self.click('button[value="approved"]')
        self.wait(lambda: self.js("document.querySelector('[role=status]')?.textContent === 'Approved'"), "the renewed approval")
        self.assertEqual(article.read_bytes(), original)
        self.click('a[href*="batch="]:not([href*="article="])')
        self.wait(lambda: self.js("document.body?.textContent.includes('Apply 1 approved article')"), "the approved batch")
        self.click('form:has(input[name=action][value="apply"]) button')
        self.wait(lambda: self.js("document.querySelector('.history-timeline .status-chip')?.textContent === 'Applied'"),
                  "the applied revision")
        for width in (420, 1440):
            with self.subTest(width=width):
                self.cdp("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
                left = self.js("""['.workspace-title', 'main h1', '.workspace-footer span']
                    .map(selector => document.querySelector(selector).getBoundingClientRect().left)""")
                self.assertLess(max(left) - min(left), 1, f"Expected aligned left edges, got {left}")
                self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.capture_artifact("revision-proposal-applied")
        self.assertIn("Browser-reviewed fictional guidance", load_article(article)[1])

    def test_import_workspace_refuses_an_intervening_edit(self):
        article_id = "FIELD-000001"
        article = self.repo.article_path(article_id, "en-US")
        original = article.read_bytes()
        package = self.root / "en-US.md"
        package.write_bytes(original + b"\nUpdate from imported Markdown.\n")
        self.workspace("/import", "!!document.querySelector('#import-file')")
        self.cdp("DOM.enable")
        document = self.cdp("DOM.getDocument")["root"]["nodeId"]
        node = self.cdp("DOM.querySelector", nodeId=document, selector="#import-file")["nodeId"]
        self.cdp("DOM.setFileInputFiles", files=[str(package)], nodeId=node)
        self.click("form[data-import-upload] button")
        self.wait(lambda: self.js("document.readyState === 'complete' && document.title.startsWith('Preview import')"), "the selected package")
        self.input("select[name=mode]", "update")
        self.input("select[name=update_target]", article_id)
        self.click("button[form=import-settings]:not([name])")
        self.wait(lambda: self.js("!!document.querySelector('input[name=confirm]:enabled')"), "the update confirmation")
        intervening = original + b"\nEdit made after the preview.\n"
        article.write_bytes(intervening)
        self.click("input[name=confirm]")
        self.click("form:has(input[name=confirm]) button")
        self.wait(lambda: self.js("document.querySelector('[role=alert]')?.textContent.includes('The saved article or its assets changed after this preview was generated. No changes were applied.')"),
                  "the stale confirmation warning")
        self.assertEqual(article.read_bytes(), intervening)
        self.assertFalse(self.repo.path("history", "imports", article_id).exists())
        self.click("button[form=import-settings]:not([name])")
        self.wait(lambda: self.js("!!document.querySelector('input[name=confirm]:enabled')"), "a refreshed confirmation")
        self.click("input[name=confirm]")
        self.click("form:has(input[name=confirm]) button")
        self.wait(lambda: self.js("location.pathname === '/article'"), "the reviewed update")
        snapshot = self.repo.path("history", "imports", article_id)
        self.assertEqual([path.read_bytes() for path in snapshot.glob("*/en-US.md")], [intervening])
        self.assertIn(b"Update from imported Markdown.", article.read_bytes())

    def test_docx_batch_uses_the_import_interface_and_confirms_one_file(self):
        from kbforge.document_batches import DocumentBatch
        from test_docx_import import fictional_complex_docx, fictional_docx

        store = DocumentBatch(self.repo.root, self.root / "docx")
        self.enterContext(patch("kbforge.document_ui.open_batch", return_value=store))
        first = fictional_docx(self.root / "first.docx")
        second = fictional_complex_docx(self.root / "second.docx", nested=True, opaque=True)
        original = self.repo.reservations()
        self.workspace("/import", "!!document.querySelector('a[href=\"/import/documents\"]')")
        self.click('a[href="/import/documents"]')
        self.wait(lambda: self.js("document.readyState === 'complete' && !!document.querySelector('#document-files')"), "DOCX upload")
        field = self.cdp("Runtime.evaluate", expression="document.querySelector('#document-files')")["result"]["objectId"]
        self.cdp("DOM.setFileInputFiles", files=[str(first), str(second)], objectId=field)
        self.click("form[data-document-upload] button")
        self.wait(lambda: self.js("document.querySelectorAll('tbody tr').length === 2"), "two staged documents")
        self.click('form:has(input[value="start"]) button')
        self.wait(lambda: self.js("document.querySelectorAll('tbody a[href*=file]').length === 2"), "converted DOCX files", timeout=40)
        self.assertEqual(self.repo.reservations(), original)
        self.click('tbody a[href*="file"]')
        self.wait(lambda: self.js("document.readyState === 'complete' && !!document.querySelector('#field-owner_0-input')"),
                  "DOCX review with owner control")
        self.js("document.querySelectorAll('details:has(#import-body-0)').forEach(panel => panel.open = true)")
        self.input('[name="title_0"]', "Reviewed fictional station")
        self.input('#field-owner_0-input', "Fictional Lab")
        self.input('[name="type_0"]', "procedure")
        body = self.js("document.querySelector('#import-body-0').value")
        self.input('#import-body-0', body.replace('## Procedure', '## Steps'))
        self.click('button[form="import-settings"]:not([name])')
        self.wait(lambda: self.js("!!document.querySelector('#import-confirm')"), "saved DOCX review")
        self.assertTrue(self.js("!!document.querySelector('.publication img[alt=\"Fictional signal panel\"]')"))
        self.assertEqual(self.repo.reservations(), original)
        self.click('a.button[href="/import/documents"]')
        self.wait(lambda: self.js("!!Array.from(document.querySelectorAll('a')).find(a => a.textContent === 'Resume last review')"),
                  "saved review link")
        self.click('.actions a[href*="file"]')
        self.wait(lambda: self.js("document.querySelector('[name=title_0]')?.value === 'Reviewed fictional station' && "
                                  "!!document.querySelector('#import-confirm')"), "resumed edits")
        self.assertEqual(self.repo.reservations(), original)
        self.click('#import-confirm [name="confirm"]')
        self.click('#import-confirm button')
        self.wait(lambda: self.js("document.querySelector('tbody')?.textContent.includes('Applied to FIELD-000005')"), "one confirmed draft")
        saved = self.repo.article_path("FIELD-000005", "en-US")
        self.assertEqual(load_article(saved)[0]["title"], "Reviewed fictional station")
        self.assertIn("检查虚构光学状态台", load_article(saved)[1])
        self.assertEqual(len(list((saved.parent / "assets").glob("docx-*.png"))), 1)
        self.assertEqual(set(self.repo.reservations()) - set(original), {"FIELD-000005"})
        self.assertEqual(self.js("document.querySelectorAll('tbody a[href*=file]').length"), 1)
        self.assertIn("Table content missing", self.js("document.querySelector('tbody').textContent"))
        self.click('tbody a[href*="file"]')
        self.wait(lambda: self.js("document.readyState === 'complete' && !!document.querySelector('#field-owner_0-input')"),
                  "review for a DOCX with missing table content")
        self.assertIn("Some original table contents could not be recovered", self.js("document.querySelector('main').textContent"))
        self.assertIn("Nested valve reading", self.js("document.querySelector('#import-body-0').value"))
        self.js("document.querySelectorAll('details:has(#import-body-0)').forEach(panel => panel.open = true)")
        self.input('#field-owner_0-input', "Fictional Lab")
        self.input('[name="type_0"]', "procedure")
        body = self.js("document.querySelector('#import-body-0').value")
        self.input('#import-body-0', body.replace('## Procedure', '## Steps'))
        self.click('button[form="import-settings"]:not([name])')
        self.wait(lambda: self.js("document.querySelector('#docx-table-loss')?.required === true"),
                  "required table contents acknowledgment")
        self.assertEqual(set(self.repo.reservations()) - set(original), {"FIELD-000005"})

    def test_pdf_batch_review_flags_scan_ocr_before_confirmation(self):
        from kbforge.document_batches import DocumentBatch
        from test_pdf_import import OCR_TOOLS, PDF_TOOLS, fictional_pdf, pdf_available

        if not (PDF_TOOLS and OCR_TOOLS and pdf_available()):
            self.skipTest("PDF batch review requires local Poppler and Tesseract and the fixture dependencies.")
        store = DocumentBatch(self.repo.root, self.root / "pdf")
        self.enterContext(patch("kbforge.document_ui.open_batch", return_value=store))
        source = self.root / "fictional scan.pdf"
        source.write_bytes(fictional_pdf(scanned=True))
        original = self.repo.reservations()
        self.workspace("/import", "!!document.querySelector('a[href=\"/import/documents\"]')")
        self.click('a[href="/import/documents"]')
        self.wait(lambda: self.js("document.readyState === 'complete' && !!document.querySelector('#document-files')"),
                  "document upload")
        field = self.cdp("Runtime.evaluate", expression="document.querySelector('#document-files')")["result"]["objectId"]
        self.cdp("DOM.setFileInputFiles", files=[str(source)], objectId=field)
        self.click("form[data-document-upload] button")
        self.wait(lambda: self.js("document.readyState === 'complete' && !!document.querySelector('#document-ocr')"),
                  "optional OCR controls for a queued PDF")
        self.assertEqual(self.js("document.querySelector('#document-ocr').value"), "")
        self.input("#document-ocr", "eng")
        self.click("#document-conversion button")
        self.wait(lambda: self.js("document.querySelector('tbody')?.textContent.includes('Check PDF conversion')"),
                  "a flagged OCR proposal", timeout=40)
        self.click('tbody a[href*="file"]')
        self.wait(lambda: self.js("document.readyState === 'complete' && !!document.querySelector('#field-owner_0-input')"),
                  "PDF proposal review")
        self.assertIn("Local OCR (English)", self.js("document.querySelector('main').textContent"))
        self.assertEqual(self.repo.reservations(), original)
        self.js("document.querySelectorAll('details:has(#import-body-0)').forEach(panel => panel.open = true)")
        self.input("#field-owner_0-input", "Fictional Lab")
        self.input('[name="type_0"]', "procedure")
        body = self.js("document.querySelector('#import-body-0').value")
        self.assertIn("FICTIONAL SCANNED RELAY LABEL", body)
        self.input("#import-body-0", "## Purpose\n\nCheck the fictional relay.\n\n## Steps\n\n" + body)
        self.click('button[form="import-settings"]:not([name])')
        self.wait(lambda: self.js("document.querySelector('#pdf-text-loss')?.required === true"),
                  "required PDF conversion acknowledgment")
        self.assertEqual(self.repo.reservations(), original)
        self.click("#pdf-text-loss")
        self.click('#import-confirm [name="confirm"]')
        self.click("#import-confirm button")
        self.wait(lambda: self.js("document.querySelector('tbody')?.textContent.includes('Applied to FIELD-000005')"),
                  "an explicitly confirmed OCR draft")
        self.assertEqual(set(self.repo.reservations()) - set(original), {"FIELD-000005"})

    def test_update_preflight_warns_and_requires_confirmation(self):
        proposal = StableUpdate("a" * 40, "b" * 40, "v1.2.0", ("requirements-import.txt",), True)
        self.workspace("/settings", "!!document.querySelector('#updates-link')")
        self.js("localStorage.setItem('kbforge:draft:v1:fixture', '{}')")
        self.click("#updates-link")
        self.wait(lambda: self.js("location.pathname === '/updates' && document.querySelector('[data-update-drafts]')?.hidden === false"),
                  "the browser recovery warning")
        with patch("kbforge.app.stable_update", return_value=proposal), patch(
            "kbforge.app.update_checkout", return_value=("a" * 12, "b" * 12)
        ) as install:
            self.click("button[value=check]")
            self.wait(lambda: self.js("!!document.querySelector('input[name=confirm]')"), "the update preflight")
            self.assertIn("requirements-import.txt", self.js("document.querySelector('main').textContent"))
            self.assertIn("standards", self.js("document.querySelector('main').textContent"))
            self.click("button[value=install]")
            install.assert_not_called()
            self.click("input[name=confirm]")
            self.click("button[value=install]")
            self.wait(lambda: self.js("document.querySelector('main h1')?.textContent === 'Update installed'"),
                      "the manual restart guidance")
            install.assert_called_once_with(expected=proposal.target)
        self.assertTrue(self.js("!!document.querySelector('main a[href=\"/catalog\"]')"))


    def test_destructive_actions_and_checkboxes_keep_their_labels(self):
        self.cdp("Emulation.setDeviceMetricsOverride", width=390, height=850, deviceScaleFactor=1, mobile=False)
        self.workspace("/article?id=FIELD-000001&language=en-US", "!!document.querySelector('.toolbar .action-menu')")
        self.assertLessEqual(*self.js("[document.documentElement.scrollWidth, document.documentElement.clientWidth]"))
        self.js("document.querySelector('.toolbar summary').focus()")
        for kind in ("keyDown", "keyUp"):
            self.cdp("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter",
                     windowsVirtualKeyCode=13, nativeVirtualKeyCode=13,
                     text="\r" if kind == "keyDown" else "")
        self.wait(lambda: self.js("document.querySelector('.toolbar details').open"), "the keyboard action menu")
        self.assertTrue(self.js("!!document.querySelector('.action-danger a[href$=trash]')"))
        self.assertLessEqual(*self.js("[document.documentElement.scrollWidth, document.documentElement.clientWidth]"))
        self.assertEqual(self.js("getComputedStyle(document.activeElement).outlineWidth"), "2px")
        self.cdp("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape",
                 windowsVirtualKeyCode=27, nativeVirtualKeyCode=27)
        self.assertFalse(self.js("document.querySelector('.toolbar details').open"))
        self.click(".toolbar summary")
        self.click(".action-danger a[href$=trash]")
        self.wait(lambda: self.js("!!document.querySelector('label[for=manage-confirm]')"), "the trash confirmation")
        self.wait(lambda: self.js("""(() => {
            const checkbox = document.querySelector('#manage-confirm').getBoundingClientRect();
            const label = document.querySelector('label[for=manage-confirm]').getBoundingClientRect();
            return label.left - checkbox.right >= 4 && label.left - checkbox.right < 18
                && Math.abs(label.top - checkbox.top) <= 4 && checkbox.width < 22;
        })()"""), "the rendered checkbox and its adjacent label")
        self.click("label[for=manage-confirm]")
        self.assertTrue(self.js("document.querySelector('#manage-confirm').checked"))
        self.js("document.querySelector('#manage-confirm').focus()")
        for kind in ("keyDown", "keyUp"):
            self.cdp("Input.dispatchKeyEvent", type=kind, key=" ", code="Space",
                     windowsVirtualKeyCode=32, nativeVirtualKeyCode=32,
                     text=" " if kind == "keyDown" else "")
        self.assertFalse(self.js("document.querySelector('#manage-confirm').checked"))
        self.assertLessEqual(*self.js("[document.documentElement.scrollWidth, document.documentElement.clientWidth]"))

    def test_import_mode_recommendation_override_and_stale_browser_plan(self):
        path = self.repo.article_path("FIELD-000002", "en-US")
        self.workspace("/import", "!!document.querySelector('#import-file')")
        self.cdp("DOM.enable")
        root = self.cdp("DOM.getDocument")["root"]["nodeId"]
        upload = self.cdp("DOM.querySelector", nodeId=root, selector="#import-file")["nodeId"]
        self.cdp("DOM.setFileInputFiles", files=[str(path)], nodeId=upload)
        self.click("[data-import-upload] button")
        self.wait(lambda: self.js("document.readyState === 'complete' && document.querySelector('select[name=mode]')?.value === 'update' && !!document.querySelector('#import-confirm')"),
                  "the preselected update")
        self.assertEqual(self.js("document.querySelector('select[name=update_target]').value"), "FIELD-000002")
        self.assertTrue(self.js("document.body.textContent.includes('Evidence:')"))
        self.assertFalse(self.js("!!document.querySelector('#import-separate')"))
        self.click("label[for=import-confirm-check]")
        old_payload = self.js("new URLSearchParams(new FormData(document.querySelector('#import-confirm'))).toString()")
        self.input("select[name=mode]", "new")
        self.assertTrue(self.js("document.querySelector('#import-confirm button').disabled"))
        self.click('button[form="import-settings"]:not([name])')
        self.wait(lambda: self.js("!!document.querySelector('#import-separate')"), "the deliberate separate-copy override")
        self.click("label[for=import-confirm-check]")
        self.assertFalse(self.js("document.querySelector('#import-separate').checked"))
        response = self.cdp("Runtime.evaluate", expression=f"""(async() => {{
            const r = await fetch('/import', {{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},
                body:{json.dumps(old_payload)}}});
            return (await r.text()).includes('The preview changed.');
        }})()""", awaitPromise=True, returnByValue=True)
        self.assertTrue(response["result"]["value"])
        self.assertEqual(self.repo.reservations().get("FIELD-000005"), None)

    def test_home_tools_offer_one_language_selector_for_both_specifications(self):
        self.workspace("/", "!!document.querySelector('.toolbar .action-menu summary')")
        self.click(".toolbar .action-menu summary")
        self.assertTrue(self.js("document.querySelector('.toolbar .action-menu').open"))
        self.assertTrue(self.js("""!!document.querySelector('.toolbar .action-menu a[href="/trash"]')"""))
        self.assertTrue(self.js("""!!document.querySelector('.toolbar .action-menu a[href="/diagnostics"]')"""))
        for language, expected in (("en-US", "authoring specification"), ("zh-CN", "编写规范")):
            self.input("#spec-language", language)
            expression = """(async () => {
                const form = document.querySelector('form[action="/authoring-spec"]');
                const response = await fetch(form.action + '?' + new URLSearchParams(new FormData(form)));
                return [response.headers.get('Content-Disposition'), (await response.text()).split('\\n')[0]];
            })()"""
            result = self.cdp("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)["result"]["value"]
            self.assertIn(language, result[0])
            self.assertIn(expected, result[1])

    def test_catalog_persists_filters_sort_view_and_resets(self):
        self.workspace("/catalog", "!!document.querySelector('#catalog-filters')")
        for name, value in (("q", "display"), ("language", "en-US"), ("status", "published"),
                            ("sort", "number-desc"), ("group", "none"), ("view", "maintenance")):
            self.input(f"#catalog-filters [name={name}]", value)
        self.click("#catalog-filters button")
        self.wait(lambda: self.js("location.search.includes('view=maintenance') && !!document.querySelector('.catalog-list')"),
                  "the saved maintenance view")
        self.visit(self.base + "/catalog?group=language&q=", """location.search.includes('sort=number-desc')
            && document.querySelector('#catalog-filters [name=group]').value === 'language'
            && document.querySelector('#catalog-filters [name=q]').value === ''""")
        self.visit(self.base + "/catalog", """location.search.includes('status=published')
            && document.querySelector('#catalog-filters [name=q]').value === 'display'
            && document.querySelector('#catalog-filters [name=view]').value === 'maintenance'""")
        self.click("[data-reset-catalog]")
        self.wait(lambda: self.js("""location.search === '' && document.querySelector('#catalog-filters [name=q]')?.value === ''
            && document.querySelector('#catalog-filters [name=view]')?.value === 'browse'"""), "reset to collection defaults")
        self.workspace("/catalog", "document.querySelector('#catalog-filters [name=group]')?.value === 'categories'")


    def test_governance_dashboard_review_bulk_history_and_publication(self):
        from datetime import date, timedelta
        config = self.repo.config
        config["publication_destinations"] = {"acceptance": "../publication"}
        config["workspace"] = {"accent": "#594595", "navigation": "#262137", "background": "#f2edf8"}
        write_json(self.repo.root / "kbforge.yaml", config)
        self.cdp("Emulation.setDeviceMetricsOverride", width=420, height=900, deviceScaleFactor=1, mobile=False)
        self.workspace("/", "!!document.querySelector('.metric')")
        self.capture_artifact("dashboard-mobile")
        self.assertEqual(self.js("getComputedStyle(document.body).backgroundColor"), "rgb(242, 237, 248)")
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.assertTrue(self.js("!!document.querySelector('.metric[href*=severity]')"))
        self.click('.metric[href*="status=published"]')
        self.wait(lambda: self.js("location.search.includes('status=published') && !!document.querySelector('.catalog-select')"),
                  "the published catalog filter")

        self.click('.catalog-select[value="FIELD-000001/en-US"]')
        self.click('.catalog-select[value="FIELD-000002/en-US"]')
        self.click("#bulk-selection button")
        self.wait(lambda: self.js("location.pathname === '/bulk' && !!document.querySelector('select[name=field]')"),
                  "the selected editions")
        self.input("select[name=field]", "owner")
        self.js("document.querySelector('select[name=field]').dispatchEvent(new Event('change'))")
        self.input("#bulk-owner-input", "Fictional governance team")
        self.click('button[value="preview"]')
        self.wait(lambda: self.js("!!document.querySelector('#bulk-confirm')"), "the before-and-after bulk preview")
        unauthorized = self.cdp("Runtime.evaluate", expression="""(async () => {
            const form = document.getElementById('bulk-confirm').form;
            const params = new URLSearchParams(new FormData(form));
            params.set('action', 'apply');
            params.set('confirm', 'yes');
            params.delete('_token');
            const response = await fetch(form.action + '?' + params);
            return (await response.text()).includes('Bulk edit complete');
        })()""", awaitPromise=True, returnByValue=True)["result"]["value"]
        self.assertFalse(unauthorized)
        self.click('label[for="bulk-confirm"]')
        self.assertTrue(self.js("document.querySelector('#bulk-confirm').checked"))
        self.click('button[value="apply"]')
        self.wait(lambda: self.js("document.querySelector('h1')?.textContent === 'Bulk edit complete'"),
                  "the bulk edit result")

        query = "?id=FIELD-000001&language=en-US"
        self.workspace("/article" + query, "!!document.querySelector('.action-menu summary')")
        self.click(".action-menu summary")
        self.click('a[href^="/review?"]')
        self.wait(lambda: self.js("location.pathname === '/review' && !!document.querySelector('[name=outcome]')"),
                  "the review form")
        today = date.today()
        self.input('select[name="outcome"]', "unchanged")
        self.input('input[name="review_on"]', (today + timedelta(days=21)).isoformat())
        self.click('form[action="/review"] button')
        self.wait(lambda: self.js("location.pathname === '/article' && !!document.querySelector('.action-menu summary')"),
                  "the reviewed article")
        path = self.repo.article_path("FIELD-000001", "en-US")
        self.assertEqual(load_article(path)[0]["_kbforge_last_review"]["outcome"], "unchanged")

        self.click(".action-menu summary")
        self.click('a[href^="/history?"]')
        self.wait(lambda: self.js("!!document.querySelector('.history-timeline a')"), "the revision history")
        entries = self.js("Array.from(document.querySelectorAll('.history-timeline .timeline-row'), row => row.textContent)")
        self.assertTrue(any("Before bulk edit" in entry for entry in entries))
        self.js("Array.from(document.querySelectorAll('.history-timeline .timeline-row')).find(row => row.textContent.includes('Before bulk edit')).querySelector('a').click()")
        self.wait(lambda: self.js("!!document.querySelector('#restore-edition')"), "the revision comparison")
        self.click('label[for="restore-edition"]')
        self.click('form[action="/history"] button')
        self.wait(lambda: self.js("location.pathname === '/article' && !!document.querySelector('article.publication')"),
                  "the restored article")

        self.workspace("/publications", "!!document.querySelector('button[value=preview]')")
        self.click('label:has(input[name="api"])')
        from kbforge.pdf import pdf_available
        include_pdf = pdf_available()
        if include_pdf:
            self.click('label:has(input[name="pdf"])')
        preflight_timeout = 120
        if include_pdf and platform.system() == "Darwin" and platform.machine() == "x86_64":
            # Hosted cold CJK font registration took 172 seconds. Later builds reuse those faces.
            preflight_timeout = 240
        self.record("publication.submit", pdf=include_pdf, timeout_seconds=preflight_timeout)
        self.click('button[value="preview"]')
        self.wait_for_browser_result("""(() => {
            const ready = !!document.querySelector('#publish-confirm');
            const summary = !!document.querySelector('.preflight-summary');
            return {ready, summary, failed: !ready && (summary || !!document.querySelector('[role=alert]')),
                pending: !!document.querySelector('[data-publication-operation] [role=status]:not([hidden])'),
                document_ready: document.readyState};
        })()""", "publication.preflight", timeout=preflight_timeout)
        self.capture_artifact("publication-preflight")
        self.assertTrue(self.js("document.body.textContent.includes('Translation')"))
        unauthorized = self.cdp("Runtime.evaluate", expression="""(async () => {
            const form = document.getElementById('publish-confirm').form;
            const params = new URLSearchParams(new FormData(form));
            params.set('action', 'publish');
            params.set('confirm', 'yes');
            params.delete('_token');
            const response = await fetch(form.action + '?' + params);
            return (await response.text()).includes('The new release is active.');
        })()""", awaitPromise=True, returnByValue=True)["result"]["value"]
        self.assertFalse(unauthorized)
        self.click('label[for="publish-confirm"]')
        self.click('button[value="publish"]')
        self.wait(lambda: self.js("document.querySelector('[role=status]')?.textContent.includes('new release is active')"),
                  "the active release", timeout=120)
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))

        from hashlib import sha256
        from zipfile import ZipFile
        from kbforge.backup import backup_collections
        from kbforge.site_release import active_release, load_release

        destination = self.root / "publication"
        first = active_release(destination)
        folder, manifest = load_release(destination, first)
        catalog = json.loads((folder / "api/v1/catalog.json").read_text(encoding="utf-8"))
        self.assertNotIn("FIELD-000004", [edition["id"] for edition in catalog["articles"]])
        for edition in catalog["articles"]:
            self.assertEqual(sha256((folder / edition["document"]).read_bytes()).hexdigest(), edition["sha256"])
            self.assertTrue((folder / edition["html"]).is_file())
            if pdf_available():
                self.assertTrue((folder / edition["pdf"]).read_bytes().startswith(b"%PDF-"))
        self.assertEqual(len(manifest["editions"]), 4)

        expected = load_article(path)[0]
        expected_fields = {key: expected[key] for key in ("title", "review_on", "revision")}
        self.assertEqual(expected_fields["review_on"], (today + timedelta(days=21)).isoformat())
        self.assertEqual(expected_fields["title"], load_article(EXAMPLE / "articles/FIELD-000001/en-US.md")[0]["title"])
        self.assertGreater(expected_fields["revision"], load_article(EXAMPLE / "articles/FIELD-000001/en-US.md")[0]["revision"])
        archive = self.root / "backup.zip"
        backup_collections(self.repo.root, archive)
        with ZipFile(archive) as bundle:
            self.assertIsNone(bundle.testzip())
            bundle.extractall(self.root / "verified-restore")
        restored = Repository(self.root / "verified-restore/collection")
        metadata, _ = load_article(restored.article_path("FIELD-000001", "en-US"))
        self.assertEqual({key: metadata[key] for key in expected_fields}, expected_fields)
        self.assertEqual(restored.reservations(), self.repo.reservations())
        for asset in (path.parent / "assets").iterdir():
            self.assertEqual((restored.article_path("FIELD-000001", "en-US").parent
                              / "assets" / asset.name).read_bytes(), asset.read_bytes())
        self.assertEqual(restored.article_path("FIELD-000001", "zh-CN").read_bytes(),
                         (EXAMPLE / "articles/FIELD-000001/zh-CN.md").read_bytes())
        self.assertTrue(any(restored.path("history", "revisions", "FIELD-000001").glob("*/revision.json")))
        with AddressHTTPServer(ip_address("127.0.0.1"), 0,
                               lambda *args: QuietHandler(restored, "restored-fixture", *args)) as recovered:
            worker = Thread(target=recovered.serve_forever, daemon=True)
            worker.start()
            try:
                with urlopen(f"http://127.0.0.1:{recovered.server_port}/health", timeout=5) as response:
                    self.assertEqual(response.status, 200)
            finally:
                recovered.shutdown()
                worker.join()
        original = path.read_bytes()
        self.click('button[value="preview"]')
        self.wait(lambda: self.js("!!document.querySelector('#publish-confirm')"), "second preflight", timeout=45)
        self.click('label[for="publish-confirm"]')
        self.click('button[value="publish"]')
        self.wait(lambda: self.js("!!document.querySelector('button[value=preview-rollback]')"), "contextual rollback", timeout=45)
        self.assertNotEqual(active_release(destination), first)
        self.click('button[value="preview-rollback"]')
        self.wait(lambda: self.js("!!document.querySelector('#rollback-confirm')"), "rollback preview")
        self.click('label[for="rollback-confirm"]')
        self.click('button[value="rollback"]')
        self.wait(lambda: self.js("document.querySelector('[role=status]')?.textContent.includes('active again')"), "rollback result")
        self.assertEqual(active_release(destination), first)
        self.assertEqual(path.read_bytes(), original)


    def test_large_catalog_layout_and_columns(self):
        template, body = load_article(self.repo.article_path("FIELD-000003", "zh-CN"))
        for number in range(10, 110):
            key = f"FIELD-{number:06d}"
            path = self.repo.article_path(key, "zh-CN")
            path.parent.mkdir()
            save_article(path, {**template, "id": key, "status": "draft",
                         "title": f"合成测试文章 {number}：测试很长的标题 " + "长标题" * 30}, body)
        self.workspace("/catalog?group=none",
                       "document.readyState === 'complete' && document.querySelectorAll('.result-row').length === 25")
        self.click(".catalog-select")
        self.click('.catalog-pagination a[rel="next"]')
        self.wait(lambda: self.js("location.search.includes('page=2') && document.querySelector('#bulk-selection [role=status]')?.textContent === '1 selected'"),
                  "second page retains the previous selection")
        self.click(".catalog-select")
        self.assertEqual(self.js("new FormData(document.querySelector('#bulk-selection')).getAll('edition').length"), 2)
        self.click('.catalog-pagination a[rel="prev"]')
        self.wait(lambda: self.js("location.search.includes('page=1') && document.querySelector('.catalog-select')?.checked"),
                  "first-page checkbox stays selected")
        self.click('.catalog-pagination a[aria-label="Page 3"]')
        self.wait(lambda: self.js("location.search.includes('page=3') && document.querySelector('.catalog-pagination [aria-current=page]')?.textContent === '3'"),
                  "numbered page link")
        self.js("document.querySelector('.catalog-page-jump input[name=page]').value = '1'")
        self.click('.catalog-page-jump button')
        self.wait(lambda: self.js("location.search.includes('page=1') && location.search.includes('group=none') && document.querySelector('.catalog-select')?.checked"),
                  "direct page jump preserves filters and selection")
        self.capture_artifact("catalog-desktop")
        self.cdp("Emulation.setDeviceMetricsOverride", width=420, height=860, deviceScaleFactor=1, mobile=False)
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.capture_artifact("catalog-mobile")
        self.js("""const field = document.querySelector('#catalog-filters select[name=view]');
                    field.value = 'table'; field.dispatchEvent(new Event('change'));""")
        # The table is visible before deferred app.js attaches the column handlers.
        self.wait(lambda: self.js("document.readyState === 'complete' && location.search.includes('view=table')"
                                  " && !!document.querySelector('[data-catalog-column][value=owner]:checked')"),
                  "table and ready column controls")
        self.click("details.toolbar-disclosure:has([data-catalog-column]) summary")
        self.click('[data-catalog-column][value="owner"]')
        self.wait(lambda: self.js("!Array.from(document.querySelectorAll('.catalog-results th')).some(th=>th.textContent==='Owner')"),
                  "owner column hidden")
        self.visit(self.base + "/catalog", "location.search.includes('view=table') && location.search.includes('columns=')")
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.assertFalse(self.js("document.querySelector('[data-catalog-column][value=owner]').checked"))
        self.js("document.querySelector('input[type=search]').focus()")
        self.assertEqual(self.js("document.activeElement.type"), "search")

    def test_review_deadline_editor_and_bulk_retry(self):
        from datetime import date, timedelta
        path = self.repo.article_path("FIELD-000001", "en-US")
        other = self.repo.article_path("FIELD-000002", "en-US")
        past = (date.today() - timedelta(days=2)).isoformat()
        metadata, body = load_article(path)
        save_article(path, {**metadata, "review_on": past}, body, raw_body=True)
        self.workspace("/edit?id=FIELD-000001&language=en-US", "!!document.querySelector('#editor-modes')")
        self.input("input[name=title]", "A revised fictional display guide")
        self.save()
        self.assertEqual(load_article(path)[0]["review_on"], past)
        self.workspace("/edit?id=FIELD-000001&language=en-US", "!!document.querySelector('#editor-modes')")
        self.input("input[name=review_on]", (date.today() - timedelta(days=1)).isoformat())
        self.click("#editor-save")
        self.wait(lambda: self.js("document.querySelector('#editor-save-error')?.textContent.includes('on or after today')"),
                  "past deadlines are rejected when changed")
        self.assertEqual(load_article(path)[0]["review_on"], past)

        query = "/bulk?edition=FIELD-000001%2Fen-US&edition=FIELD-000002%2Fen-US"
        self.workspace(query, "!!document.querySelector('#bulk-settings')")

        def select_field(name):
            self.js(f"""(() => {{
                const field = document.querySelector('#bulk-settings select[name=field]');
                field.value = {json.dumps(name)};
                field.dispatchEvent(new Event('change'));
            }})()""")

        self.assertTrue(self.js("document.querySelector('#bulk-settings select[name=operation]').disabled"))
        select_field("review_on")
        self.assertIn("Set next review date", self.js("document.querySelector('[data-bulk-field=review_on]').innerText"))
        self.click('[data-bulk-field="review_on"] input[name="clear_value"]')
        self.assertTrue(self.js("document.querySelector('[data-bulk-field=review_on] input[type=date]').matches(':disabled')"))
        select_field("tags")
        self.assertTrue(self.js("!document.querySelector('#bulk-settings select[name=operation]').disabled"))
        select_field("owner")
        self.assertIn("Replace owner with", self.js("document.querySelector('[data-bulk-field=owner]').innerText"))
        self.input("#bulk-owner-input", "Fictional team")
        self.click('button[value="preview"]')
        self.wait(lambda: self.js("!!document.querySelector('#bulk-confirm')"), "bulk preview")
        original = other.read_bytes()
        metadata, body = load_article(path)
        save_article(path, {**metadata, "title": "Intervening fictional edit"}, body, raw_body=True)
        self.click('label[for=bulk-confirm]')
        self.click('button[value=apply]')
        self.wait(lambda: self.js("document.querySelector('[role=alert]')?.textContent.includes('No changes were applied') "
                                  "&& !!document.querySelector('#bulk-owner-input')"),
                  "stale preview requires refresh")
        self.assertEqual(other.read_bytes(), original)
        self.assertEqual(self.js("document.querySelector('#bulk-owner-input').value"), "Fictional team")
        self.capture_artifact("bulk-conflict")
        self.click('button[value="preview"]')
        self.wait(lambda: self.js("!!document.querySelector('#bulk-confirm')"), "refreshed preview")
        self.click('label[for=bulk-confirm]')
        self.click('button[value=apply]')
        self.wait(lambda: self.js("document.querySelector('h1')?.textContent === 'Bulk edit complete'"), "updated editions")
        self.assertEqual(load_article(path)[0]["title"], "Intervening fictional edit")
        self.assertEqual(load_article(other)[0]["owner"], "Fictional team")

    def test_editor_revision_panel_retains_unsaved_details(self):
        path = "/edit?id=FIELD-000001&language=en-US"
        self.workspace(path, "!!document.querySelector('#editor-revision')")
        self.assertFalse(self.js("!!document.querySelector('.editor-actions [name=change_summary]')"))
        self.assertFalse(self.js("document.querySelector('#editor-revision').open"))
        self.assertTrue(self.js("!!document.querySelector('.editor-sidebar > #editor-revision textarea')"))
        self.cdp("Emulation.setDeviceMetricsOverride", width=1200, height=900, deviceScaleFactor=1, mobile=False)
        content_top = self.js("document.querySelector('.editor-layout form').offsetTop")
        self.click("#editor-revision summary")
        self.assertEqual(self.js("document.querySelector('.editor-layout form').offsetTop"), content_top)
        self.assertGreater(self.js("document.querySelector('#editor-revision textarea').offsetHeight"), 80)
        self.input('input[name="title"]', "Fictional revised display guide")
        self.input('textarea[name="change_summary"]', "Clarify the inspection step\nRecord the result.")
        self.input('input[name="changed_by"]', "Fictional editor")
        self.click("#editor-revision summary")
        self.click("#editor-revision summary")
        self.assertEqual(self.js("document.querySelector('[name=change_summary]').value"), "Clarify the inspection step\nRecord the result.")
        self.assertEqual(self.js("document.querySelector('[name=changed_by]').value"), "Fictional editor")
        self.assertEqual(self.js("document.querySelector('[name=title]').value"), "Fictional revised display guide")
        self.capture_artifact("revision-details")
        self.cdp("Emulation.setDeviceMetricsOverride", width=420, height=860, deviceScaleFactor=1, mobile=True)
        self.js("document.querySelector('#editor-revision').scrollIntoView()")
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.assertTrue(self.js("document.querySelector('#editor-save').getBoundingClientRect().bottom <= innerHeight"))
        self.capture_artifact("revision-details-mobile")
        self.save()

        self.workspace(path, "!!document.querySelector('#editor-revision')")
        self.input('input[name="title"]', "Fictional revised field guide")
        self.save()

        self.repo.config["workspace"] = {"require_revision_note": True}
        write_json(self.repo.root / "kbforge.yaml", self.repo.config)
        self.workspace(path, "!!document.querySelector('#editor-revision')")
        self.input('input[name="title"]', "Fictional proofing check")
        self.click("#editor-save")
        self.wait(lambda: self.js("document.activeElement.name === 'change_summary'"), "focus in configured revision details")

    def acceptance_runner(self, mode):
        from functools import partial
        from http.server import ThreadingHTTPServer
        from acceptance_gui import BrowserHandler, Runner
        from run_acceptance import load_report

        output = (self.root / "runner").resolve()
        runner = Runner(output, load_report(output), mode)
        self.addCleanup(runner.close)
        token = "fictional-browser-session"
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), partial(BrowserHandler, runner, token)))
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}/"
        runner.frame_origin = base.rstrip("/")
        return runner, base, token

    def test_graphical_acceptance_workflow(self):
        runner, base, token = self.acceptance_runner("assisted")
        self.cdp("Emulation.setDeviceMetricsOverride", width=1200, height=900, deviceScaleFactor=1, mobile=False)
        self.visit(base + "#" + token, "document.querySelector('#preparation-status')?.textContent.includes('Not prepared')")
        self.click("#prepare")
        self.wait(lambda: self.js("!document.querySelector('#start-assisted').hidden"), "test workspace ready", timeout=35)
        self.click("#start-assisted")
        self.wait(lambda: self.js("document.querySelector('#task-title')?.textContent.includes('Find your way around the collection')"), "first task")

        def frame_loaded(path):
            tree = self.cdp("Page.getFrameTree")["frameTree"]
            return any(frame["frame"]["url"].startswith(runner.base + path)
                       and not frame["frame"].get("unreachableUrl") for frame in tree.get("childFrames", []))

        self.wait(lambda: frame_loaded("/catalog"), "isolated embedded catalog")
        self.js("document.querySelector('#divider').dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowLeft'}))")
        self.wait(lambda: runner.report.get("ui_preferences", {}).get("app_percent") == 73, "persisted divider adjustment")
        self.click("#toggle-pane")
        self.assertTrue(self.js("document.querySelector('#task-pane').hidden"))
        self.click("#toggle-pane")
        self.click("#toggle-layout")
        self.assertTrue(self.js("document.querySelector('#application').hidden"))
        self.assertTrue(self.js("document.querySelector('#open-workspace').href.includes('/catalog')"))
        self.click("#toggle-layout")
        self.click('[name=rating][value="NEEDS IMPROVEMENT"]')
        self.assertEqual(self.js("document.activeElement.id"), "feedback")
        self.input("#feedback", "中文 Usability feedback")
        node = self.cdp("DOM.getDocument")["root"]["nodeId"]
        field = self.cdp("DOM.querySelector", nodeId=node, selector="#files")["nodeId"]
        self.cdp("DOM.setFileInputFiles", nodeId=field,
                 files=[str(EXAMPLE / "articles/FIELD-000001/assets/input-selector.png")])
        self.wait(lambda: self.js("document.querySelector('#screenshots img')?.naturalWidth > 0"), "attachment preview")
        self.click("#next")
        self.wait(lambda: frame_loaded("/collection-settings"), "the next task's embedded settings page")
        self.assertTrue(self.js("!document.querySelector('#fixture').hidden && document.querySelector('#fixture-path').value.endsWith('.zip')"))
        self.click("#back")
        self.wait(lambda: self.js("document.querySelector('#feedback').value.includes('中文')"), "saved task draft")
        self.visit(base, "document.querySelector('#feedback')?.value.includes('中文')")
        self.assertEqual(self.js("document.querySelector('[name=rating]:checked').value"), "NEEDS IMPROVEMENT")
        self.assertEqual(self.js("document.querySelector('#divider').getAttribute('aria-valuenow')"), "73")
        self.wait(lambda: frame_loaded("/catalog"), "embedded catalog after reload")
        self.assertTrue(self.js("""(() => {
            const pane = document.querySelector('#task-pane');
            const footer = pane.querySelector('footer');
            return footer.contains(document.querySelector('#next')) &&
                footer.getBoundingClientRect().bottom <= pane.getBoundingClientRect().bottom + 1;
        })()"""))
        self.capture_artifact("assisted-desktop")
        self.cdp("Emulation.setDeviceMetricsOverride", width=420, height=860, deviceScaleFactor=1, mobile=True)
        self.wait(lambda: self.js("document.querySelector('#application').hidden"), "separate layout on a narrow screen")
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.capture_artifact("assisted-mobile")

        if shutil.which("git"):
            self.click("#next")
            self.wait(lambda: self.js("!document.querySelector('#fixture').hidden"), "settings task")
            self.click("#next")
            self.wait(lambda: self.js("!document.querySelector('#rehearsal').hidden"), "update rehearsal task")
            self.click("#prepare-rehearsal")
            self.wait(lambda: self.js("document.querySelector('#rehearsal-status').textContent.includes('ready to rehearse')"),
                      "isolated update rehearsal ready", timeout=65)
            self.assertEqual(self.js("document.querySelector('#open-workspace').href"), runner.rehearsal + "/catalog")
            self.assertNotEqual(runner.rehearsal, runner.base)
            self.click("#back")
            self.wait(lambda: self.js("!document.querySelector('#fixture').hidden"), "settings task after rehearsal")
            self.click("#back")
            self.wait(lambda: self.js("document.querySelector('#feedback').value.includes('中文')"), "feedback after update rehearsal preparation")

        attachment = runner.task("collections")["artifacts"][0]
        self.js(f"""void (async () => {{
            const image = await (await fetch('/api/artifact?' + new URLSearchParams({{file: {json.dumps(attachment)}}}),
                {{headers: {{'X-KB-Acceptance': {json.dumps(token)}}}}})).blob();
            const files = new DataTransfer();
            files.items.add(new File([image], 'fictional screenshot.png', {{type: 'image/png'}}));
            document.dispatchEvent(new ClipboardEvent('paste', {{clipboardData: files}}));
        }})()""")
        self.wait(lambda: self.js("document.querySelectorAll('#screenshots img').length === 2"), "pasted screenshot")
        from acceptance_gui import CAPTURE_TIMEOUT

        def captured():
            state = self.js("""({count: document.querySelectorAll('#screenshots img').length,
                error: document.querySelector('#notice').hidden ? '' : document.querySelector('#notice').textContent})""")
            self.assertFalse(state["error"], state["error"])
            return state["count"] == 3

        self.click("#capture")
        self.wait(captured, "isolated page capture", timeout=CAPTURE_TIMEOUT + 15)
        self.click("#pause-task")
        self.wait(lambda: self.js("document.querySelector('#export-status').textContent.includes('Progress saved')"), "pause")
        self.click("#export")
        self.wait(lambda: self.js("document.querySelector('#export-status').textContent.includes('ZIP downloaded')"), "report export")
        self.assertEqual(len(list(runner.output.glob("kb-forge-*-acceptance-*.zip"))), 1)

    def test_graphical_auto_log_follows_without_displacing_the_reader(self):
        from run_acceptance import record_result

        runner, base, token = self.acceptance_runner("auto")

        def record(start, finish):
            with runner.lock:
                for name in runner.case_names[start:finish]:
                    record_result(runner.report, "automated", {"name": name, "status": "PASS", "artifacts": []})
                runner.save()

        record(0, 28)
        self.visit(base + "#" + token, "document.querySelector('#auto-results').childElementCount === 28")
        position = "document.querySelector('#auto-results').scrollTop"
        self.assertGreater(self.js(position), 100)
        self.js(f"{position} = 60")
        self.wait(lambda: self.js("document.querySelector('#follow-state').textContent.includes('paused')"), "following paused")
        record(28, 32)
        self.wait(lambda: self.js("document.querySelector('#auto-results').childElementCount === 32"), "results arrived while reading")
        self.assertEqual(self.js(position), 60)
        self.visit(base, "document.querySelector('#auto-results').childElementCount === 32")
        self.assertEqual(self.js(position), 60)
        self.click("#jump-latest")
        self.wait(lambda: self.js("document.querySelector('#follow-state').textContent.includes('latest')"), "following resumed")
        record(32, len(runner.case_names))
        self.wait(lambda: self.js("document.querySelector('#auto-summary').textContent.includes('0 pending')"), "final live summary")
        self.assertGreater(self.js(position), 60)

    def test_supervised_update_reconnects_to_the_same_collection_page(self):
        from test_supervisor import assisted_update_fixture, request

        fixture, second, target = self.enterContext(assisted_update_fixture(self.root))
        base = fixture.base
        catalog = base + "/catalog"
        self.visit(catalog, "!!document.querySelector('.workspace-settings')")
        self.click(".workspace-settings")
        self.wait(lambda: self.js("!!document.querySelector('#updates-link')"), "update link in Settings")
        self.click("#updates-link")
        self.wait(lambda: self.js("!!document.querySelector('button[value=check]')"), "update check")
        self.click('button[value="check"]')
        self.wait(lambda: self.js("!!document.querySelector('#update-confirm')"), "stable release confirmation")
        self.click('label[for="update-confirm"]')
        self.click('button[value="install"]')
        self.wait(lambda: self.js("""location.pathname === '/catalog' &&
            [...document.querySelectorAll('[role=status]')].some(row => row.textContent.includes('all open workspaces are healthy'))"""),
            "browser reconnect after verified restart", timeout=60)
        self.assertEqual(self.js("location.href"), catalog)
        self.assertIn("Fictional second", request(second, "/"))
        self.assertIn("KB Forge v1.1.0", request(base, "/catalog"))
        version = next(fixture.profile.glob("versions/*/" + target[:16]))
        state = next(fixture.profile.glob("*/installed.json")).parent
        legacy_git_path = state / "versions" / target / ".git"
        self.assertGreater(len(os.fsencode(legacy_git_path)), 220)
        self.assertLess(len(os.fsencode(version)), len(os.fsencode(legacy_git_path)))
        self.capture_artifact("verified-update-reconnect")

    def test_graphical_collection_manager_keeps_workspaces_separate(self):
        from urllib.error import HTTPError
        from urllib.parse import urlencode
        from urllib.request import Request
        from kbforge.collection_manager import CollectionWorkspaces

        recent = self.root / "recent.json"
        self.enterContext(patch.dict(os.environ, {"KBFORGE_RECENT_COLLECTIONS": str(recent)}))
        manager = CollectionWorkspaces(QuietHandler)
        self.addCleanup(manager.close)
        launcher = self.enterContext(manager.bind(None, 0))
        Thread(target=launcher.serve_forever, daemon=True).start()
        self.addCleanup(launcher.shutdown)
        self.visit(f"http://127.0.0.1:{launcher.server_port}/", "!!document.querySelector('button[value=open]')")
        self.assertTrue(self.js("""document.querySelector('.workspace-footer').textContent.includes('KB Forge v') &&
            document.querySelector('.workspace-footer a').href.includes('github.com/')"""))
        self.capture_artifact("collection-launcher")
        self.input('form:has(button[value="open"]) [name=path]', str(self.repo.root))
        self.click('button[value="open"]')
        self.wait(lambda: self.js("document.querySelector('.workspace-title')?.textContent.includes('Northshore')"), "first collection")
        first = self.js("location.origin")
        self.assertFalse(self.js("""!!document.querySelector('.workspace-collection, nav.site a[href="/collections"]')"""))
        self.assertEqual(self.js("[...document.querySelectorAll('nav.site :is(.workspace-links > a, summary)')].map(e => e.textContent)"),
                         ["Catalog", "Settings", "Create"])
        self.click("nav.site summary")
        self.assertEqual(self.js("[...document.querySelectorAll('nav.site .action-menu-panel a')].map(e => e.textContent)"),
                         ["New article", "Import article"])
        self.visit(first + "/edit?id=FIELD-000001&language=en-US", "!!document.querySelector('#article-editor')")
        old_form = self.js("Object.fromEntries(new FormData(document.querySelector('#article-editor')))")
        article = self.repo.article_path("FIELD-000001", "en-US")
        original = article.read_bytes()

        self.click(".workspace-settings")
        self.wait(lambda: self.js("!!document.querySelector('main a[href=\"/collections\"]')"), "collection management in Settings")
        self.click('main a[href="/collections"]')
        self.wait(lambda: self.js("!!document.querySelector('button[value=create]')"), "collection manager")
        second_root = self.root / "Another collection"
        self.input('form:has(button[value="create"]) [name=path]', str(second_root))
        self.input('form:has(button[value="create"]) [name=name]', "Fictional portable help")
        self.click('button[value="create"]')
        self.wait(lambda: self.js("document.querySelector('.workspace-title')?.textContent.includes('Fictional portable help')"), "second collection")
        second = self.js("location.origin")
        self.assertNotEqual(first, second)
        with self.assertRaises(HTTPError) as denied:
            urlopen(Request(second + "/edit", data=urlencode(old_form).encode(), headers={"Origin": second}), timeout=5)
        self.assertEqual(denied.exception.code, 403)
        denied.exception.close()
        self.assertEqual(article.read_bytes(), original)
        reopened = CollectionWorkspaces(QuietHandler).last_collection()
        self.assertEqual(reopened.root, second_root.resolve())
        with self.assertRaises(HTTPError) as unavailable:
            urlopen(self.base + "/collections", timeout=5)
        self.assertEqual(unavailable.exception.code, 404)
        unavailable.exception.close()

        self.visit(second + "/collection-settings", "!!document.querySelector('button[value=preview]')")
        self.click("details:has([name=prefix]) summary")
        self.input('[name="prefix"]', "HELP")
        self.click(".collection-advanced summary")
        self.click("details:has(> label > [name=languages]) > summary")
        self.input('[name="languages"]', "en-US, zh-CN")
        self.input('[name="default_review_days"]', "90")
        metadata_rows = '[data-setting-rows="metadata_fields"]'
        self.click(f"{metadata_rows} [data-setting-add]")
        self.input(f'{metadata_rows} [data-setting-field="key"]', "field_tested")
        self.input(f'{metadata_rows} [data-setting-field="label"]', "Tested on equipment")
        self.input(f'{metadata_rows} [data-setting-field="type"]', "boolean")
        self.input(f'{metadata_rows} [data-setting-field="default"]', "false")
        self.click("details:has(> .grid select[name=workspace_logo]) > summary")
        self.input('[name="accent"]', "#515151")
        self.js("""document.querySelector('select[name="overdue_reviews"]').value = 'block'""")
        self.click('button[value="preview"]')
        self.wait(lambda: self.js("!!document.querySelector('#settings-confirm')"), "settings preview")
        self.assertEqual(self.js("[...document.querySelectorAll('#settings-preview thead th')].map(e => e.textContent)"),
                         ["Setting", "Before", "After"])
        self.assertIn("HELP", self.js("document.querySelector('#settings-preview').textContent"))
        self.capture_artifact("collection-settings-preview")
        self.click('label[for="settings-confirm"]')
        self.click('button[value="apply"]')
        self.wait(lambda: self.js("location.search === '?saved=1' && !!document.querySelector('[role=status]')"), "settings applied")
        self.assertEqual(Repository(second_root).next_id(), "HELP-00001")
        config = Repository(second_root).config
        self.assertEqual(config["languages"], ["en-US", "zh-CN"])
        self.assertEqual(config["default_review_days"], 90)
        self.assertEqual(config["workspace"]["accent"], "#515151")
        self.assertEqual(config["publication_policy"], {"overdue_reviews": "block"})
        self.assertEqual(config["metadata_fields"]["field_tested"],
                         {"label": "Tested on equipment", "type": "boolean", "default": False})
        self.capture_artifact("collection-settings")
        self.cdp("Emulation.setDeviceMetricsOverride", width=420, height=860, deviceScaleFactor=1, mobile=True)
        self.assertTrue(self.js("document.documentElement.scrollWidth <= innerWidth"))
        self.capture_artifact("collection-settings-mobile")

        self.visit(second + "/collection-backups", "!!document.querySelector('button[value=backup]')")
        query = urlencode({"action": "backup", "directory": str(self.root)})
        with urlopen(second + "/collection-backups?" + query, timeout=5):
            self.assertFalse(list(self.root.glob("kbforge-*-manual-*.zip")))
        self.input('[name="directory"]', str(self.root))
        self.click('button[value="backup"]')
        self.wait(lambda: self.js("document.querySelector('[role=status]')?.textContent.includes('Backup created')"), "verified manual backup")
        archive = next(self.root.glob("kbforge-*-manual-*.zip"))
        self.visit(second + "/collection-restore", "!!document.querySelector('button[value=preview]')")
        restored = self.root / "Recovered copy"
        self.click('[data-restore-choose="archive"]')
        self.wait(lambda: self.js("!!document.querySelector('[data-restore-entries] button')"), "host ZIP chooser")
        self.js(f"""[...document.querySelectorAll('[data-restore-entries] button')]
            .find(button => button.textContent === {json.dumps(archive.name)}).click()""")
        self.click('[data-restore-choose="parent"]')
        self.wait(lambda: self.js("document.querySelector('[data-restore-select]:enabled') !== null"), "host parent chooser")
        self.click('[data-restore-select]')
        self.input('[name="folder_name"]', restored.name)
        self.click('button[value="preview"]')
        self.wait(lambda: self.js("!!document.querySelector('#restore-collection-confirm')"), "restore preview")
        self.assertFalse(restored.exists())
        self.click('label[for="restore-collection-confirm"]')
        self.click('button[value="apply"]')
        self.wait(lambda: self.js("document.querySelector('h1')?.textContent === 'Collection restored'"), "separate restored collection")
        self.assertEqual(Repository(restored).next_id(), "HELP-00001")
        self.visit(first + "/article?id=FIELD-000001&language=en-US", "!!document.querySelector('article.publication')")
        self.assertEqual(article.read_bytes(), original)
        self.visit(first + "/edit?id=FIELD-000001&language=en-US", "!!document.querySelector('#article-editor')")
        self.input('#article-editor [name="body"]', "Unsaved fictional changes stay in the original collection tab.")
        other_tab = self.cdp("Target.createTarget", url=second + "/catalog")["targetId"]
        try:
            self.wait(lambda: any(row["targetId"] == other_tab and row["url"] == second + "/catalog"
                                  for row in self.cdp("Target.getTargets")["targetInfos"]), "other collection opens in a second tab")
            self.assertEqual(self.js("location.origin"), first)
            self.assertIn("Unsaved fictional changes", self.js("document.querySelector('#article-editor').elements.body.value"))
            self.assertEqual(article.read_bytes(), original)
            self.assertEqual(list(Repository(second_root).scan()), [])
        finally:
            self.cdp("Target.closeTarget", targetId=other_tab)

    def test_long_workspace_title_keeps_search_in_header_row(self):
        self.repo.config["workspace"] = {"name": "Northshore Technical Support and Field Services Knowledge Base"}
        self.workspace("/", "!!document.querySelector('.workspace-title')")
        for width in (1200, 1020, 850, 640, 420, 320):
            with self.subTest(width=width):
                self.cdp("Emulation.setDeviceMetricsOverride", width=width, height=860, deviceScaleFactor=1, mobile=False)
                result = self.js("""(() => {
                    const brand = document.querySelector('.workspace-brand').getBoundingClientRect();
                    const search = document.querySelector('.workspace-search').getBoundingClientRect();
                    const catalog = document.querySelector('.workspace-links a[href="/catalog"]').getBoundingClientRect();
                    const settings = document.querySelector('.workspace-settings').getBoundingClientRect();
                    return {
                        searchOffset: Math.abs(brand.top + brand.height/2 - search.top - search.height/2),
                        searchWidth: document.querySelector('.workspace-search input').offsetWidth,
                        fitsViewport: document.documentElement.scrollWidth <= innerWidth,
                        settingsNextToCatalog: catalog.right <= settings.left && Math.abs(catalog.top - settings.top) < 2,
                    };
                })()""")
                self.assertGreater(result["searchWidth"], 80)
                self.assertTrue(result["fitsViewport"])
                self.assertTrue(result["settingsNextToCatalog"])
                if width > 720:
                    self.assertLess(result["searchOffset"], 2)
                self.capture_artifact(f"header-{width}")

    def test_theme_applies_to_workspace_catalog_and_publication(self):
        from kbforge.palette import contrast
        self.repo.config["workspace"] = {"accent": "#9fc0df", "navigation": "#e9f0f7", "background": "#171d25"}
        self.repo.config["branding"]["color"] = "#3b4853"
        self.workspace("/catalog?view=table", "!!document.querySelector('.catalog-results th')")
        tokens = self.js("""Object.fromEntries(['--surface','--ink','--muted','--accent-action','--accent-on',
            '--table-fill','--nav-ink','--workspace-navigation'].map(name => [name, getComputedStyle(document.body).getPropertyValue(name)]))""")
        for fg, bg in (("--ink", "--surface"), ("--muted", "--surface"), ("--accent-on", "--accent-action"),
                       ("--nav-ink", "--workspace-navigation")):
            self.assertGreaterEqual(contrast(tokens[fg], tokens[bg]), 4.5)
        self.assertEqual(self.js("getComputedStyle(document.body).backgroundColor"), "rgb(23, 29, 37)")
        self.assertEqual(self.js("getComputedStyle(document.querySelector('.catalog-results th')).backgroundColor"),
                         "rgb(" + ", ".join(str(int(tokens["--table-fill"][i:i+2], 16)) for i in (1, 3, 5)) + ")")
        self.workspace("/article?id=FIELD-000001&language=en-US",
                       "getComputedStyle(document.querySelector('.publication h1')).color === 'rgb(59, 72, 83)'")
        site = self.root / "themed-site"
        export_html(self.repo, site, include_pdfs=False)
        self.visit((site / "articles/FIELD-000001/en-US.html").as_uri(),
                   "getComputedStyle(document.querySelector('.publication h1')).color === 'rgb(59, 72, 83)'")

    def test_preview_and_split_use_article_heading_styles(self):
        query = "?id=FIELD-000001&language=en-US"
        heading_styles = """Array.from(document.querySelectorAll('article.publication :is(h1,h2)'), heading => {
            const {fontSize, fontWeight, lineHeight, marginBlockStart, marginBlockEnd} = getComputedStyle(heading);
            return [heading.tagName, fontSize, fontWeight, lineHeight, marginBlockStart, marginBlockEnd];
        })"""
        self.workspace("/article" + query, "!!document.querySelector('article.publication h2')")
        expected = self.js(heading_styles)
        self.assertEqual([style[0] for style in expected], ["H1", "H2", "H2", "H2"])
        self.workspace("/edit" + query, "!!document.querySelector('#editor-modes:not([hidden])')")
        for mode in ("preview", "split"):
            with self.subTest(mode=mode):
                self.click(f'[data-mode="{mode}"]')
                self.wait(lambda: self.js("!!document.querySelector('#editor-preview:not([hidden]) article h2')"),
                          f"the {mode} article")
                self.assertEqual(self.js(heading_styles), expected)

    def test_preview_and_recovery_when_random_uuid_is_unavailable(self):
        self.cdp("Page.enable")
        self.cdp("Page.addScriptToEvaluateOnNewDocument", source=(
            'Object.defineProperty(window.crypto, "randomUUID", {value: undefined});'
        ))
        article = self.repo.article_path("FIELD-000001", "en-US")
        original = article.read_bytes()
        editor = "/edit?id=FIELD-000001&language=en-US"
        self.workspace(editor, "!!document.querySelector('#editor-modes')")
        self.assertEqual(self.js("typeof crypto.randomUUID"), "undefined")
        self.assertFalse(self.js("document.querySelector('#editor-modes').hidden"))
        self.js("""(() => {
            const form = document.querySelector('#article-editor');
            const prefix = 'kbforge:draft:v1:' + form.dataset.draftKey + ':';
            localStorage.setItem(prefix + 'older-recovery', JSON.stringify({
                base: form.elements.fingerprint.value,
                fields: {body: 'Fictional browser recovery.'},
                updated: Date.now()
            }));
        })()""")
        self.cdp("Page.reload")
        self.wait(lambda: self.js("!!document.querySelector('#editor-recovery:not([hidden])')"),
                  "a prior recovery copy")
        self.click("#recovery-restore")
        self.assertIn("Fictional browser recovery", self.js("document.querySelector('#article-markdown').value"))
        self.click('[data-mode="preview"]')
        self.wait(lambda: self.js("document.querySelector('#editor-preview-content').textContent.includes('Fictional browser recovery')"),
                  "rendered preview of the recovered draft")
        self.assertEqual(article.read_bytes(), original)

    def test_download_recovery_copy_after_update_with_full_browser_storage(self):
        from test_supervisor import assisted_update_fixture, request

        fixture, _, target = self.enterContext(assisted_update_fixture(self.root))
        base = fixture.base
        article = Repository(fixture.first).article_path("KB-00001", "en-US")
        original = article.read_bytes()
        editor_url = base + "/edit?id=KB-00001&language=en-US"
        self.visit(editor_url, "!!document.querySelector('#editor-modes:not([hidden])')")
        self.assertTrue(self.js("document.querySelector('#recovery-safeguard').hidden"))
        # Reproduce a browser that could not checkpoint or report its dirty lease
        # before an updater in another tab installed a release.
        self.cdp("Network.enable")
        self.cdp("Network.setBlockedURLs", urls=[base + "/editor-activity"])
        self.js("""(() => {
            const set = Storage.prototype.setItem;
            Storage.prototype.setItem = function(key, value) {
                if (key.startsWith('kbforge:draft:v1:')) {
                    throw new DOMException('Synthetic storage quota', 'QuotaExceededError');
                }
                return set.call(this, key, value);
            };
        })()""")
        credentials = self.js("""['fingerprint', '_token'].map(
            name => document.querySelector('#article-editor').elements[name].value)""")
        body = "## 未保存说明\n\nDraft text with **formatting** and a trailing newline.\n"
        title = "Unsaved fictional troubleshooting notes"
        self.input("#article-markdown", body)
        self.input('[form="article-editor"][name="title"]', title)
        self.wait(lambda: self.js("""!document.querySelector('#recovery-safeguard').hidden &&
            document.querySelector('#recovery-storage-status').textContent.includes('Could not store')"""),
                  "the safeguard after a failed browser checkpoint")
        self.js("document.querySelector('#field-categories-input').closest('details').open = true")
        self.input("#field-categories-input", "Fictional illustrations, 中文")
        page = request(base, "/updates", fixture.updates(target))
        outcome = fixture.outcome(page)
        self.assertEqual((outcome["status"], outcome["version"]), ("ready", "v1.1.0"))
        self.click("#editor-save")
        self.wait(lambda: self.js("""document.querySelector('#editor-save-error').textContent
            .includes('Download your edits before closing or reloading this tab')"""),
                  "recovery instructions after the expired save")
        fresh = self.js("""(() => {
            const link = document.querySelector('#recovery-safeguard a');
            return [link.href, link.target, link.rel];
        })()""")
        self.assertEqual(fresh, [editor_url, "_blank", "noopener"])
        downloads = self.root / "draft downloads"
        downloads.mkdir()
        self.cdp("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(downloads))
        self.assertFalse(list(downloads.iterdir()))
        self.click("#recovery-download")
        copy = downloads / "KB-00001-en-US-recovery.txt"
        self.wait(copy.is_file, "the local recovery file")
        field_text, downloaded_body = copy.read_bytes().decode("utf-8").split("\nDraft Markdown:\n\n", 1)
        self.assertEqual(downloaded_body, body)
        self.assertIn("Article: KB-00001 (en-US)", field_text)
        self.assertIn("Revision when opened: 1", field_text)
        self.assertEqual(json.loads(field_text.split("\nEdited fields:\n", 1)[1]),
                         {"categories": ["Fictional illustrations", "中文"], "title": title})
        for secret in (*credentials, '"_token"', '"fingerprint"', '"classification_format"'):
            self.assertNotIn(secret, field_text)
        self.assertEqual(self.js("location.href"), editor_url)
        self.assertEqual(self.js("document.querySelector('#article-markdown').value"), body)
        self.assertEqual(article.read_bytes(), original)

    def test_recovery_download_offered_when_a_newer_revision_blocks_save(self):
        article = self.repo.article_path("FIELD-000001", "en-US")
        self.workspace("/edit?id=FIELD-000001&language=en-US", "!!document.querySelector('#editor-modes:not([hidden])')")
        self.input("#article-markdown", "Unsaved fictional editor text.")
        self.wait(lambda: self.js("document.querySelector('#recovery-storage-status').textContent.includes('stored')"),
                  "the browser recovery copy")
        self.assertTrue(self.js("document.querySelector('#recovery-safeguard').hidden"))
        metadata, body = load_article(article)
        save_article(article, {**metadata, "revision": metadata["revision"] + 1},
                     body + "\nA newer saved fictional revision.\n", raw_body=True)
        current = article.read_bytes()
        self.click("#editor-save")
        self.wait(lambda: self.js("""!document.querySelector('#recovery-safeguard').hidden &&
            document.querySelector('#editor-save-error').textContent.includes('saved article changed')"""),
                  "the safeguard after a revision conflict")
        self.assertEqual(self.js("document.querySelector('#article-markdown').value"), "Unsaved fictional editor text.")
        self.assertEqual(article.read_bytes(), current)

    def test_owner_selection_replacement_and_required_value(self):
        editor = "/edit?id=FIELD-000005&language=en-US"
        article = self.repo.article_path("FIELD-000005", "en-US")
        self.create("Example owner selection", "en-US")
        self.input("#field-owner-input", "field oper")
        self.assertIn("Field Operations", self.js("document.querySelector('#field-owner-suggestions').textContent"))
        self.click("#field-owner-suggestions [role=option]")
        self.click(".create-actions button")
        self.wait(lambda: self.js("location.pathname === '/edit' && !!document.querySelector('#field-owner-input')"),
                  "the new editor")
        self.assertEqual(load_article(article)[0]["owner"], "Field Operations")
        self.input("#field-owner-input", "")
        self.assertTrue(self.js("document.querySelector('#field-owner-input').validity.valueMissing"))
        saved = article.read_bytes()
        self.click("#editor-save")
        self.assertEqual(self.js("location.pathname"), "/edit")
        self.assertEqual(article.read_bytes(), saved)
        self.input("#field-owner-input", "Support, Training")
        self.save()
        self.assertEqual(load_article(article)[0]["owner"], "Support, Training")
        self.workspace(editor, "!!document.querySelector('#field-owner-input')")
        self.input("#field-owner-input", "field oper")
        self.click("#field-owner-suggestions [role=option]")
        self.assertEqual(self.js("document.querySelectorAll('#field-owner ~ .classification-control .classification-chips li').length"), 0)
        self.save()
        self.assertEqual(load_article(article)[0]["owner"], "Field Operations")

    def test_grouping_navigation_and_collection_isolation(self):
        selector = "#catalog-filters select[name=group]"
        group = f"document.querySelector({json.dumps(selector)})"
        self.workspace("/catalog?q=field+support", f"{group}?.value === 'categories'")
        self.assertTrue(self.js("Array.from(document.querySelectorAll('.catalog-group h2')).some(h => h.textContent === 'Support desk')"))
        self.js(f"{group}.value = 'none'; {group}.dispatchEvent(new Event('change'));")
        self.wait(lambda: self.js("location.search.includes('group=none') && !document.querySelector('.catalog-group')"),
                  "immediate regrouping")
        self.assertEqual(self.js("new URLSearchParams(location.search).get('q')"), "field support")
        self.visit(self.base + "/catalog?group=language", f"{group}?.value === 'language' && location.search.includes('q=')")
        self.click("nav.site summary")
        self.click('nav.site a[href="/create"]')
        self.wait(lambda: self.js("location.pathname === '/create'"), "navigation to create")
        self.click('nav.site a[href="/catalog"]')
        self.wait(lambda: self.js(f"location.search.includes('group=none') && {group}?.value === 'none'"),
                  "the remembered None choice")
        first = self.repo
        other = self.root / "other"
        shutil.copytree(EXAMPLE, other)
        self.repo = Repository(other)
        self.workspace("/catalog", f"{group}?.value === 'categories'")
        self.assertNotIn("catalog", self.repo.config)
        self.repo = first
        site = self.root / "export"
        export_html(self.repo, site, include_pdfs=False)
        index = (site / "index.html").as_uri()
        ready = "!document.querySelector('#reader-search').hidden"
        self.visit(index + "?group=language", f"location.protocol === 'file:' && {ready}")
        self.assertEqual(self.js("document.querySelector('#reader-group').value"), "language")
        self.js("""const grouping = document.querySelector('#reader-group');
            grouping.value = ''; grouping.dispatchEvent(new Event('change'));""")
        self.click('#reader-list a[href="articles/FIELD-000001/en-US.html"]')
        self.wait(lambda: self.js("location.pathname.endsWith('/en-US.html')"), "the published article")
        self.click('a.reader-site-home')
        self.wait(lambda: self.js("location.pathname.endsWith('/index.html') && document.querySelector('#reader-list')?.hidden === false"),
                  "the published grouping preference")
