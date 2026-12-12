"""Self-Healing Web core: detect broken links/assets and heal them.

A site is a dict of site-relative POSIX paths to bytes.  ``detect`` parses
HTML pages for internal references and reports broken links, missing or
corrupt assets and broken anchors.  ``heal`` repairs what it can prove is
correct -- bytes restored from mirrors/fossils/peers only when the
candidates are unanimous or a manifest hash selects them, and a moved-page
link rewritten only when exactly one file anywhere shares its basename.
Everything else is a :class:`Refusal` with the reason stated: meaning is
never silently rewritten and bytes are never guessed.

Python standard library only; no network.
"""

from __future__ import annotations

import hashlib
import posixpath
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote

__all__ = [
    "Site",
    "Source",
    "Issue",
    "Patch",
    "Refusal",
    "HealReport",
    "detect",
    "heal",
]

SOURCE_KINDS = frozenset({"mirror", "fossil", "peer"})
ISSUE_KINDS = frozenset(
    {"broken_link", "missing_asset", "corrupt_asset", "broken_anchor"}
)
PATCH_ACTIONS = frozenset({"restore_file", "rewrite_link"})

# tag -> attribute holding the reference we collect
_REF_ATTRS = {"a": "href", "img": "src", "link": "href", "script": "src"}

_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")


def _normalise_path(path: str) -> str:
    """Normalise a site-relative POSIX path (no leading ``/`` or ``./``)."""
    p = path.strip().replace("\\", "/")
    p = p.lstrip("/")
    while p.startswith("./"):
        p = p[2:]
    if p in ("", "."):
        return ""
    normalised = posixpath.normpath(p)
    return "" if normalised == "." else normalised


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Site:
    """An immutable snapshot of a site: ``{path: bytes}`` plus a name.

    Paths are site-relative POSIX (``index.html``, ``assets/logo.svg``)
    with no leading ``/``.  The constructor copies the mapping, so later
    mutation of the caller's dict cannot change the site.
    """

    def __init__(self, files: dict[str, bytes], name: str = "site") -> None:
        self.name = name
        self._files: dict[str, bytes] = {}
        for path, data in files.items():
            key = _normalise_path(path)
            if not key:
                raise ValueError(f"empty site path: {path!r}")
            if isinstance(data, str):
                data = data.encode("utf-8")
            self._files[key] = bytes(data)

    @property
    def files(self) -> dict[str, bytes]:
        """A copy of the path -> bytes mapping."""
        return dict(self._files)

    def has(self, path: str) -> bool:
        return _normalise_path(path) in self._files

    def read(self, path: str) -> bytes:
        """Bytes at ``path``; raises ``KeyError`` if absent."""
        key = _normalise_path(path)
        try:
            return self._files[key]
        except KeyError:
            raise KeyError(path) from None

    def paths(self) -> list[str]:
        """All paths, sorted."""
        return sorted(self._files)

    def with_file(self, path: str, data: bytes) -> "Site":
        """A copy of this site with ``path`` added/replaced."""
        files = dict(self._files)
        files[_normalise_path(path)] = data
        return Site(files, name=self.name)

    def hash(self, path: str) -> str:
        """sha256 hex digest of the file at ``path``."""
        return _sha256(self.read(path))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Site):
            return NotImplemented
        return self.name == other.name and self._files == other._files

    def __repr__(self) -> str:
        return f"Site(name={self.name!r}, files={len(self._files)})"


@dataclass
class Source:
    """A place healable bytes may come from: a mirror, fossil or peer."""

    name: str
    kind: str
    site: Site

    def __post_init__(self) -> None:
        if self.kind not in SOURCE_KINDS:
            raise ValueError(
                f"source kind must be one of {sorted(SOURCE_KINDS)}, "
                f"got {self.kind!r}"
            )


@dataclass(frozen=True)
class Issue:
    """One detected problem.  ``page`` is where it was found (``""`` for
    site-wide manifest corruption); ``target`` is the resolved site path
    it points at (with ``#fragment`` for a broken anchor)."""

    kind: str
    page: str
    target: str
    detail: str

    def __post_init__(self) -> None:
        if self.kind not in ISSUE_KINDS:
            raise ValueError(
                f"issue kind must be one of {sorted(ISSUE_KINDS)}, "
                f"got {self.kind!r}"
            )


@dataclass(frozen=True)
class Patch:
    """One applied repair, with provenance.

    ``path`` is the file the patch changed (the restored file, or the
    page whose href was rewritten).  ``before_hash`` is ``None`` when the
    file was absent before the patch.
    """

    action: str
    path: str
    source_name: str
    source_kind: str
    before_hash: str | None
    after_hash: str
    confidence: float
    reason: str

    def __post_init__(self) -> None:
        if self.action not in PATCH_ACTIONS:
            raise ValueError(
                f"patch action must be one of {sorted(PATCH_ACTIONS)}, "
                f"got {self.action!r}"
            )
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence out of range: {self.confidence!r}")


@dataclass(frozen=True)
class Refusal:
    """An issue heal deliberately did not repair, and why."""

    issue: Issue
    reason: str


@dataclass
class HealReport:
    """Outcome of :func:`heal`: issues found, patches applied, refusals,
    and the healed site (the input site is never modified)."""

    issues: list[Issue]
    patches: list[Patch]
    refusals: list[Refusal]
    healed: Site

    def stats(self) -> dict:
        """Counts plus repair rate.

        ``repaired`` counts issues resolved (one restore can resolve the
        same missing file referenced from several pages), so
        ``repair_rate`` is 1.0 when every issue was repaired -- and,
        vacuously, when there were no issues at all.
        """
        total = len(self.issues)
        refused = len(self.refusals)
        repaired = max(0, total - refused)
        return {
            "issues": total,
            "repaired": repaired,
            "refused": refused,
            "repair_rate": (repaired / total) if total else 1.0,
        }


class _PageParser(HTMLParser):
    """Collect references (a/img/link/script) and anchor names (id/name)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str]] = []  # (tag, raw attribute value)
        self.anchors: set[str] = set()

    def _handle(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        wanted = _REF_ATTRS.get(tag)
        seen_ref = False
        for attr, value in attrs:
            if value is None:
                continue
            if attr in ("id", "name") and value:
                self.anchors.add(value)
            elif wanted is not None and attr == wanted and not seen_ref:
                # Browsers honour the first occurrence of an attribute.
                seen_ref = True
                self.refs.append((tag, value))

    def handle_starttag(self, tag, attrs):
        self._handle(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self._handle(tag, attrs)


def _parse_page(site: Site, path: str) -> _PageParser:
    parser = _PageParser()
    text = site.read(path).decode("utf-8", errors="surrogateescape")
    parser.feed(text)
    parser.close()
    return parser


def _is_html(path: str) -> bool:
    return path.lower().endswith(".html")


def _resolve(page: str, raw: str) -> tuple[str, str] | None:
    """Resolve a raw reference to ``(site_path, fragment)``.

    Returns ``None`` for references we never check: external schemes
    (http:, https:, mailto:, tel:, data:, javascript:, ...),
    protocol-relative ``//host/...``, and empty / bare ``#`` / bare query
    references to the page itself.  The query string is stripped; a
    fragment-only reference resolves to the page itself.
    """
    ref = raw.strip()
    if not ref or ref == "#":
        return None
    if ref.startswith("//") or _SCHEME_RE.match(ref):
        return None
    path_part, _, fragment = ref.partition("#")
    path_part = path_part.split("?", 1)[0]
    fragment = unquote(fragment)
    if not path_part:
        # "#section" or "?query" -- points at the page itself.  Only an
        # anchor is checkable; a bare query is not an issue.
        if fragment:
            return page, fragment
        return None
    decoded = unquote(path_part)
    if decoded.startswith("/"):
        resolved = _normalise_path(decoded)
    else:
        page_dir = posixpath.dirname(page)
        joined = posixpath.join(page_dir, decoded) if page_dir else decoded
        resolved = posixpath.normpath(joined)
    if resolved in ("", "."):
        return None
    return resolved, fragment


def detect(site: Site, manifest: dict[str, str] | None = None) -> list[Issue]:
    """Find broken links, missing/corrupt assets and broken anchors.

    ``manifest`` optionally maps paths to expected sha256 hex digests; an
    existing file whose hash differs is a ``corrupt_asset``.  Issues are
    deduplicated and sorted by ``(page, target, kind)``.
    """
    issues: set[Issue] = set()
    anchor_cache: dict[str, set[str]] = {}

    def anchors_of(path: str) -> set[str]:
        if path not in anchor_cache:
            anchor_cache[path] = _parse_page(site, path).anchors
        return anchor_cache[path]

    for page in site.paths():
        if not _is_html(page):
            continue
        for tag, raw in _parse_page(site, page).refs:
            resolved = _resolve(page, raw)
            if resolved is None:
                continue
            target, fragment = resolved
            if not site.has(target):
                if tag == "a":
                    issues.add(
                        Issue(
                            "broken_link",
                            page,
                            target,
                            f"<a href={raw!r}> points at missing page "
                            f"'{target}'",
                        )
                    )
                else:
                    issues.add(
                        Issue(
                            "missing_asset",
                            page,
                            target,
                            f"<{tag}> references missing file '{target}'",
                        )
                    )
            elif fragment and _is_html(target):
                if fragment not in anchors_of(target):
                    issues.add(
                        Issue(
                            "broken_anchor",
                            page,
                            f"{target}#{fragment}",
                            f"anchor '#{fragment}' not found in "
                            f"'{target}' (no matching id= or name=)",
                        )
                    )

    if manifest:
        for path, expected in manifest.items():
            key = _normalise_path(path)
            if site.has(key):
                actual = site.hash(key)
                if actual != expected.strip().lower():
                    issues.add(
                        Issue(
                            "corrupt_asset",
                            "",
                            key,
                            f"'{key}' hash {actual} does not match "
                            f"manifest sha256 {expected.strip().lower()}",
                        )
                    )

    return sorted(issues, key=lambda i: (i.page, i.target, i.kind))


def _candidates(
    sources: list[Source], path: str
) -> list[tuple[Source, bytes]]:
    return [(s, s.site.read(path)) for s in sources if s.site.has(path)]


def _choose_restore(
    target: str,
    candidates: list[tuple[Source, bytes]],
    expected_hash: str | None,
) -> tuple[tuple[Source, bytes, str] | None, str]:
    """Pick restore bytes unambiguously, or explain the refusal.

    Returns ``((source, data, reason), "")`` on success and
    ``(None, refusal_reason)`` otherwise.  Provenance is the first
    source, in given order, supplying the chosen bytes.
    """
    if not candidates:
        return None, (
            f"no source contains '{target}'; refusing to invent bytes"
        )
    if expected_hash is not None:
        for source, data in candidates:
            if _sha256(data) == expected_hash:
                return (
                    source,
                    data,
                    f"restored '{target}' from {source.name} "
                    f"({source.kind}); bytes verified against manifest "
                    f"sha256 {expected_hash}",
                ), ""
        offered = ", ".join(
            f"{s.name} ({s.kind}, sha256 {_sha256(d)})"
            for s, d in candidates
        )
        return None, (
            f"no candidate for '{target}' matches manifest sha256 "
            f"{expected_hash} (offered: {offered}); refusing to guess bytes"
        )
    distinct = {data for _, data in candidates}
    if len(distinct) == 1:
        source, data = candidates[0]
        if len(candidates) == 1:
            agreement = "the only candidate source"
        else:
            agreement = (
                f"all {len(candidates)} candidate sources agree "
                f"byte-for-byte"
            )
        return (
            source,
            data,
            f"restored '{target}' from {source.name} ({source.kind}); "
            f"{agreement}",
        ), ""
    offered = ", ".join(
        f"{s.name} ({s.kind}, sha256 {_sha256(d)})" for s, d in candidates
    )
    return None, (
        f"candidates for '{target}' conflict and no manifest hash "
        f"selects one (offered: {offered}); ambiguous provenance, "
        f"refusing to guess"
    )


_A_TAG_RE = re.compile(r"<a\b[^>]*>", re.IGNORECASE)
_HREF_RE = re.compile(
    r"(?P<prefix>\bhref\s*=\s*)"
    r"(?:\"(?P<dq>[^\"]*)\"|'(?P<sq>[^']*)'|(?P<uq>[^\s\"'>]+))",
    re.IGNORECASE,
)


def _rewrite_hrefs(page: str, data: bytes, target: str, new_path: str) -> bytes:
    """Rewrite every ``<a href>`` in ``page`` resolving to ``target`` so it
    points at ``new_path`` instead, preserving query/fragment and every
    other byte of the page."""
    text = data.decode("utf-8", errors="surrogateescape")
    page_dir = posixpath.dirname(page)
    relative = posixpath.relpath(new_path, start=page_dir or ".")

    def fix_tag(match: re.Match) -> str:
        tag = match.group(0)

        def fix_href(href_match: re.Match) -> str:
            raw = (
                href_match.group("dq")
                if href_match.group("dq") is not None
                else href_match.group("sq")
                if href_match.group("sq") is not None
                else href_match.group("uq")
            )
            resolved = _resolve(page, raw)
            if resolved is None or resolved[0] != target:
                return href_match.group(0)
            # Preserve any query/fragment suffix of the original href.
            suffix = ""
            rest = raw.strip()
            for sep in ("?", "#"):
                idx = rest.find(sep)
                if idx != -1:
                    suffix = rest[idx:]
                    break
            new_value = relative + suffix
            if href_match.group("dq") is not None:
                return f'{href_match.group("prefix")}"{new_value}"'
            if href_match.group("sq") is not None:
                return f"{href_match.group('prefix')}'{new_value}'"
            return f"{href_match.group('prefix')}{new_value}"

        return _HREF_RE.sub(fix_href, tag, count=1)

    return _A_TAG_RE.sub(fix_tag, text).encode(
        "utf-8", errors="surrogateescape"
    )


def heal(
    site: Site,
    sources: list[Source],
    manifest: dict[str, str] | None = None,
) -> HealReport:
    """Detect issues in ``site`` and repair the provably repairable ones.

    Missing/corrupt files are restored from ``sources`` only when the
    candidates are unanimous or a manifest hash selects the bytes.  A
    broken link whose target exists nowhere is rewritten only when
    exactly one file in site+sources shares its basename (confidence
    0.6, a labelled guess).  Broken anchors and every ambiguous case are
    refusals.  The input site is unchanged; the healed site is a copy
    with the patches applied.
    """
    sources = list(sources)
    manifest_map = (
        {_normalise_path(p): h.strip().lower() for p, h in manifest.items()}
        if manifest
        else {}
    )
    issues = detect(site, manifest=manifest_map or None)

    healed_files = site.files
    patches: list[Patch] = []
    refusals: list[Refusal] = []

    # Basename index over site+sources for moved-page guesses: distinct
    # paths, provenance = first place (site, then sources in order) the
    # path was seen.
    basename_index: dict[str, dict[str, tuple[str, str, bytes]]] = {}

    def index_site(name: str, kind: str, holder: Site) -> None:
        for path in holder.paths():
            slot = basename_index.setdefault(posixpath.basename(path), {})
            slot.setdefault(path, (name, kind, holder.read(path)))

    index_site(site.name, "site", site)
    for source in sources:
        index_site(source.name, source.kind, source.site)

    # Group restore-eligible issues by target so one restore resolves
    # every page referencing the same missing/corrupt file.
    restore_groups: dict[str, list[Issue]] = {}
    for issue in issues:
        if issue.kind == "broken_anchor":
            refusals.append(
                Refusal(
                    issue,
                    "broken anchor is semantic damage; refusing to "
                    "invent content or retarget the link",
                )
            )
        elif issue.kind == "corrupt_asset":
            restore_groups.setdefault(issue.target, []).append(issue)
        elif _candidates(sources, issue.target):
            restore_groups.setdefault(issue.target, []).append(issue)
        elif issue.kind == "missing_asset":
            refusals.append(
                Refusal(
                    issue,
                    f"no source contains '{issue.target}'; refusing to "
                    f"invent asset bytes",
                )
            )
        # broken_link absent everywhere: handled below, per page.

    for target in sorted(restore_groups):
        group = restore_groups[target]
        chosen, refusal_reason = _choose_restore(
            target,
            _candidates(sources, target),
            manifest_map.get(target),
        )
        if chosen is None:
            refusals.extend(Refusal(issue, refusal_reason) for issue in group)
            continue
        source, data, reason = chosen
        before = _sha256(healed_files[target]) if target in healed_files else None
        healed_files[target] = data
        patches.append(
            Patch(
                action="restore_file",
                path=target,
                source_name=source.name,
                source_kind=source.kind,
                before_hash=before,
                after_hash=_sha256(data),
                confidence=1.0,
                reason=reason,
            )
        )

    # Broken links whose target is absent from site and every source:
    # rewrite only on a unique basename match, else refuse.
    for issue in issues:
        if issue.kind != "broken_link":
            continue
        if issue.target in restore_groups:
            continue  # restored (or refused) above
        basename = posixpath.basename(issue.target)
        matches = basename_index.get(basename, {})
        if len(matches) != 1:
            if not matches:
                reason = (
                    f"'{issue.target}' is absent everywhere and no file "
                    f"shares its basename '{basename}'; cannot guess a "
                    f"destination"
                )
            else:
                reason = (
                    f"'{issue.target}' is absent everywhere and "
                    f"{len(matches)} files share its basename "
                    f"'{basename}' ({', '.join(sorted(matches))}); "
                    f"ambiguous guess, refusing to rewrite"
                )
            refusals.append(Refusal(issue, reason))
            continue
        (candidate_path, (src_name, src_kind, candidate_data)), = (
            matches.items()
        )
        page_data = healed_files[issue.page]
        new_page = _rewrite_hrefs(
            issue.page, page_data, issue.target, candidate_path
        )
        copied = candidate_path not in healed_files
        if copied:
            # The guessed destination only exists in a source; bring its
            # bytes along so the rewritten link actually resolves.
            healed_files[candidate_path] = candidate_data
        healed_files[issue.page] = new_page
        reason = (
            f"guessed moved target: '{issue.target}' is absent "
            f"everywhere; the only file sharing its basename "
            f"'{basename}' is '{candidate_path}' in {src_name} "
            f"({src_kind}); rewrote href in '{issue.page}'"
        )
        if copied:
            reason += f" and copied '{candidate_path}' into the healed site"
        patches.append(
            Patch(
                action="rewrite_link",
                path=issue.page,
                source_name=src_name,
                source_kind=src_kind,
                before_hash=_sha256(page_data),
                after_hash=_sha256(new_page),
                confidence=0.6,
                reason=reason,
            )
        )

    # Deterministic report order regardless of processing order.
    issue_order = {issue: i for i, issue in enumerate(issues)}
    refusals.sort(key=lambda r: issue_order[r.issue])
    # Patches stay in application order (restores by target, then link
    # rewrites in issue order) so before/after hashes chain correctly
    # when several rewrites touch the same page.

    return HealReport(
        issues=issues,
        patches=patches,
        refusals=refusals,
        healed=Site(healed_files, name=site.name),
    )
