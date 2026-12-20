"""The web page: script syntax, pure helpers, safety wording, and a real headless-browser run
against the local server with every outside service faked (skipped if no browser/Node)."""
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from fakes import World, morning_fog_east_of

from kabniklein import app

ROOT = os.path.join(os.path.dirname(__file__), "..")
with open(os.path.join(app.WEB_DIR, "index.html"), encoding="utf-8") as _f:
    HTML = _f.read()
SCRIPT = re.findall(r"<script>(.*?)</script>", HTML, re.S)[-1]
with open(os.path.join(app.WEB_DIR, "accuracy.js"), encoding="utf-8") as _f:
    ACCURACY_JS = _f.read()
NODE = shutil.which("node")
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]
BROWSER = next((b for b in BROWSERS if os.path.exists(b)), None)


def run_node(code):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(code)
    try:
        return subprocess.run([NODE, f.name], capture_output=True, text=True, timeout=30)
    finally:
        os.unlink(f.name)


@unittest.skipUnless(NODE, "Node.js not installed")
class ScriptTest(unittest.TestCase):
    def test_script_parses(self):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(SCRIPT)
        try:
            result = subprocess.run([NODE, "--check", f.name], capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(f.name)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pure_helpers(self):
        helpers = "\n".join(line for line in SCRIPT.splitlines()
                            if re.match(r"const (ms|hhmm|band|esc|hours) =", line))
        clock = re.search(r"function clock\(s\) \{.*?\n\}", SCRIPT, re.S).group(0)
        result = run_node(helpers + "\n" + clock + r"""
const assert = require("assert");
assert.strictEqual(clock("2025-12-23T00:05"), "12:05 am");
assert.strictEqual(clock("2025-12-23T12:00"), "12:00 pm");
assert.strictEqual(clock("2025-12-23T17:30"), "5:30 pm");
assert.deepStrictEqual([90, 70, 69, 45, 44, 25, 24, 0, null].map(band),
  ["dense", "dense", "fog", "fog", "patchy", "patchy", "lower", "lower", "unknown"]);
assert.strictEqual(esc(`<img src=x onerror="a('b')">&`), "&lt;img src=x onerror=&quot;a(&#39;b&#39;)&quot;&gt;&amp;");
assert.strictEqual(hours(0.5), "30 min");
assert.strictEqual(hours(2.25), "2 h 15 min");
assert.strictEqual((ms("2025-12-24T01:00") - ms("2025-12-23T23:00")) / 3.6e6, 2);
console.log("ok");
""")
        self.assertEqual(result.returncode, 0, result.stderr)


class WordingTest(unittest.TestCase):
    def test_band_thresholds_match_the_backend(self):
        self.assertIn('r >= 70 ? "dense" : r >= 45 ? "fog" : r >= 25 ? "patchy" : "lower"', SCRIPT)

    def test_never_promises_safety(self):
        text = re.sub(r"<[^>]+>", " ", HTML)
        for sentence in re.split(r"[.!?]", text):
            if re.search(r"\bsafe\b", sentence, re.I):
                self.assertRegex(sentence, r"(?i)never|not|isn't|doesn't", sentence.strip())
        self.assertNotIn("keeps you out of the fog", HTML)

    def test_outside_names_are_escaped_before_innerhtml(self):
        heat = SCRIPT[SCRIPT.index("function drawHeat"):SCRIPT.index("function drawCheck")]
        self.assertNotRegex(heat, r"\$\{(seg\.name|label)\}")

    def test_fog_break_says_where_not_to_stop(self):
        self.assertIn("never on the highway shoulder", SCRIPT)
        self.assertIn("सड़क किनारे नहीं", SCRIPT)


class AccuracyScriptTest(unittest.TestCase):
    @unittest.skipUnless(NODE, "Node.js not installed")
    def test_accuracy_script_parses(self):
        result = subprocess.run([NODE, "--check", os.path.join(app.WEB_DIR, "accuracy.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_tab_and_script_are_on_the_page(self):
        self.assertIn('id="m-accuracy"', HTML)
        self.assertIn("Prediction accuracy", HTML)
        self.assertIn('<script src="accuracy.js"></script>', HTML)
        self.assertIn('id="accuracy" hidden', HTML)

    def test_no_metric_is_written_into_the_page(self):
        # Every number comes from /api/accuracy: no hard-coded percentages or counts of hours.
        literals = re.findall(r'"[^"\n]*"|`[^`]*`', ACCURACY_JS)
        for text in literals:
            text = text.replace("95% CI", "")  # the confidence level of an interval, not a result
            self.assertNotRegex(text, r"\b\d{2}(\.\d)?%", text)
            self.assertNotRegex(text, r"\b\d{2,} (fog |dense )?hours\b", text)

    def test_model_b_is_not_painted_as_the_good_one(self):
        # Series colours are the validated categorical slots, never the app's green "best" colour.
        self.assertNotIn("--best", ACCURACY_JS)
        self.assertNotIn("--sign)", re.sub(r"color: var\(--sign\)", "", ACCURACY_JS))
        for token in ("--s1: #257de0", "--s2: #f47230", "--s1: #338ced", "--s2: #e76624"):
            self.assertIn(token, HTML)

    def test_tooltips_use_text_not_html(self):
        self.assertNotIn("innerHTML", ACCURACY_JS)

    def test_honesty_wording(self):
        self.assertIn("Not enough validated observations yet", ACCURACY_JS)
        self.assertIn("not a probability", ACCURACY_JS)
        # Model B warns whenever Model A does, so "B catches more" must be presented as built in, and
        # the comparison as a trade-off decided by intervals over nights, not hourly p-values.
        self.assertIn("built in, not a finding", ACCURACY_JS)
        self.assertIn("Which trade-off is right depends on which mistake costs more", ACCURACY_JS)
        self.assertIn("treats every hour as independent", ACCURACY_JS)
        self.assertNotIn("mcnemar_p", ACCURACY_JS)


@unittest.skipUnless(BROWSER, "no Chrome/Edge/Chromium found for a headless run")
class BrowserTest(unittest.TestCase):
    """Load the real page in a headless browser; the page calls the real local server, whose
    outside services are the fakes. Leaflet and fonts come from their CDNs if online."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("local_server", os.path.join(ROOT, "scripts", "local_server.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.Handler.log_message = lambda self, *args: None  # keep test output quiet
        cls.world = World(scenario=morning_fog_east_of(78.5)).__enter__()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.profile = tempfile.mkdtemp(prefix="kn-browser-")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.world.__exit__(None, None, None)
        shutil.rmtree(cls.profile, ignore_errors=True)

    def dom(self, query, width=None):
        size = [f"--window-size={width},1000"] if width else []
        result = subprocess.run(
            [BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
             f"--user-data-dir={self.profile}", "--virtual-time-budget=20000", *size, "--dump-dom",
             f"http://127.0.0.1:{self.port}/{query}"],
            capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
        return result.stdout

    def text_of(self, dom, element_id):
        match = re.search(rf'id="{element_id}"[^>]*>(.*?)</', dom, re.S)
        return re.sub(r"<[^>]+>", "", match.group(1)) if match else ""

    def test_plan_page_renders_a_recommendation(self):
        dom = self.dom("?from=Delhi&to=Kanpur")
        self.assertIn('<main id="app">', dom, "the result block should be visible")
        self.assertNotIn('class="err"', dom)
        self.assertIn("Leave at", dom)
        self.assertRegex(dom, r'id="slider"[^>]*max="40"')    # 41 departures
        self.assertGreater(dom.count("<rect"), 100)           # the heatmap was drawn
        self.assertIn("thick fog", self.text_of(dom, "why"))
        self.assertIn("forecast updated", dom)

    def test_replay_page_shows_the_verification(self):
        dom = self.dom("?mode=replay")
        self.assertIn("Check it against the airports", dom)
        self.assertIn("caught", dom)
        self.assertIn("false alarms", dom)
        self.assertIn("Delhi IGI Airport", dom)

    def test_bad_place_shows_an_error_not_a_blank_page(self):
        dom = self.dom("?from=Atlantis&to=Delhi")
        self.assertIn('class="err"', dom)
        self.assertIn("Couldn", dom)

    # ---------- prediction accuracy tab
    def test_accuracy_backtest_renders_every_section_with_api_numbers(self):
        from kabniklein import accuracy

        dom = self.dom("?mode=accuracy&source=backtest")
        self.assertIn('<div id="accuracy">', dom)
        self.assertNotIn('class="err"', dom)
        for title in ("Forecast against what the airport saw", "Hits, misses and false alarms", "Baseline against the full model",
                      "Delhi and Lucknow separately", "By time of day (IST)", "By how far ahead the forecast was made",
                      "Where we get it wrong"):
            self.assertIn(title, dom)
        expected = accuracy.report("backtest")["models"]["B"]["fog"]["recall"]["value"]
        self.assertIn(f">{round(expected * 100)}%<", dom)        # the KPI shows the API's number
        self.assertIn("Retrospective backtest", dom)
        self.assertGreater(dom.count("<path"), 10)                  # charts were drawn

    def test_accuracy_station_filter(self):
        dom = self.dom("?mode=accuracy&source=backtest&station=VILK")
        self.assertIn("Lucknow (VILK)", dom)
        self.assertNotIn("Delhi (VIDP)</td>", dom)

    def test_accuracy_live_empty_state(self):
        dom = self.dom("?mode=accuracy&source=live")
        self.assertIn("Not enough validated observations yet", dom)
        self.assertIn("can't be rebuilt after the fact", dom)
        self.assertNotIn("Fog hours flagged", dom)                  # no metrics without data

    def test_accuracy_opens_on_backtest_while_live_is_empty(self):
        dom = self.dom("?mode=accuracy")
        self.assertIn("Retrospective backtest", dom)

    def test_accuracy_api_error_is_shown(self):
        dom = self.dom("?mode=accuracy&source=backtest&from=2026-13-01")
        self.assertIn("Couldn't load the accuracy report", dom)

    def test_accuracy_on_a_phone(self):
        dom = self.dom("?mode=accuracy&source=replay", width=390)
        self.assertIn("hand-picked fog day", dom)
        self.assertIn("Baseline against the full model", dom)
        self.assertNotIn('class="err"', dom)


if __name__ == "__main__":
    unittest.main()
