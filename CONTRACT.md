# CONTRACT — Self-Healing Web (binding for all slices)

Sites repair themselves: broken links/assets detected, healed from
mirrors/fossils/peers, repairs proposed as patches with provenance.
Never silently rewrites meaning. Python stdlib only. MIT.

## Package `healweb` (Slice A owns)
Public API (exact names):
- `Site(files: dict[str, bytes], name: str = "site")` — paths are
  site-relative POSIX (`index.html`, `assets/logo.svg`), no leading `/`.
  Methods: `has(path)`, `read(path) -> bytes`, `paths() -> list[str]`,
  `with_file(path, data) -> Site` (copy), `hash(path) -> str` (sha256 hex).
- `Source(name: str, kind: str, site: Site)` — kind in
  {"mirror", "fossil", "peer"}.
- `Issue(kind, page, target, detail)` dataclass; kind in
  {"broken_link", "missing_asset", "corrupt_asset", "broken_anchor"}.
- `Patch(action, path, source_name, source_kind, before_hash, after_hash,
  confidence, reason)` dataclass; action in
  {"restore_file", "rewrite_link"}. `before_hash` None if file absent.
- `Refusal(issue, reason)` dataclass.
- `HealReport(issues, patches, refusals, healed: Site)` with
  `stats() -> dict` keys: issues, repaired, refused, repair_rate.
- `detect(site, manifest=None) -> list[Issue]`
  - Parse HTML pages (`.html`) with html.parser; collect `a[href]`,
    `img[src]`, `link[href]`, `script[src]`.
  - Internal refs only: skip schemes (http:, https:, mailto:, tel:,
    data:, javascript:) and protocol-relative `//`.
  - Resolve relative to page dir; strip query; fragment checked as
    anchor against `id=`/`name=` in target page -> broken_anchor.
  - Missing target: `a` -> broken_link; img/link/script -> missing_asset.
  - `manifest: dict[path, sha256hex]` optional: existing file whose hash
    differs -> corrupt_asset.
  - Deterministic order: sorted by (page, target, kind); dedupe identical.
- `heal(site, sources, manifest=None) -> HealReport`
  - For missing/corrupt file: candidates = sources containing exact path.
    Restore only if unambiguous: all candidates byte-identical, OR a
    manifest hash selects exactly one candidate. Patch provenance =
    first source (in given order) supplying the chosen bytes.
  - Broken link whose target is absent everywhere: if exactly one file
    in site+sources shares the target basename, propose rewrite_link
    patch (rewrite href in page) with confidence < 1.0 and reason
    naming the guess; if 0 or >1 basename matches -> Refusal.
  - Broken anchor: always Refusal (semantic; never invent content).
  - Corrupt asset with no candidate matching manifest hash -> Refusal
    (never guess bytes). Missing file with conflicting candidates and
    no manifest -> Refusal (ambiguous provenance).
  - Never modify page text content except href rewrite in rewrite_link.
  - healed Site = site + applied patches; input site unchanged.
  - confidence: 1.0 manifest-verified or unanimous; rewrite_link 0.6.
- `__init__.py` re-exports all names above.

## Slice B owns: SPEC.md, bench/, bin/heal, tests/test_bench.py, tests/test_cli.py
- SPEC.md RFC-style (explicitly not IETF): health checks, repair
  provenance, refusal cases, patch format, security (poisoned mirror,
  meaning-preservation), honest limits.
- `bench/benchmark.py`: seeded broken-site generator (deterministic,
  labelled synthetic): healthy site -> inject breakages (delete asset,
  corrupt asset, rename page breaking links, delete page, break anchor,
  ambiguous duplicate basename). Ground truth recorded. Runs heal(),
  reports repair_rate, false_repair_rate (patch whose result differs
  from ground-truth healthy bytes / total patches), refusal correctness,
  mean time-to-heal. Writes bench/results.json. Must import real healweb;
  if healweb absent (parallel slice), generator/stats unit tests still
  pass and benchmark main() exits 2 with clear message — integration
  regenerates real results. No fabricated numbers committed.
- `bin/heal` CLI (executable, exit 0/2/1): `demo` (seeded site, heal,
  print report), `bench` (run benchmark), `check <dir>` (detect issues
  in a directory of files). No credentials, no network.

## Slice C owns: web/, index.html, tests/test_demo.py
- `index.html` at repo root redirects/links to `web/` (Pages root).
- `web/index.html` + `web/heal.js` (+ style inline or web/style.css):
  self-contained, zero external resources. Demo: a small site rendered
  with broken image/link/anchor; "Run health check" -> issues listed in
  words; "Heal" -> patches applied with provenance labels, asset/link
  visibly repaired, anchor refused with reason shown. Loading state
  first, keyboard support, reduced-motion respected, status in words
  not colour alone, honest label: in-browser simulation mirroring the
  Python rules, seeded breakage.
- tests/test_demo.py: files exist, no external http(s) resources,
  honest label present, refusal case present in JS data.

## Rules for all
- Tests: `python -m unittest discover -s tests` green on 3.10 + 3.12.
  Each slice adds only its own test files; do not edit other slices' files.
- No network in code/tests. No credentials. No backdating.
- Branch per slice: slice-a-core, slice-b-spec-bench, slice-c-demo.
  Push via ~/workspace/ci-healer-tools/api_push.py <clone> <branch>
  self-healing-web. Open PR against main. Merge only after green CI
  (coordinator merges).
