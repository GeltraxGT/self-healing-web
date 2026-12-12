"""Slice A tests: healweb core detection and healing rules."""

import hashlib
import unittest

from healweb import (
    HealReport,
    Issue,
    Patch,
    Refusal,
    Site,
    Source,
    detect,
    heal,
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def page(body: str) -> bytes:
    return f"<!doctype html><html><body>{body}</body></html>".encode()


class SiteTests(unittest.TestCase):
    def test_basics(self):
        site = Site({"b.txt": b"B", "a/x.txt": b"X"}, name="main")
        self.assertEqual(site.name, "main")
        self.assertTrue(site.has("b.txt"))
        self.assertFalse(site.has("nope.txt"))
        self.assertEqual(site.read("a/x.txt"), b"X")
        self.assertEqual(site.paths(), ["a/x.txt", "b.txt"])
        self.assertEqual(site.hash("b.txt"), sha(b"B"))
        with self.assertRaises(KeyError):
            site.read("nope.txt")

    def test_default_name_and_leading_slash_normalised(self):
        site = Site({"/index.html": b"hi", "./style.css": b"css"})
        self.assertEqual(site.name, "site")
        self.assertEqual(site.paths(), ["index.html", "style.css"])
        self.assertTrue(site.has("/index.html"))

    def test_with_file_copies(self):
        site = Site({"a.txt": b"A"})
        bigger = site.with_file("b.txt", b"B")
        self.assertFalse(site.has("b.txt"))
        self.assertEqual(bigger.read("b.txt"), b"B")
        replaced = site.with_file("a.txt", b"A2")
        self.assertEqual(site.read("a.txt"), b"A")
        self.assertEqual(replaced.read("a.txt"), b"A2")

    def test_constructor_copies_input_dict(self):
        files = {"a.txt": b"A"}
        site = Site(files)
        files["a.txt"] = b"mutated"
        files["b.txt"] = b"B"
        self.assertEqual(site.read("a.txt"), b"A")
        self.assertFalse(site.has("b.txt"))

    def test_source_kind_validation(self):
        site = Site({})
        for kind in ("mirror", "fossil", "peer"):
            Source("s", kind, site)
        with self.assertRaises(ValueError):
            Source("s", "stranger", site)

    def test_dataclass_validation(self):
        with self.assertRaises(ValueError):
            Issue("exploded", "index.html", "x", "detail")
        with self.assertRaises(ValueError):
            Patch("delete_file", "x", "s", "mirror", None, "h", 1.0, "r")
        with self.assertRaises(ValueError):
            Patch("restore_file", "x", "s", "mirror", None, "h", 1.5, "r")


class DetectTests(unittest.TestCase):
    def test_healthy_site_has_no_issues(self):
        site = Site(
            {
                "index.html": page(
                    '<a href="about.html">About</a>'
                    '<img src="assets/logo.svg">'
                    '<link href="style.css">'
                    '<script src="app.js"></script>'
                ),
                "about.html": page("hi"),
                "assets/logo.svg": b"<svg/>",
                "style.css": b"css",
                "app.js": b"js",
            }
        )
        self.assertEqual(detect(site), [])

    def test_missing_kinds_by_tag(self):
        site = Site(
            {
                "index.html": page(
                    '<a href="gone.html">gone</a>'
                    '<img src="gone.png">'
                    '<link href="gone.css">'
                    '<script src="gone.js"></script>'
                )
            }
        )
        by_target = {i.target: i.kind for i in detect(site)}
        self.assertEqual(
            by_target,
            {
                "gone.html": "broken_link",
                "gone.png": "missing_asset",
                "gone.css": "missing_asset",
                "gone.js": "missing_asset",
            },
        )

    def test_external_refs_skipped(self):
        site = Site(
            {
                "index.html": page(
                    '<a href="https://example.com/x.html">a</a>'
                    '<a href="http://example.com">b</a>'
                    '<a href="mailto:a@example.com">c</a>'
                    '<a href="tel:+123">d</a>'
                    '<a href="javascript:void(0)">e</a>'
                    '<a href="//cdn.example.com/x.js">f</a>'
                    '<img src="data:image/png;base64,AAAA">'
                    '<script src="//cdn.example.com/app.js"></script>'
                    '<a href="#">top</a><a href="">empty</a>'
                )
            }
        )
        self.assertEqual(detect(site), [])

    def test_relative_resolution_and_query_strip(self):
        site = Site(
            {
                "docs/guide/page.html": page(
                    '<a href="../index.html?v=2">up</a>'
                    '<img src="./pic.png?size=large">'
                    '<a href="/top.html">root</a>'
                    '<a href="sibling.html">sib</a>'
                ),
                "docs/index.html": page("i"),
                "docs/guide/pic.png": b"png",
                "top.html": page("t"),
                "docs/guide/sibling.html": page("s"),
            }
        )
        self.assertEqual(detect(site), [])

    def test_relative_missing_target_is_resolved_path(self):
        site = Site(
            {"docs/page.html": page('<img src="../assets/logo.png">')}
        )
        (issue,) = detect(site)
        self.assertEqual(issue.kind, "missing_asset")
        self.assertEqual(issue.page, "docs/page.html")
        self.assertEqual(issue.target, "assets/logo.png")

    def test_anchor_ok_by_id_and_name(self):
        site = Site(
            {
                "index.html": page(
                    '<a href="about.html#team">team</a>'
                    '<a href="about.html#history">history</a>'
                    '<a href="#local">local</a><h2 id="local">L</h2>'
                ),
                "about.html": page(
                    '<h2 id="team">T</h2><a name="history">H</a>'
                ),
            }
        )
        self.assertEqual(detect(site), [])

    def test_broken_anchor(self):
        site = Site(
            {
                "index.html": page(
                    '<a href="about.html#nope">x</a>'
                    '<a href="#alsono">y</a>'
                ),
                "about.html": page('<h2 id="team">T</h2>'),
            }
        )
        issues = detect(site)
        self.assertEqual([i.kind for i in issues], ["broken_anchor"] * 2)
        self.assertEqual(
            {i.target for i in issues},
            {"about.html#nope", "index.html#alsono"},
        )

    def test_missing_page_with_fragment_is_broken_link_not_anchor(self):
        site = Site({"index.html": page('<a href="gone.html#sec">x</a>')})
        (issue,) = detect(site)
        self.assertEqual(issue.kind, "broken_link")
        self.assertEqual(issue.target, "gone.html")

    def test_fragment_on_non_html_not_anchor_checked(self):
        site = Site(
            {
                "index.html": page('<img src="icon.svg#shape">'),
                "icon.svg": b"<svg/>",
            }
        )
        self.assertEqual(detect(site), [])

    def test_corrupt_asset_from_manifest(self):
        good = b"real logo"
        site = Site(
            {
                "index.html": page('<img src="logo.png">'),
                "logo.png": b"tampered",
            }
        )
        (issue,) = detect(site, manifest={"logo.png": sha(good)})
        self.assertEqual(issue.kind, "corrupt_asset")
        self.assertEqual(issue.target, "logo.png")
        # Matching manifest -> no issue; manifest entry for a missing
        # file is not by itself an issue.
        self.assertEqual(
            detect(site, manifest={"logo.png": sha(b"tampered")}), []
        )
        self.assertEqual(detect(site, manifest={"absent.png": sha(good)}), [])

    def test_deterministic_sorted_deduped(self):
        site = Site(
            {
                "b.html": page(
                    '<a href="gone.html">1</a><a href="gone.html">2</a>'
                ),
                "a.html": page(
                    '<img src="gone.png"><a href="gone.html">x</a>'
                ),
            }
        )
        issues = detect(site)
        keys = [(i.page, i.target, i.kind) for i in issues]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(issues), 3)  # duplicate gone.html on b deduped
        self.assertEqual(detect(site), issues)

    def test_non_html_files_not_parsed(self):
        site = Site({"notes.txt": b'<a href="gone.html">x</a>'})
        self.assertEqual(detect(site), [])


class HealRestoreTests(unittest.TestCase):
    def test_restore_missing_asset_single_source(self):
        site = Site({"index.html": page('<img src="logo.png">')})
        mirror = Source(
            "mirror-1", "mirror", Site({"logo.png": b"LOGO"}, name="m")
        )
        report = heal(site, [mirror])
        self.assertEqual(report.refusals, [])
        (patch,) = report.patches
        self.assertEqual(patch.action, "restore_file")
        self.assertEqual(patch.path, "logo.png")
        self.assertEqual(patch.source_name, "mirror-1")
        self.assertEqual(patch.source_kind, "mirror")
        self.assertIsNone(patch.before_hash)
        self.assertEqual(patch.after_hash, sha(b"LOGO"))
        self.assertEqual(patch.confidence, 1.0)
        self.assertEqual(report.healed.read("logo.png"), b"LOGO")
        self.assertEqual(detect(report.healed), [])

    def test_restore_unanimous_provenance_is_first_source(self):
        site = Site({"index.html": page('<img src="logo.png">')})
        fossil = Source("old", "fossil", Site({"logo.png": b"LOGO"}))
        peer = Source("pal", "peer", Site({"logo.png": b"LOGO"}))
        report = heal(site, [fossil, peer])
        (patch,) = report.patches
        self.assertEqual(patch.source_name, "old")
        self.assertEqual(patch.source_kind, "fossil")
        self.assertEqual(patch.confidence, 1.0)
        self.assertIn("agree", patch.reason)

    def test_conflicting_candidates_no_manifest_refused(self):
        site = Site({"index.html": page('<img src="logo.png">')})
        a = Source("a", "mirror", Site({"logo.png": b"ONE"}))
        b = Source("b", "peer", Site({"logo.png": b"TWO"}))
        report = heal(site, [a, b])
        self.assertEqual(report.patches, [])
        (refusal,) = report.refusals
        self.assertEqual(refusal.issue.kind, "missing_asset")
        self.assertIn("conflict", refusal.reason)
        self.assertFalse(report.healed.has("logo.png"))

    def test_manifest_selects_among_conflicting_candidates(self):
        site = Site({"index.html": page('<img src="logo.png">')})
        wrong = Source("wrong", "peer", Site({"logo.png": b"WRONG"}))
        right = Source("right", "mirror", Site({"logo.png": b"RIGHT"}))
        also_right = Source("also", "fossil", Site({"logo.png": b"RIGHT"}))
        report = heal(
            site,
            [wrong, right, also_right],
            manifest={"logo.png": sha(b"RIGHT")},
        )
        (patch,) = report.patches
        # First source supplying the manifest-matching bytes.
        self.assertEqual(patch.source_name, "right")
        self.assertEqual(patch.confidence, 1.0)
        self.assertIn("manifest", patch.reason)
        self.assertEqual(report.healed.read("logo.png"), b"RIGHT")

    def test_manifest_mismatch_refused_even_if_unanimous(self):
        site = Site({"index.html": page('<img src="logo.png">')})
        a = Source("a", "mirror", Site({"logo.png": b"POISON"}))
        b = Source("b", "peer", Site({"logo.png": b"POISON"}))
        report = heal(site, [a, b], manifest={"logo.png": sha(b"GOOD")})
        self.assertEqual(report.patches, [])
        (refusal,) = report.refusals
        self.assertIn("manifest", refusal.reason)
        self.assertFalse(report.healed.has("logo.png"))

    def test_corrupt_asset_restored_from_manifest_match(self):
        site = Site(
            {
                "index.html": page('<img src="logo.png">'),
                "logo.png": b"tampered",
            }
        )
        mirror = Source("m", "mirror", Site({"logo.png": b"GOOD"}))
        report = heal(site, [mirror], manifest={"logo.png": sha(b"GOOD")})
        (patch,) = report.patches
        self.assertEqual(patch.before_hash, sha(b"tampered"))
        self.assertEqual(patch.after_hash, sha(b"GOOD"))
        self.assertEqual(report.healed.read("logo.png"), b"GOOD")

    def test_corrupt_asset_no_matching_candidate_refused(self):
        site = Site(
            {
                "index.html": page('<img src="logo.png">'),
                "logo.png": b"tampered",
            }
        )
        mirror = Source("m", "mirror", Site({"logo.png": b"ALSO-BAD"}))
        report = heal(site, [mirror], manifest={"logo.png": sha(b"GOOD")})
        self.assertEqual(report.patches, [])
        (refusal,) = report.refusals
        self.assertEqual(refusal.issue.kind, "corrupt_asset")
        self.assertEqual(report.healed.read("logo.png"), b"tampered")

    def test_corrupt_asset_no_sources_refused(self):
        site = Site({"logo.png": b"tampered"})
        report = heal(site, [], manifest={"logo.png": sha(b"GOOD")})
        self.assertEqual(report.patches, [])
        self.assertEqual(len(report.refusals), 1)

    def test_missing_asset_absent_everywhere_refused(self):
        site = Site({"index.html": page('<img src="logo.png">')})
        other = Source("m", "mirror", Site({"other.png": b"X"}))
        report = heal(site, [other])
        self.assertEqual(report.patches, [])
        (refusal,) = report.refusals
        self.assertIn("invent", refusal.reason)

    def test_broken_link_restored_when_source_has_page(self):
        site = Site({"index.html": page('<a href="about.html">A</a>')})
        fossil = Source(
            "fossil", "fossil", Site({"about.html": page("about")})
        )
        report = heal(site, [fossil])
        (patch,) = report.patches
        self.assertEqual(patch.action, "restore_file")
        self.assertEqual(patch.path, "about.html")
        self.assertEqual(detect(report.healed), [])

    def test_one_restore_resolves_many_pages(self):
        site = Site(
            {
                "a.html": page('<img src="logo.png">'),
                "b.html": page('<img src="logo.png">'),
            }
        )
        mirror = Source("m", "mirror", Site({"logo.png": b"LOGO"}))
        report = heal(site, [mirror])
        self.assertEqual(len(report.issues), 2)
        self.assertEqual(len(report.patches), 1)
        self.assertEqual(report.stats()["repaired"], 2)
        self.assertEqual(report.stats()["repair_rate"], 1.0)


class HealRewriteTests(unittest.TestCase):
    def test_rewrite_link_unique_basename_in_site(self):
        site = Site(
            {
                "index.html": page(
                    '<a href="old/guide.html">Guide</a> keep me'
                ),
                "docs/guide.html": page("guide"),
            }
        )
        report = heal(site, [])
        (patch,) = report.patches
        self.assertEqual(patch.action, "rewrite_link")
        self.assertEqual(patch.path, "index.html")
        self.assertEqual(patch.confidence, 0.6)
        self.assertIn("docs/guide.html", patch.reason)
        self.assertIn("guess", patch.reason)
        healed_html = report.healed.read("index.html").decode()
        self.assertIn('href="docs/guide.html"', healed_html)
        self.assertIn("keep me", healed_html)
        self.assertEqual(detect(report.healed), [])

    def test_rewrite_link_relative_from_subdirectory(self):
        site = Site(
            {
                "docs/deep/page.html": page(
                    "<a href='../old/guide.html#top'>G</a>"
                ),
                "docs/guide.html": page('<h1 id="top">G</h1>'),
            }
        )
        report = heal(site, [])
        (patch,) = report.patches
        self.assertEqual(patch.action, "rewrite_link")
        healed_html = report.healed.read("docs/deep/page.html").decode()
        self.assertIn("href='../guide.html#top'", healed_html)
        self.assertEqual(detect(report.healed), [])

    def test_rewrite_link_candidate_only_in_source_is_copied(self):
        site = Site(
            {"index.html": page('<a href="old/guide.html">Guide</a>')}
        )
        peer = Source(
            "pal", "peer", Site({"docs/guide.html": page("guide")})
        )
        report = heal(site, [peer])
        (patch,) = report.patches
        self.assertEqual(patch.action, "rewrite_link")
        self.assertEqual(patch.source_name, "pal")
        self.assertEqual(patch.source_kind, "peer")
        self.assertTrue(report.healed.has("docs/guide.html"))
        self.assertEqual(detect(report.healed), [])

    def test_rewrite_link_no_basename_match_refused(self):
        site = Site(
            {
                "index.html": page('<a href="vanished.html">V</a>'),
                "other.html": page("o"),
            }
        )
        report = heal(site, [])
        self.assertEqual(report.patches, [])
        (refusal,) = report.refusals
        self.assertEqual(refusal.issue.kind, "broken_link")
        self.assertIn("basename", refusal.reason)

    def test_rewrite_link_ambiguous_basename_refused(self):
        site = Site(
            {
                "index.html": page('<a href="old/guide.html">G</a>'),
                "docs/guide.html": page("d"),
                "blog/guide.html": page("b"),
            }
        )
        report = heal(site, [])
        self.assertEqual(report.patches, [])
        (refusal,) = report.refusals
        self.assertIn("ambiguous", refusal.reason)
        self.assertIn("docs/guide.html", refusal.reason)
        self.assertIn("blog/guide.html", refusal.reason)

    def test_same_candidate_path_in_site_and_source_not_ambiguous(self):
        site = Site(
            {
                "index.html": page('<a href="old/guide.html">G</a>'),
                "docs/guide.html": page("d"),
            }
        )
        mirror = Source(
            "m", "mirror", Site({"docs/guide.html": page("d")})
        )
        report = heal(site, [mirror])
        (patch,) = report.patches
        self.assertEqual(patch.action, "rewrite_link")

    def test_rewrite_preserves_page_text_and_other_hrefs(self):
        original = page(
            '<a href="https://example.com">ext</a>'
            '<a href="old/guide.html">Guide</a>'
            "<p>Some <em>meaningful</em> text.</p>"
        )
        site = Site(
            {"index.html": original, "docs/guide.html": page("g")}
        )
        report = heal(site, [])
        healed = report.healed.read("index.html")
        self.assertEqual(
            healed, original.replace(b"old/guide.html", b"docs/guide.html")
        )
        (patch,) = report.patches
        self.assertEqual(patch.before_hash, sha(original))
        self.assertEqual(patch.after_hash, sha(healed))


class HealRefusalAndReportTests(unittest.TestCase):
    def test_broken_anchor_always_refused(self):
        site = Site(
            {
                "index.html": page('<a href="about.html#team">T</a>'),
                "about.html": page("no anchors here"),
            }
        )
        # Even a source whose about.html has the anchor does not get
        # used: anchors are semantic, never invented or retargeted.
        mirror = Source(
            "m",
            "mirror",
            Site({"about.html": page('<h2 id="team">T</h2>')}),
        )
        report = heal(site, [mirror])
        self.assertEqual(report.patches, [])
        (refusal,) = report.refusals
        self.assertEqual(refusal.issue.kind, "broken_anchor")
        self.assertIn("semantic", refusal.reason)
        self.assertEqual(
            report.healed.read("about.html"), site.read("about.html")
        )

    def test_input_site_unchanged(self):
        site = Site(
            {
                "index.html": page(
                    '<img src="logo.png"><a href="old/g.html">g</a>'
                ),
                "docs/g.html": page("g"),
            }
        )
        before = site.files
        mirror = Source("m", "mirror", Site({"logo.png": b"LOGO"}))
        report = heal(site, [mirror])
        self.assertEqual(site.files, before)
        self.assertFalse(site.has("logo.png"))
        self.assertTrue(report.healed.has("logo.png"))
        self.assertEqual(len(report.patches), 2)

    def test_stats_mixed_outcome(self):
        site = Site(
            {
                "index.html": page(
                    '<img src="logo.png">'
                    '<a href="about.html#nope">anchor</a>'
                    '<img src="gone.png">'
                ),
                "about.html": page("a"),
            }
        )
        mirror = Source("m", "mirror", Site({"logo.png": b"LOGO"}))
        report = heal(site, [mirror])
        self.assertIsInstance(report, HealReport)
        stats = report.stats()
        self.assertEqual(stats["issues"], 3)
        self.assertEqual(stats["repaired"], 1)
        self.assertEqual(stats["refused"], 2)
        self.assertAlmostEqual(stats["repair_rate"], 1 / 3)

    def test_stats_healthy_site(self):
        report = heal(Site({"index.html": page("hi")}), [])
        self.assertEqual(
            report.stats(),
            {
                "issues": 0,
                "repaired": 0,
                "refused": 0,
                "repair_rate": 1.0,
            },
        )

    def test_every_issue_is_patched_or_refused(self):
        site = Site(
            {
                "index.html": page(
                    '<img src="a.png"><img src="b.png">'
                    '<a href="old/c.html">c</a>'
                    '<a href="index.html#nope">anchor</a>'
                ),
                "docs/c.html": page("c"),
            }
        )
        mirror = Source("m", "mirror", Site({"a.png": b"A"}))
        report = heal(site, [mirror])
        self.assertEqual(
            report.stats()["repaired"] + report.stats()["refused"],
            len(report.issues),
        )
        for refusal in report.refusals:
            self.assertIsInstance(refusal, Refusal)
            self.assertTrue(refusal.reason)
        for patch in report.patches:
            self.assertIsInstance(patch, Patch)
            self.assertTrue(patch.reason)
            self.assertTrue(patch.source_name)

    def test_heal_is_deterministic(self):
        site = Site(
            {
                "index.html": page(
                    '<img src="logo.png"><a href="old/g.html">g</a>'
                ),
                "docs/g.html": page("g"),
            }
        )
        mirror = Source("m", "mirror", Site({"logo.png": b"LOGO"}))
        first = heal(site, [mirror])
        second = heal(site, [mirror])
        self.assertEqual(first.issues, second.issues)
        self.assertEqual(first.patches, second.patches)
        self.assertEqual(first.refusals, second.refusals)
        self.assertEqual(first.healed, second.healed)


if __name__ == "__main__":
    unittest.main()
