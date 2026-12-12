# Self-Healing Web

Sites repair themselves: broken links and assets are detected, healed
from mirrors, fossils or peers, and every repair is a patch with
provenance. Meaning is never silently rewritten — semantic damage is
refused, with the reason stated.

**Live demo:** https://geltraxgt.github.io/self-healing-web/
(in-browser simulation of the Python rules, seeded breakage — see
[Honest limits](#honest-limits))

![Broken seeded site before healing](docs/screenshots/demo.png)

![Healed site: patches with provenance, broken anchor refused](docs/screenshots/healed.png)

![Broken → health check → healed, with the anchor refused](docs/screenshots/heal.gif)

## How it works

Three verbs: **detect**, **heal**, **refuse**.

- **Detect** — `detect(site, manifest=None)` parses every HTML page
  (`a[href]`, `img[src]`, `link[href]`, `script[src]`), follows internal
  references only, and reports four issue kinds: `broken_link`,
  `missing_asset`, `corrupt_asset` (bytes whose sha256 differs from an
  optional manifest), and `broken_anchor` (a `#fragment` with no matching
  `id=`/`name=` in the target page). Order is deterministic; duplicates
  are collapsed.
- **Heal** — `heal(site, sources, manifest=None)` tries to repair each
  issue from the supplied sources, each a `Source(name, kind, site)` with
  kind `mirror`, `fossil` or `peer`:
  - A missing or corrupt file is restored (`restore_file`) only when the
    repair is unambiguous: every source holding that exact path agrees
    byte-for-byte, or a manifest hash selects exactly one candidate.
  - A broken link whose target is absent everywhere is rewritten
    (`rewrite_link`) only when exactly one file in site+sources shares
    the target's basename. That is a guess, and it is labelled one:
    confidence **0.6**, never 1.0. Only the `href` changes; page text is
    never touched.
  - Every patch carries **provenance**: action, path, source name and
    kind, before/after sha256, confidence (1.0 for manifest-verified or
    unanimous restores), and a human-readable reason. The input site is
    not mutated; the healed site is a copy with patches applied.
- **Refuse** — anything that would require inventing meaning or guessing
  bytes is refused, with the reason stated: broken anchors (always —
  the missing section's words cannot be recovered from a mirror of
  bytes), ambiguous basename matches (0 or >1), conflicting candidate
  bytes with no manifest to arbitrate, and corrupt assets no candidate
  can verify against the manifest. A refusal is a first-class result in
  the `HealReport`, not an error.

The full rules — health checks, patch format, refusal cases, security
(poisoned mirrors, meaning preservation), benchmark methodology — are in
[SPEC.md](SPEC.md) (RFC-style, explicitly not an IETF document). The
binding slice contract is [CONTRACT.md](CONTRACT.md).

## Quickstart

Python 3.10+, standard library only, no network, no credentials.

```bash
git clone https://github.com/GeltraxGT/self-healing-web.git
cd self-healing-web

./bin/heal demo            # seeded broken sites: detect, heal, refuse
./bin/heal check path/to/site   # health-check a directory (exit 1 if issues)
./bin/heal bench           # seeded benchmark -> bench/results.json
python -m unittest discover -s tests
```

Or use the package directly:

```python
from healweb import Site, Source, detect, heal

site = Site({
    "index.html": b'<img src="assets/logo.svg"><a href="about.html#team">Team</a>',
    "about.html": b"<h1>About</h1>",
}, name="bakery")
mirror = Source("mirror-eu", "mirror", Site({"assets/logo.svg": b"<svg>...</svg>"}))

print(detect(site))
report = heal(site, [mirror])
print(report.stats())
# {'issues': 2, 'repaired': 1, 'refused': 1, 'repair_rate': 0.5}
for patch in report.patches:
    print(patch.action, patch.path, patch.source_name, patch.source_kind, patch.confidence)
# restore_file assets/logo.svg mirror-eu mirror 1.0
for refusal in report.refusals:
    print("REFUSED", refusal.issue.kind, refusal.reason)
# REFUSED broken_anchor broken anchor is semantic damage; refusing to invent content or retarget the link
print("healed has logo:", report.healed.has("assets/logo.svg"))  # True
```

## Benchmark

`bench/benchmark.py` generates seeded synthetic broken sites (healthy
site → one injected breakage, ground truth recorded), runs the real
`heal()`, and writes [bench/results.json](bench/results.json). A *false
repair* is a patch whose result differs from the ground-truth healthy
bytes. Numbers below are from the committed `bench/results.json` run
(seed 0, 60 cases); timings vary by machine, outcomes are deterministic.

Overall: **60 cases, 60 issues, 40 patches, 0 false patches,
repair_rate 0.667, false_repair_rate 0.000, refusal correctness 1.000
(20/20 expected refusals), mean time-to-heal 0.76 ms.**

The overall repair rate is 40/60 by design: one third of the cases
(broken anchor, ambiguous duplicate basename) *should* be refused, and
all 20 were. Every repairable case (40/40) was repaired, and no repair
was false.

| Breakage | Cases | Patches | Repair rate | False-repair rate | Refusal correctness | Mean time-to-heal |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| delete_asset | 10 | 10 | 1.000 | 0.000 | 1.000 | 0.96 ms |
| corrupt_asset | 10 | 10 | 1.000 | 0.000 | 1.000 | 0.79 ms |
| rename_page | 10 | 10 | 1.000 | 0.000 | 1.000 | 0.78 ms |
| delete_page | 10 | 10 | 1.000 | 0.000 | 1.000 | 0.59 ms |
| break_anchor | 10 | 0 | 0.000 (refusal expected) | 0.000 | 1.000 | 0.64 ms |
| ambiguous_duplicate_basename | 10 | 0 | 0.000 (refusal expected) | 0.000 | 1.000 | 0.80 ms |

## Honest limits

- **Seeded breakage.** The benchmark and CLI demo use synthetic sites
  with one injected breakage each and recorded ground truth. They
  measure the repair rules, not performance on real sites.
- **The web demo is a simulation.** `web/` mirrors the Python rules in
  the browser with seeded data; it fetches nothing. The real
  detector/healer is the `healweb` package.
- **Semantic repairs are refused, permanently.** Broken anchors, and
  any damage whose fix would invent or retarget meaning, are never
  repaired — that is the feature, and it caps the repair rate below 1.0
  on purpose.
- **Poisoned-mirror bounds.** Unanimity and manifest hashes bound, but
  do not eliminate, source poisoning: if every source agrees on wrong
  bytes and no manifest exists, the restore is wrong with confidence
  1.0. A manifest is the only ground truth; without one, provenance
  tells you *who* supplied the bytes, not that they are right. See
  SPEC.md §7.1.
- **Scope.** Internal references in HTML only: no external-link
  checking, no CSS/JS reference graphs, no network fetching of mirrors
  (sources are in-memory `Site` objects), no applying patches to disk
  (`bin/heal check` reports; it does not rewrite your files).

## Future work

- Fetch sources over HTTP/IPFS with signature verification, so mirrors
  and peers are real rather than in-memory.
- Signed manifests as a first-class publishing step, closing the
  poisoned-mirror gap above.
- CSS `url()` / JS import reference extraction in `detect`.
- Patch application to a directory with dry-run diff and rollback.
- Multi-issue sites in the benchmark (interacting breakages), and a
  corpus of real archived sites with known breakage.

## Layout

- `healweb/` — core package (`Site`, `Source`, `detect`, `heal`)
- `bin/heal` — CLI: `demo`, `bench`, `check <dir>`
- `bench/` — seeded benchmark + `results.json`
- `web/` — self-contained demo page (zero external resources)
- `tests/` — 86 tests, `python -m unittest discover -s tests`
- `SPEC.md` — specification; `CONTRACT.md` — slice contract

MIT licensed. See [LICENSE](LICENSE).
