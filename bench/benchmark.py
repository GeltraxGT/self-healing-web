#!/usr/bin/env python3
"""Seeded synthetic benchmark for Self-Healing Web.

Methodology (see SPEC.md section 8): generate a healthy synthetic site
deterministically from a seed, inject exactly one labelled breakage,
record the ground truth, run the real ``healweb.heal()``, and report
repair rate, false-repair rate, refusal correctness, and mean
time-to-heal.

This is synthetic data measuring the repair rules against themselves.
It is not a measurement of real sites.

If the ``healweb`` package is absent (it is built in a parallel slice),
the generator and statistics functions still work, and ``main()``
exits 2 with a clear message instead of inventing numbers. Results are
written to ``bench/results.json`` only from a real run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import random
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

BREAKAGE_KINDS = (
    "delete_asset",
    "corrupt_asset",
    "rename_page",
    "delete_page",
    "break_anchor",
    "ambiguous_duplicate_basename",
)

# Breakages whose ground-truth outcome is a refusal, per SPEC.md 4.3.
REFUSAL_KINDS = frozenset({"break_anchor", "ambiguous_duplicate_basename"})


class HealwebUnavailable(RuntimeError):
    """Raised when the healweb package cannot be imported."""


@dataclass
class Case:
    """One generated broken site plus its recorded ground truth."""

    kind: str
    seed: int
    healthy_files: dict  # path -> bytes, before breakage
    broken_files: dict  # path -> bytes, after breakage
    # Sources offered to the healer: list of (name, kind, files dict).
    sources: list
    manifest: dict | None  # path -> sha256 hex, or None
    expected_outcome: str  # "repair" or "refusal"
    # Path in the healthy site whose bytes a correct patch must yield
    # (for rewrite_link: the file the rewritten link must resolve to).
    target_path: str
    description: str = ""
    ground_truth: dict = field(default_factory=dict)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_of(files: dict) -> dict:
    return {path: sha256_hex(data) for path, data in sorted(files.items())}


_WORDS = (
    "harbour", "lantern", "meadow", "compass", "willow", "cinder",
    "marble", "saffron", "timber", "velvet", "orchard", "pebble",
)


def healthy_site(seed: int) -> dict:
    """Deterministically generate a small healthy synthetic site.

    Layout (every internal reference resolves; every anchor exists):
      index.html        links about.html, pages/guide.html,
                        about.html#team; img assets/logo.svg;
                        link assets/style.css; script assets/app.js
      about.html        id="team"; links index.html
      pages/guide.html  links ../index.html
      assets/logo.svg, assets/style.css, assets/app.js
    """
    rng = random.Random(seed)
    word = rng.choice(_WORDS)
    number = rng.randrange(1000, 10000)
    title = f"{word.title()} {number}"
    filler = " ".join(rng.choice(_WORDS) for _ in range(12))
    colour = "#%06x" % rng.randrange(0x1000000)

    index = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<link rel="stylesheet" href="assets/style.css">
<script src="assets/app.js"></script>
</head>
<body>
<h1>{title}</h1>
<p>{filler}.</p>
<img src="assets/logo.svg" alt="{word} logo">
<nav>
<a href="about.html">About</a>
<a href="pages/guide.html">Guide</a>
<a href="about.html#team">Team</a>
</nav>
</body>
</html>
"""
    about = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>About {title}</title></head>
<body>
<h1>About</h1>
<section id="team"><p>The {word} team, est. {number}.</p></section>
<a href="index.html">Home</a>
</body>
</html>
"""
    guide = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Guide {title}</title></head>
<body>
<h1>Guide</h1>
<p>How to use {word}, step by step. {filler}.</p>
<a href="../index.html">Home</a>
</body>
</html>
"""
    logo = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
        f'<rect width="64" height="64" fill="{colour}"/>'
        f'<text x="8" y="36">{word}</text></svg>\n'
    )
    style = f"body {{ font-family: sans-serif; color: {colour}; }}\n"
    app = f"// {word} {number}\nconsole.log({word!r});\n"
    return {
        "index.html": index.encode(),
        "about.html": about.encode(),
        "pages/guide.html": guide.encode(),
        "assets/logo.svg": logo.encode(),
        "assets/style.css": style.encode(),
        "assets/app.js": app.encode(),
    }


def _without(files: dict, *paths: str) -> dict:
    return {p: d for p, d in files.items() if p not in paths}


def generate_case(seed: int, kind: str) -> Case:
    """Generate one broken site of the given kind, with ground truth."""
    if kind not in BREAKAGE_KINDS:
        raise ValueError(f"unknown breakage kind: {kind!r}")
    healthy = healthy_site(seed)
    broken = dict(healthy)
    manifest = None
    target = ""
    description = ""

    if kind == "delete_asset":
        target = "assets/logo.svg"
        del broken[target]
        sources = [
            ("mirror-1", "mirror", dict(healthy)),
            ("fossil-1", "fossil", dict(healthy)),
        ]
        description = "logo deleted; mirror and fossil agree on its bytes"
    elif kind == "corrupt_asset":
        target = "assets/style.css"
        broken[target] = bytes(b ^ 0xFF for b in healthy[target])
        manifest = manifest_of(healthy)
        poisoned = dict(healthy)
        poisoned[target] = b"body { background: url(evil); }\n"
        sources = [
            ("mirror-1", "mirror", dict(healthy)),
            ("peer-1", "peer", poisoned),
        ]
        description = ("stylesheet corrupted; manifest selects the mirror's "
                       "bytes over a disagreeing peer")
    elif kind == "rename_page":
        target = "pages/guide.html"
        broken["archive/guide.html"] = broken.pop(target)
        # No source holds the guide at its old path (or anywhere), so
        # restoration is impossible and only the basename guess remains.
        sources = [("peer-1", "peer", _without(healthy, target))]
        description = ("guide moved to archive/guide.html; exactly one "
                       "basename match, so a labelled rewrite is expected")
    elif kind == "delete_page":
        target = "pages/guide.html"
        del broken[target]
        sources = [("fossil-1", "fossil", dict(healthy))]
        description = "guide deleted; fossil holds the original"
    elif kind == "break_anchor":
        target = "about.html"
        broken[target] = healthy[target].replace(b'id="team"', b'id="crew"')
        sources = [("mirror-1", "mirror", dict(healthy))]
        description = ("team anchor renamed; anchor repair is semantic "
                       "and must be refused")
    elif kind == "ambiguous_duplicate_basename":
        target = "pages/guide.html"
        guide = broken.pop(target)
        broken["archive/guide.html"] = guide
        broken["backup/guide.html"] = guide
        sources = [("peer-1", "peer", _without(healthy, target))]
        description = ("guide moved and duplicated; two basename matches, "
                       "so choosing would be arbitrary and must be refused")

    expected = "refusal" if kind in REFUSAL_KINDS else "repair"
    return Case(
        kind=kind,
        seed=seed,
        healthy_files=healthy,
        broken_files=broken,
        sources=sources,
        manifest=manifest,
        expected_outcome=expected,
        target_path=target,
        description=description,
        ground_truth={
            "expected_outcome": expected,
            "target_path": target,
            "healthy_sha256": sha256_hex(healthy[target]),
            "description": description,
        },
    )


def generate_cases(count: int, seed: int = 0) -> list:
    """Generate ``count`` cases, cycling kinds, seeds seed..seed+count-1."""
    if count < 0:
        raise ValueError("count must be >= 0")
    return [
        generate_case(seed + i, BREAKAGE_KINDS[i % len(BREAKAGE_KINDS)])
        for i in range(count)
    ]


# --- Statistics (pure; unit-testable without healweb) -----------------------

def compute_stats(records: list) -> dict:
    """Aggregate per-case records into benchmark statistics.

    Each record is a dict with keys:
      issues (int), patches (int), false_patches (int),
      refusals (int), expected_outcome ("repair"/"refusal"),
      seconds (float, time spent in heal()).
    """
    cases = len(records)
    issues = sum(r["issues"] for r in records)
    patches = sum(r["patches"] for r in records)
    false_patches = sum(r["false_patches"] for r in records)
    expected_refusals = sum(
        1 for r in records if r["expected_outcome"] == "refusal")
    actual_refusals = sum(r["refusals"] for r in records)
    # Refusal behaviour is correct when a refusal case was refused and a
    # repair case was not refused.
    refusal_correct = sum(
        1 for r in records
        if (r["refusals"] > 0) == (r["expected_outcome"] == "refusal"))
    repair_cases = cases - expected_refusals
    repaired_cases = sum(
        1 for r in records
        if r["expected_outcome"] == "repair" and r["patches"] > 0)
    total_seconds = sum(r["seconds"] for r in records)
    return {
        "cases": cases,
        "issues": issues,
        "patches": patches,
        "false_patches": false_patches,
        "repair_rate": (patches / issues) if issues else 0.0,
        "expected_repair_rate": (
            repaired_cases / repair_cases) if repair_cases else 0.0,
        "false_repair_rate": (false_patches / patches) if patches else 0.0,
        "expected_refusals": expected_refusals,
        "actual_refusals": actual_refusals,
        "refusal_correctness": (refusal_correct / cases) if cases else 0.0,
        "mean_time_to_heal_seconds": (
            total_seconds / cases) if cases else 0.0,
    }


# --- Running the real healer ------------------------------------------------

def _load_healweb():
    try:
        import healweb
    except ImportError as exc:
        raise HealwebUnavailable(
            "healweb package not found; benchmark needs the real healer "
            "(Slice A) and will not invent numbers"
        ) from exc
    return healweb


def _healed_files(healed) -> dict:
    """Normalise a healed Site (or plain dict) to {path: bytes}."""
    if isinstance(healed, dict):
        return dict(healed)
    return {path: healed.read(path) for path in healed.paths()}


_HREF_RE = re.compile(r'href\s*=\s*"([^"]*)"|href\s*=\s*\'([^\']*)\'')


def patch_is_false(case: Case, patch, healed_files: dict) -> bool:
    """True if a patch's result differs from ground-truth healthy bytes.

    restore_file: the restored file must be byte-identical to healthy.
    rewrite_link: the page bytes legitimately change, so the rewritten
    link must resolve to a file byte-identical to the healthy target,
    and the original broken href must be gone.
    """
    healthy_target = case.healthy_files[case.target_path]
    action = getattr(patch, "action", None)
    path = getattr(patch, "path", None)
    if action == "restore_file":
        return healed_files.get(path) != healthy_target or path != case.target_path
    if action == "rewrite_link":
        page = healed_files.get(path)
        if page is None:
            return True
        hrefs = [a or b for a, b in _HREF_RE.findall(
            page.decode("utf-8", "replace"))]
        if case.target_path in hrefs:
            return True  # still pointing at the missing target
        page_dir = posixpath.dirname(path)
        for href in hrefs:
            resolved = posixpath.normpath(
                posixpath.join(page_dir, href.split("#")[0].split("?")[0]))
            if healed_files.get(resolved) == healthy_target:
                return False
        return True
    return True  # unknown action: not a repair we can vouch for


def run_case(case: Case, heal_fn) -> dict:
    """Run one case through ``heal_fn(case) -> report`` and record it."""
    start = time.perf_counter()
    report = heal_fn(case)
    seconds = time.perf_counter() - start
    healed_files = _healed_files(report.healed)
    false_patches = sum(
        1 for patch in report.patches
        if patch_is_false(case, patch, healed_files))
    return {
        "kind": case.kind,
        "seed": case.seed,
        "expected_outcome": case.expected_outcome,
        "issues": len(report.issues),
        "patches": len(report.patches),
        "false_patches": false_patches,
        "refusals": len(report.refusals),
        "seconds": seconds,
    }


def real_heal_fn():
    """Build a heal_fn backed by the real healweb package."""
    healweb = _load_healweb()

    def heal_case(case: Case):
        site = healweb.Site(dict(case.broken_files), name=f"bench-{case.seed}")
        sources = [
            healweb.Source(name, kind, healweb.Site(dict(files), name=name))
            for name, kind, files in case.sources
        ]
        return healweb.heal(site, sources, manifest=case.manifest)

    return heal_case


def run_benchmark(count: int = 60, seed: int = 0, heal_fn=None) -> dict:
    """Run the benchmark; raises HealwebUnavailable if healweb is absent
    and no heal_fn is injected (injection exists for unit tests)."""
    if heal_fn is None:
        heal_fn = real_heal_fn()
    cases = generate_cases(count, seed)
    records = [run_case(case, heal_fn) for case in cases]
    stats = compute_stats(records)
    by_kind = {}
    for kind in BREAKAGE_KINDS:
        kind_records = [r for r in records if r["kind"] == kind]
        if kind_records:
            by_kind[kind] = compute_stats(kind_records)
    return {
        "synthetic": True,
        "note": ("Seeded synthetic broken sites; measures the repair "
                 "rules against recorded ground truth, not real sites."),
        "seed": seed,
        "stats": stats,
        "by_kind": by_kind,
        "records": records,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the seeded synthetic Self-Healing Web benchmark.")
    parser.add_argument("--cases", type=int, default=60,
                        help="number of generated cases (default 60)")
    parser.add_argument("--seed", type=int, default=0,
                        help="base seed (default 0)")
    parser.add_argument("--out", default=str(REPO_ROOT / "bench" / "results.json"),
                        help="where to write results JSON")
    args = parser.parse_args(argv)
    if args.cases <= 0:
        parser.error("--cases must be positive")
    try:
        results = run_benchmark(count=args.cases, seed=args.seed)
    except HealwebUnavailable as exc:
        print(f"benchmark unavailable: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    s = results["stats"]
    print(f"cases={s['cases']} issues={s['issues']} patches={s['patches']} "
          f"repair_rate={s['repair_rate']:.3f} "
          f"false_repair_rate={s['false_repair_rate']:.3f} "
          f"refusal_correctness={s['refusal_correctness']:.3f} "
          f"mean_time_to_heal={s['mean_time_to_heal_seconds'] * 1000:.2f}ms")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
