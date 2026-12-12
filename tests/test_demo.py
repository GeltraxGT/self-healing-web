"""Slice C demo tests: self-contained page, honest label, refusal case.

Stdlib unittest only; no network. The demo is an in-browser simulation
mirroring the Python rules in CONTRACT.md, so these tests pin the contract
surface it must show: provenance kinds mirror/fossil/peer, the broken-anchor
refusal, and zero external resources.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROOT_INDEX = ROOT / "index.html"
WEB_INDEX = ROOT / "web" / "index.html"
WEB_JS = ROOT / "web" / "heal.js"
WEB_CSS = ROOT / "web" / "style.css"
DEMO_FILES = [ROOT_INDEX, WEB_INDEX, WEB_JS, WEB_CSS]


def read(path):
    return path.read_text(encoding="utf-8")


class DemoFilesExistTest(unittest.TestCase):
    def test_demo_files_exist(self):
        for path in DEMO_FILES:
            self.assertTrue(path.is_file(), f"missing demo file: {path}")

    def test_root_index_redirects_or_links_to_web(self):
        html = read(ROOT_INDEX)
        self.assertIn("web/", html)

    def test_web_index_loads_local_js_and_css(self):
        html = read(WEB_INDEX)
        self.assertIn('src="heal.js"', html)
        self.assertIn('href="style.css"', html)


class NoExternalResourcesTest(unittest.TestCase):
    def test_no_external_http_resources_anywhere(self):
        for path in DEMO_FILES:
            text = read(path)
            self.assertNotIn("http://", text, f"external URL in {path}")
            self.assertNotIn("https://", text, f"external URL in {path}")

    def test_no_protocol_relative_or_remote_refs(self):
        for path in DEMO_FILES:
            text = read(path)
            self.assertIsNone(
                re.search(r'(?:src|href)\s*=\s*["\']//', text),
                f"protocol-relative resource in {path}",
            )
            self.assertIsNone(
                re.search(r"url\(\s*['\"]?//", text),
                f"protocol-relative CSS url in {path}",
            )
            self.assertNotIn("@import", text, f"CSS import in {path}")

    def test_js_makes_no_network_calls(self):
        js = read(WEB_JS)
        for token in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon"):
            self.assertNotIn(token, js)


class HonestLabelTest(unittest.TestCase):
    def test_honest_label_present_in_page(self):
        html = read(WEB_INDEX).lower()
        self.assertIn("in-browser simulation", html)
        self.assertIn("mirroring the python rules", html)
        self.assertIn("seeded breakage", html)

    def test_honest_label_present_in_js(self):
        js = read(WEB_JS).lower()
        self.assertIn("in-browser simulation", js)
        self.assertIn("seeded breakage", js)


class DemoFlowTest(unittest.TestCase):
    def test_controls_present(self):
        html = read(WEB_INDEX)
        self.assertIn("Run health check", html)
        self.assertIn(">Heal<", html)

    def test_broken_image_link_and_anchor_rendered(self):
        html = read(WEB_INDEX)
        self.assertIn("assets/logo.svg", html)      # broken image/asset
        self.assertIn('href="menu.html"', html)     # broken link
        self.assertIn('href="#opening-hours"', html)  # broken anchor

    def test_status_in_words_not_colour_alone(self):
        html = read(WEB_INDEX)
        for word in ("BROKEN", "REPAIRED"):
            self.assertIn(word, html)
        js = read(WEB_JS)
        for word in ("DETECTED", "REPAIRED", "REFUSED"):
            self.assertIn(word, js)

    def test_loading_state_first(self):
        html = read(WEB_INDEX)
        self.assertIn("Loading seeded site", html)
        self.assertIn('id="site"', html)
        self.assertIn("hidden", html)

    def test_keyboard_and_live_status_support(self):
        html = read(WEB_INDEX)
        self.assertIn('type="button"', html)          # native, keyboard-operable
        self.assertIn('aria-live="polite"', html)     # status announced
        css = read(WEB_CSS)
        self.assertIn(":focus-visible", css)

    def test_reduced_motion_respected(self):
        self.assertIn("prefers-reduced-motion", read(WEB_CSS))
        self.assertIn("prefers-reduced-motion", read(WEB_JS))


class SeededDataTest(unittest.TestCase):
    def test_all_issue_kinds_seeded(self):
        js = read(WEB_JS)
        for kind in ("missing_asset", "corrupt_asset", "broken_link",
                     "broken_anchor"):
            self.assertIn(kind, js)

    def test_provenance_kinds_mirror_fossil_peer(self):
        js = read(WEB_JS)
        for kind in ("mirror", "fossil", "peer"):
            self.assertIn(f'source_kind: "{kind}"', js)

    def test_patch_actions_and_confidences_mirror_contract(self):
        js = read(WEB_JS)
        self.assertIn('action: "restore_file"', js)
        self.assertIn('action: "rewrite_link"', js)
        self.assertIn("confidence: 1.0", js)
        self.assertIn("confidence: 0.6", js)  # rewrite_link guess, never 1.0

    def test_refusal_case_present_in_js_data(self):
        js = read(WEB_JS)
        self.assertIn('disposition: "refusal"', js)
        self.assertIn('action: "refusal"', js)
        # The refused case is the broken anchor, with a stated reason.
        anchor = js.index("broken_anchor")
        refusal = js.index('disposition: "refusal"')
        self.assertLess(anchor, refusal)
        self.assertIn("never invents content", js)
        self.assertIn("Refused:", js)


if __name__ == "__main__":
    unittest.main()
