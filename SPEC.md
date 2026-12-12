# Self-Healing Web — Specification

Status: Experimental, version 0.1
Date: 2026-12-12

> This document is written in the style of an RFC for readability. It is
> **not** an IETF RFC, has not been reviewed by the IETF, and carries no
> IETF status or authority. The binding interface for this repository is
> `CONTRACT.md`; where this specification and the contract disagree, the
> contract wins.

## Abstract

A static site can detect some of its own damage — broken internal links,
missing assets, corrupt assets, and broken anchors — and can repair a
subset of that damage from copies held by mirrors, fossils (archived
snapshots), or peers. Every repair is proposed as a *patch* carrying
provenance: which source supplied the bytes, what changed, how confident
the repair is, and why. Damage whose repair would require guessing at
meaning is *refused*, with the reason stated. The system never silently
rewrites meaning.

## 1. Terminology

The key words **MUST**, **MUST NOT**, **SHOULD**, and **MAY** in this
document are to be interpreted as in RFC 2119. (Citing that convention
does not make this document an IETF publication.)

- **Site**: a set of files addressed by site-relative POSIX paths
  (`index.html`, `assets/logo.svg`), with no leading `/`. A site is a
  value: healing produces a new site and MUST NOT mutate the input.
- **Source**: a named copy of (part of) a site, of kind `mirror`
  (a maintained replica), `fossil` (an archived snapshot), or `peer`
  (another holder's copy). Sources are consulted in the order given.
- **Manifest**: an optional mapping `path -> sha256 hex` recording the
  known-good hash of files. A manifest is the only ground truth about
  what a file's bytes *should* be.
- **Issue**: one detected defect (Section 3).
- **Patch**: one proposed/applied repair, with provenance (Section 5).
- **Refusal**: a decision not to repair an issue, with a reason
  (Section 6). A refusal is a successful, reportable outcome, not an
  error.
- **Heal report**: the issues found, the patches applied, the refusals
  issued, and the healed site.

## 2. Model

The reference implementation is the Python package `healweb`
(standard library only). Its public names are fixed by `CONTRACT.md`:
`Site`, `Source`, `Issue`, `Patch`, `Refusal`, `HealReport`, `detect`,
and `heal`. This specification describes behaviour, not internals; any
implementation honouring these rules and that interface conforms.

There is no network access and no credential handling in scope. Sources
are values handed to `heal()` by the caller; fetching them (from a
mirror, an archive, or a peer) is the caller's problem and the caller's
trust decision.

## 3. Health checks (`detect`)

`detect(site, manifest=None)` returns issues in deterministic order —
sorted by `(page, target, kind)`, duplicates removed — so two runs over
the same site produce identical reports.

### 3.1 Reference extraction

For each HTML page (`.html`) in the site, the checker parses the page
(with `html.parser` in the reference implementation) and collects:

- `a[href]`
- `img[src]`
- `link[href]`
- `script[src]`

Only internal references are checked. References with a scheme
(`http:`, `https:`, `mailto:`, `tel:`, `data:`, `javascript:`) and
protocol-relative references (`//host/path`) MUST be skipped: this
system heals its own site, it does not vouch for the rest of the web.

Internal references are resolved relative to the referencing page's
directory. Query strings are stripped before resolution. A fragment
(`#section`) is checked as an anchor (Section 3.3).

### 3.2 Issue kinds

| Kind | Meaning |
|---|---|
| `broken_link` | An `a[href]` target does not exist in the site. |
| `missing_asset` | An `img`/`link`/`script` target does not exist. |
| `corrupt_asset` | The file exists but its sha256 differs from the manifest. |
| `broken_anchor` | The target page exists but has no matching anchor. |

Corruption is only detectable against a manifest. Without one, a file
that exists is assumed to be the file its owner meant, however strange
its bytes look. Implementations MUST NOT invent a notion of corruption
from content sniffing: a "weird-looking" file may be intentional.

### 3.3 Anchors

A fragment is valid if the target page contains an element with a
matching `id=` or `name=` attribute. Otherwise the reference is a
`broken_anchor` issue. A fragment on a missing page is reported as the
missing page (`broken_link`/`missing_asset`), not as an anchor problem:
the page is the primary defect.

## 4. Repair rules (`heal`)

`heal(site, sources, manifest=None)` detects issues, then attempts
repair under exactly the rules below. Anything not permitted here MUST
be refused, not improvised.

### 4.1 Restoring a missing or corrupt file

For a missing or corrupt file at path *P*, the candidates are the
sources containing *P* exactly. Restoration is permitted only when the
choice of bytes is unambiguous:

1. all candidates are byte-identical, **or**
2. a manifest hash for *P* selects exactly one candidate's bytes.

The patch's provenance is the first source, in the order given, that
supplies the chosen bytes. Confidence is 1.0 for manifest-verified or
unanimous restorations.

If candidates disagree and no manifest arbitrates, the repair MUST be
refused (ambiguous provenance). Picking the first, the newest, or the
majority would be a guess dressed as a repair.

### 4.2 Rewriting a broken link

If a broken link's target is absent from the site *and* from every
source (so Section 4.1 cannot restore it), but exactly one file across
site and sources shares the target's basename, the implementation MAY
propose a `rewrite_link` patch: rewrite the `href` in the referencing
page to point at that file. This is the "page was moved, not deleted"
case.

A rewrite is a guess about intent, so it MUST carry confidence below
1.0 (0.6 in the reference implementation) and a reason naming the
guess. If zero or more than one file shares the basename, the repair
MUST be refused: zero means the content is gone, more than one means
choosing would be arbitrary.

Only the `href` attribute value changes. Page text content MUST NOT be
modified by any repair except this attribute rewrite.

### 4.3 What is never repaired

- **Broken anchors** are always refused. An anchor names a place in a
  document's meaning; inventing a section, or retargeting the link to a
  different section, rewrites what the author pointed at.
- **Corrupt assets with no manifest-matching candidate** are refused.
  Bytes are never guessed.
- **Conflicting candidates without a manifest** are refused
  (Section 4.1).
- **Ambiguous basename matches** are refused (Section 4.2).

## 5. Patch format and provenance

A patch records, at minimum:

| Field | Meaning |
|---|---|
| `action` | `restore_file` or `rewrite_link` |
| `path` | Site-relative path the patch acts on (the restored file, or the page whose link is rewritten) |
| `source_name` | Name of the source that supplied the bytes / target |
| `source_kind` | `mirror`, `fossil`, or `peer` |
| `before_hash` | sha256 of the file before the patch, or `None` if absent |
| `after_hash` | sha256 of the file after the patch |
| `confidence` | 1.0 for verified/unanimous; 0.6 for a basename-guess rewrite |
| `reason` | Human-readable explanation, naming any guess |

Provenance is not decoration. It is what lets a site owner audit a
repair after the fact ("the logo came back from the fossil, hash
matches the manifest"), reject a source that keeps supplying bad bytes,
or roll a patch back. A repair that cannot state where its bytes came
from MUST NOT be applied.

The heal report aggregates `issues`, `repaired`, `refused`, and
`repair_rate` (repaired / issues, defined as 0 when there are no
issues). Refusals are counted and listed with reasons, never hidden
inside a single success number.

## 6. Refusals

A refusal pairs the issue with a reason in plain words. Refusals exist
because the alternative — a confident, wrong, silent change — is worse
than visible damage. A broken link tells the truth; a link quietly
retargeted to the wrong page lies. Implementations MUST surface
refusals in every report and user interface, with the same prominence
as patches.

## 7. Security considerations

### 7.1 Poisoned mirrors

A source can lie. A mirror that has been compromised (or a peer that is
simply wrong) can supply bytes that are not the site's bytes. The rules
above bound, but do not eliminate, this risk:

- With a manifest, poisoned bytes are detected: only a candidate whose
  hash matches the manifest may be restored, and a corrupt file with no
  matching candidate is refused rather than "repaired" with poison.
- Without a manifest, unanimity is the only check. If every source is
  poisoned identically, the system will restore poisoned bytes at
  confidence 1.0. Unanimity proves agreement, not truth.
- A single source with no manifest is trusted completely for the files
  it supplies. Callers SHOULD treat adding a source as a trust decision
  and SHOULD prefer manifest-verified healing where a manifest exists.
- Provenance (Section 5) is the mitigation after the fact: every
  restored byte is attributable to a named source, so a poisoned source
  can be identified and dropped, and its patches enumerated.

Callers MUST NOT feed the healer sources they would not trust to serve
the site directly, unless a manifest arbitrates.

### 7.2 Meaning preservation

The central safety property is that healing restores *files*, never
*meaning*:

- Text content is never edited (Section 4.2 permits one attribute).
- Anchors are never invented or retargeted (Section 4.3).
- Ambiguity is refused, not resolved by heuristics (Sections 4.1, 4.2).
- The one genuine guess — basename link rewriting — is labelled with
  sub-1.0 confidence and a reason, so a human can review exactly the
  patches that involved judgement.

An implementation that "helpfully" fixes typos, updates stale content,
or retargets links to topically similar pages is non-conforming, however
good its intentions.

### 7.3 Path safety

Paths are site-relative POSIX paths with no leading `/`. Implementations
that materialise a healed site to disk MUST reject paths that escape the
site root (`../`, absolute paths) rather than writing outside it. The
reference model keeps sites in memory as values, which removes the
question; the CLI's `check` command only reads.

### 7.4 No ambient authority

The healer needs no network and no credentials, and MUST NOT acquire
either. Sources arrive as values; patches leave as values. This keeps
the blast radius of a bug or a poisoned source limited to the site value
handed in.

## 8. Benchmark methodology

`bench/benchmark.py` measures the healer against a seeded, deterministic,
synthetic broken-site generator. It is labelled synthetic because it is:
generated sites with injected breakages and recorded ground truth, not
measurements of real sites.

Each case starts from a generated healthy site, injects exactly one
breakage — delete asset, corrupt asset, rename (move) a page so its
links break, delete page, break an anchor, or create an ambiguous
duplicate basename — and records the ground truth: the healthy bytes,
the expected outcome (repair or refusal), and the sources offered to the
healer. The benchmark then runs the real `heal()` and reports:

- **repair_rate** — repaired issues / total issues detected;
- **false_repair_rate** — patches whose result differs from the
  ground-truth healthy bytes / total patches (for a link rewrite, the
  result is judged by whether the rewritten link resolves to a file
  byte-identical to the healthy target, since the page bytes
  legitimately change);
- **refusal correctness** — fraction of cases whose refusal behaviour
  matches ground truth (refusal cases refused, repair cases not
  refused);
- **mean time-to-heal** — mean wall-clock seconds per `heal()` call.

Results are written to `bench/results.json` only from a real run
against the real `healweb` package. If `healweb` is absent, the
benchmark exits with code 2 and a clear message rather than inventing
numbers. Committed results MUST come from an actual run; fabricated
benchmark numbers are a conformance violation of this specification's
honesty requirements, if not of its letter.

## 9. Honest limits

- **Synthetic benchmark.** Section 8 measures the rules against
  themselves on generated sites. It says nothing about real-world
  breakage distributions, real mirrors, or real content.
- **Detection is shallow.** Only the four reference types in
  Section 3.1 are checked. CSS `url()` references, JavaScript-constructed
  URLs, form actions, `srcset`, and metadata URLs are not detected, so
  damage there is invisible to the healer.
- **Corruption needs a manifest.** Without one, wrong bytes that exist
  are indistinguishable from right bytes (Section 3.2).
- **Unanimity is not truth.** Identically poisoned sources defeat the
  no-manifest path (Section 7.1).
- **Basename rewriting is a guess.** It is right when a page moved and
  wrong when a page was deleted and an unrelated same-named file exists.
  Confidence 0.6 is a label, not a measured probability.
- **Anchors, meaning, and content are out of scope** by design
  (Section 4.3). A site can be fully "healed" by this system and still
  be wrong.
- **No fetching, no scheduling, no deployment.** Sources, triggers, and
  publishing a healed site are the caller's concern (Sections 2, 7.4).

## 10. CLI

`bin/heal` exposes three commands, with no network and no credentials:

- `heal demo` — build a seeded synthetic broken site, heal it, print
  the report (issues, patches with provenance, refusals with reasons).
- `heal bench` — run the Section 8 benchmark and write
  `bench/results.json`.
- `heal check <dir>` — detect issues in a directory of files and print
  them.

Exit codes: `0` success (for `check`, no issues found); `1` issues found
by `check`, or a runtime failure; `2` usage error, or the `healweb`
package is unavailable.

## 11. References

- `CONTRACT.md` in this repository — the binding interface.
- RFC 2119 — requirement keywords (convention only; see the note at the
  top of this document).
