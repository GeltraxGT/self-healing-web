"""Tests for bench/benchmark.py: generator, ground truth, stats.

These pass without the healweb package (parallel slice): the generator
and statistics are pure, and the benchmark's refusal to invent numbers
when healweb is absent is itself tested.
"""

import hashlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import benchmark as bench  # noqa: E402


def healweb_present():
    try:
        import healweb  # noqa: F401
    except ImportError:
        return False
    return True


class TestGenerator(unittest.TestCase):
    def test_deterministic_same_seed(self):
        a = bench.generate_case(7, "delete_asset")
        b = bench.generate_case(7, "delete_asset")
        self.assertEqual(a.healthy_files, b.healthy_files)
        self.assertEqual(a.broken_files, b.broken_files)
        self.assertEqual(a.sources, b.sources)

    def test_different_seeds_differ(self):
        self.assertNotEqual(bench.healthy_site(1), bench.healthy_site(2))

    def test_healthy_site_layout(self):
        files = bench.healthy_site(3)
        for path in ("index.html", "about.html", "pages/guide.html",
                     "assets/logo.svg", "assets/style.css", "assets/app.js"):
            self.assertIn(path, files)
        self.assertIn(b'id="team"', files["about.html"])
        self.assertIn(b'href="about.html#team"', files["index.html"])

    def test_all_kinds_generate_with_ground_truth(self):
        for kind in bench.BREAKAGE_KINDS:
            case = bench.generate_case(11, kind)
            self.assertEqual(case.kind, kind)
            self.assertIn(case.expected_outcome, ("repair", "refusal"))
            self.assertEqual(
                case.ground_truth["healthy_sha256"],
                hashlib.sha256(
                    case.healthy_files[case.target_path]).hexdigest())
            self.assertNotEqual(case.broken_files, case.healthy_files)

    def test_refusal_kinds(self):
        for kind in ("break_anchor", "ambiguous_duplicate_basename"):
            self.assertEqual(
                bench.generate_case(0, kind).expected_outcome, "refusal")
        for kind in ("delete_asset", "corrupt_asset", "rename_page",
                     "delete_page"):
            self.assertEqual(
                bench.generate_case(0, kind).expected_outcome, "repair")

    def test_delete_asset_removes_only_logo(self):
        case = bench.generate_case(5, "delete_asset")
        self.assertNotIn("assets/logo.svg", case.broken_files)
        self.assertEqual(
            set(case.healthy_files) - set(case.broken_files),
            {"assets/logo.svg"})
        for _name, _kind, files in case.sources:
            self.assertEqual(files["assets/logo.svg"],
                             case.healthy_files["assets/logo.svg"])

    def test_corrupt_asset_manifest_selects_mirror(self):
        case = bench.generate_case(5, "corrupt_asset")
        target = case.target_path
        self.assertNotEqual(case.broken_files[target],
                            case.healthy_files[target])
        self.assertEqual(
            case.manifest[target],
            hashlib.sha256(case.healthy_files[target]).hexdigest())
        by_name = {name: files for name, _k, files in case.sources}
        self.assertEqual(by_name["mirror-1"][target],
                         case.healthy_files[target])
        self.assertNotEqual(by_name["peer-1"][target],
                            case.healthy_files[target])

    def test_rename_page_single_basename_match(self):
        case = bench.generate_case(5, "rename_page")
        self.assertNotIn("pages/guide.html", case.broken_files)
        self.assertEqual(case.broken_files["archive/guide.html"],
                         case.healthy_files["pages/guide.html"])
        everywhere = list(case.broken_files)
        for _n, _k, files in case.sources:
            everywhere += list(files)
            self.assertNotIn("pages/guide.html", files)
        basenames = [p for p in everywhere if p.endswith("/guide.html")
                     or p == "guide.html"]
        self.assertEqual(basenames, ["archive/guide.html"])

    def test_ambiguous_duplicate_basename_has_two_matches(self):
        case = bench.generate_case(5, "ambiguous_duplicate_basename")
        matches = [p for p in case.broken_files
                   if p.endswith("/guide.html")]
        self.assertEqual(sorted(matches),
                         ["archive/guide.html", "backup/guide.html"])
        for _n, _k, files in case.sources:
            self.assertNotIn("pages/guide.html", files)

    def test_break_anchor_removes_anchor_only(self):
        case = bench.generate_case(5, "break_anchor")
        self.assertNotIn(b'id="team"', case.broken_files["about.html"])
        self.assertIsNone(case.manifest)

    def test_delete_page_fossil_holds_original(self):
        case = bench.generate_case(5, "delete_page")
        self.assertNotIn("pages/guide.html", case.broken_files)
        self.assertEqual(case.sources[0][1], "fossil")
        self.assertEqual(case.sources[0][2]["pages/guide.html"],
                         case.healthy_files["pages/guide.html"])

    def test_generate_cases_cycles_kinds(self):
        cases = bench.generate_cases(12, seed=100)
        self.assertEqual([c.kind for c in cases],
                         list(bench.BREAKAGE_KINDS) * 2)
        self.assertEqual([c.seed for c in cases], list(range(100, 112)))
        self.assertEqual(bench.generate_cases(0), [])
        with self.assertRaises(ValueError):
            bench.generate_cases(-1)
        with self.assertRaises(ValueError):
            bench.generate_case(0, "explode")


class TestStats(unittest.TestCase):
    def records(self):
        return [
            {"issues": 1, "patches": 1, "false_patches": 0, "refusals": 0,
             "expected_outcome": "repair", "seconds": 0.10},
            {"issues": 1, "patches": 1, "false_patches": 1, "refusals": 0,
             "expected_outcome": "repair", "seconds": 0.20},
            {"issues": 1, "patches": 0, "false_patches": 0, "refusals": 1,
             "expected_outcome": "refusal", "seconds": 0.30},
            {"issues": 1, "patches": 1, "false_patches": 0, "refusals": 0,
             "expected_outcome": "refusal", "seconds": 0.40},
        ]

    def test_stats_math(self):
        s = bench.compute_stats(self.records())
        self.assertEqual(s["cases"], 4)
        self.assertEqual(s["issues"], 4)
        self.assertEqual(s["patches"], 3)
        self.assertAlmostEqual(s["repair_rate"], 0.75)
        self.assertAlmostEqual(s["expected_repair_rate"], 1.0)
        self.assertAlmostEqual(s["false_repair_rate"], 1 / 3)
        self.assertEqual(s["expected_refusals"], 2)
        self.assertEqual(s["actual_refusals"], 1)
        # 3 of 4 cases: both repairs unrefused, one refusal refused,
        # one refusal case wrongly patched.
        self.assertAlmostEqual(s["refusal_correctness"], 0.75)
        self.assertAlmostEqual(s["mean_time_to_heal_seconds"], 0.25)

    def test_stats_empty_is_zero_not_division_error(self):
        s = bench.compute_stats([])
        self.assertEqual(s["cases"], 0)
        self.assertEqual(s["repair_rate"], 0.0)
        self.assertEqual(s["false_repair_rate"], 0.0)
        self.assertEqual(s["refusal_correctness"], 0.0)
        self.assertEqual(s["mean_time_to_heal_seconds"], 0.0)


class TestPatchJudgement(unittest.TestCase):
    def test_restore_judged_against_healthy_bytes(self):
        case = bench.generate_case(2, "delete_asset")
        good = SimpleNamespace(action="restore_file",
                               path="assets/logo.svg")
        healed = dict(case.broken_files)
        healed["assets/logo.svg"] = case.healthy_files["assets/logo.svg"]
        self.assertFalse(bench.patch_is_false(case, good, healed))
        healed["assets/logo.svg"] = b"poisoned"
        self.assertTrue(bench.patch_is_false(case, good, healed))

    def test_rewrite_judged_by_resolved_target_bytes(self):
        case = bench.generate_case(2, "rename_page")
        patch = SimpleNamespace(action="rewrite_link", path="index.html")
        healed = dict(case.broken_files)
        healed["index.html"] = healed["index.html"].replace(
            b'href="pages/guide.html"', b'href="archive/guide.html"')
        self.assertFalse(bench.patch_is_false(case, patch, healed))
        # Unrewritten page still points at the missing target: false.
        self.assertTrue(
            bench.patch_is_false(case, patch, dict(case.broken_files)))


class TestBenchmarkEntry(unittest.TestCase):
    def test_run_benchmark_with_injected_healer(self):
        # A stub healer exercising the plumbing/statistics only; no
        # numbers from this are ever committed as results.
        def stub(case):
            if case.expected_outcome == "refusal":
                return SimpleNamespace(
                    issues=[object()], patches=[], refusals=[object()],
                    healed=dict(case.broken_files))
            healed = dict(case.broken_files)
            if case.kind == "rename_page":
                healed["index.html"] = healed["index.html"].replace(
                    b'href="pages/guide.html"',
                    b'href="archive/guide.html"')
                patch = SimpleNamespace(action="rewrite_link",
                                        path="index.html")
            else:
                healed[case.target_path] = case.healthy_files[
                    case.target_path]
                patch = SimpleNamespace(action="restore_file",
                                        path=case.target_path)
            return SimpleNamespace(
                issues=[object()], patches=[patch], refusals=[],
                healed=healed)

        results = bench.run_benchmark(count=12, seed=0, heal_fn=stub)
        self.assertTrue(results["synthetic"])
        s = results["stats"]
        self.assertEqual(s["cases"], 12)
        self.assertEqual(s["false_patches"], 0)
        self.assertAlmostEqual(s["refusal_correctness"], 1.0)
        self.assertAlmostEqual(s["expected_repair_rate"], 1.0)
        self.assertEqual(set(results["by_kind"]), set(bench.BREAKAGE_KINDS))

    def test_main_exits_2_without_healweb(self):
        if healweb_present():
            self.skipTest("healweb present; absence path not applicable")
        self.assertEqual(bench.main(["--cases", "6"]), 2)
        with self.assertRaises(bench.HealwebUnavailable):
            bench.run_benchmark(count=6)


if __name__ == "__main__":
    unittest.main()
