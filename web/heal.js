"use strict";
/*
 * Self-Healing Web demo — in-browser simulation mirroring the Python rules
 * in CONTRACT.md (detect/heal in the healweb package). Seeded breakage only:
 * no network, no fetching, nothing uploaded. Issue kinds, patch actions,
 * source kinds, confidences and the refusal rule below match the contract:
 *   kinds:   broken_link | missing_asset | corrupt_asset | broken_anchor
 *   actions: restore_file | rewrite_link | refusal
 *   sources: mirror | fossil | peer
 *   confidence: 1.0 manifest-verified or unanimous; rewrite_link 0.6.
 */

var SEEDED_ISSUES = [
  {
    kind: "missing_asset",
    page: "index.html",
    target: "assets/logo.svg",
    detail: "index.html references assets/logo.svg, which is absent from the site.",
    disposition: "patch",
    action: "restore_file",
    path: "assets/logo.svg",
    source_name: "mirror-eu",
    source_kind: "mirror",
    confidence: 1.0,
    reason: "mirror-eu and fossil-2024 both hold assets/logo.svg and the copies are " +
      "byte-identical (unanimous), so the restore is unambiguous. Provenance: first " +
      "source supplying the chosen bytes."
  },
  {
    kind: "corrupt_asset",
    page: "index.html",
    target: "assets/banner.svg",
    detail: "assets/banner.svg exists but its sha256 differs from the manifest.",
    disposition: "patch",
    action: "restore_file",
    path: "assets/banner.svg",
    source_name: "fossil-2024",
    source_kind: "fossil",
    confidence: 1.0,
    reason: "The manifest hash selects exactly one candidate: the fossil-2024 copy. " +
      "A mirror copy exists but does not match the manifest, so it is not used — " +
      "bytes are never guessed."
  },
  {
    kind: "broken_link",
    page: "index.html",
    target: "menu.html",
    detail: "index.html links to menu.html, which is absent from the site and from every source.",
    disposition: "patch",
    action: "rewrite_link",
    path: "index.html",
    rewrite_to: "pages/menu.html",
    source_name: "peer-harbour",
    source_kind: "peer",
    confidence: 0.6,
    reason: "Exactly one file in site+sources shares the basename menu.html: " +
      "pages/menu.html (seen in peer-harbour's index). This is a guess, labelled " +
      "as one — confidence 0.6, never 1.0. Only the href is rewritten; page text " +
      "is untouched."
  },
  {
    kind: "broken_anchor",
    page: "index.html",
    target: "index.html#opening-hours",
    detail: "index.html links to #opening-hours, but no element with id=\"opening-hours\" exists.",
    disposition: "refusal",
    action: "refusal",
    reason: "Refused: a broken anchor is semantic damage. The opening-hours section " +
      "was deleted, and its words cannot be recovered from a mirror of bytes. " +
      "The healer never invents content or silently rewrites meaning — a human " +
      "must restore or remove the section."
  }
];

var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function delay(ms) {
  return new Promise(function (resolve) {
    window.setTimeout(resolve, reducedMotion ? 0 : ms);
  });
}

function el(id) { return document.getElementById(id); }

var state = "loading"; // loading -> broken -> checked -> healing -> healed

function setStatus(text) { el("status").textContent = text; }

function kindLabel(kind) {
  return {
    missing_asset: "Missing asset",
    corrupt_asset: "Corrupt asset",
    broken_link: "Broken link",
    broken_anchor: "Broken anchor"
  }[kind] || kind;
}

function renderIssues() {
  var list = el("issues");
  list.textContent = "";
  SEEDED_ISSUES.forEach(function (issue, i) {
    var li = document.createElement("li");
    li.className = "issue";
    li.id = "issue-" + i;
    li.dataset.state = "detected";

    var h = document.createElement("h3");
    var badge = document.createElement("span");
    badge.className = "badge badge-detected";
    badge.dataset.role = "state-badge";
    badge.textContent = "DETECTED";
    h.appendChild(badge);
    h.appendChild(document.createTextNode(
      kindLabel(issue.kind) + ": " + issue.target));
    li.appendChild(h);

    var detail = document.createElement("p");
    detail.textContent = issue.detail;
    li.appendChild(detail);

    var outcome = document.createElement("p");
    outcome.dataset.role = "outcome";
    outcome.textContent = "Not healed yet.";
    li.appendChild(outcome);

    list.appendChild(li);
  });
  el("report-empty").hidden = true;
}

function applyToSite(issue) {
  if (issue.kind === "missing_asset") { swapAsset("asset-logo"); }
  if (issue.kind === "corrupt_asset") { swapAsset("asset-banner"); }
  if (issue.kind === "broken_link") {
    var link = el("link-menu");
    link.setAttribute("href", issue.rewrite_to);
    link.classList.remove("is-broken");
    el("link-menu-note").innerHTML =
      '<span class="badge badge-repaired">REPAIRED</span> href rewritten to ' +
      "<code>pages/menu.html</code> (guess, confidence 0.6 — click to preview)";
  }
  if (issue.kind === "broken_anchor") {
    el("link-hours-note").innerHTML =
      '<span class="badge badge-refused">REFUSED</span> left exactly as found — ' +
      "the missing section’s words cannot be invented";
  }
}

function swapAsset(id) {
  var box = el(id);
  box.querySelector("[data-broken]").hidden = true;
  box.querySelector("[data-fixed]").hidden = false;
}

function unswapAsset(id) {
  var box = el(id);
  box.querySelector("[data-broken]").hidden = false;
  box.querySelector("[data-fixed]").hidden = true;
}

async function runCheck() {
  if (state !== "broken") { return; }
  state = "checking";
  el("btn-check").disabled = true;
  setStatus("Running health check: parsing pages, resolving references, verifying manifest hashes…");
  await delay(700);
  renderIssues();
  state = "checked";
  el("btn-heal").disabled = false;
  el("btn-reset").disabled = false;
  setStatus("Health check complete: " + SEEDED_ISSUES.length +
    " issues found. Press Heal to apply patches with provenance.");
  el("btn-heal").focus();
}

async function runHeal() {
  if (state !== "checked") { return; }
  state = "healing";
  el("btn-heal").disabled = true;
  el("btn-reset").disabled = true;
  var repaired = 0;
  var refused = 0;

  for (var i = 0; i < SEEDED_ISSUES.length; i++) {
    var issue = SEEDED_ISSUES[i];
    setStatus("Healing " + (i + 1) + " of " + SEEDED_ISSUES.length + ": " +
      kindLabel(issue.kind).toLowerCase() + " " + issue.target + "…");
    await delay(650);

    var li = el("issue-" + i);
    var badge = li.querySelector('[data-role="state-badge"]');
    var outcome = li.querySelector('[data-role="outcome"]');

    if (issue.disposition === "patch") {
      repaired += 1;
      li.dataset.state = "repaired";
      badge.className = "badge badge-repaired";
      badge.textContent = "REPAIRED";
      outcome.innerHTML = "";
      var prov = document.createElement("span");
      prov.className = "provenance";
      prov.textContent = "Patch: " + issue.action + " " + issue.path +
        " · source " + issue.source_name + " (kind: " + issue.source_kind + ")" +
        " · confidence " + issue.confidence.toFixed(1) + ". ";
      outcome.appendChild(prov);
      outcome.appendChild(document.createTextNode(issue.reason));
      applyToSite(issue);
    } else {
      refused += 1;
      li.dataset.state = "refused";
      badge.className = "badge badge-refused";
      badge.textContent = "REFUSED";
      outcome.textContent = issue.reason;
      applyToSite(issue);
    }
  }

  var summary = el("summary");
  summary.hidden = false;
  summary.textContent = "HealReport: " + SEEDED_ISSUES.length + " issues, " +
    repaired + " repaired, " + refused + " refused, repair rate " +
    Math.round((repaired / SEEDED_ISSUES.length) * 100) + "%. " +
    "The refused anchor stays broken on purpose — that is the feature.";
  state = "healed";
  el("btn-reset").disabled = false;
  setStatus("Healing complete: " + repaired + " repaired, " + refused +
    " refused with reason shown.");
  el("btn-reset").focus();
}

function resetDemo() {
  state = "broken";
  unswapAsset("asset-logo");
  unswapAsset("asset-banner");
  var link = el("link-menu");
  link.setAttribute("href", "menu.html");
  link.classList.add("is-broken");
  el("link-menu-note").innerHTML =
    '<span class="badge badge-broken">BROKEN — broken link</span> points at ' +
    "<code>menu.html</code>, which is not on this site";
  el("link-hours-note").innerHTML =
    '<span class="badge badge-broken">BROKEN — broken anchor</span> no element ' +
    'with <code>id="opening-hours"</code> exists';
  el("menu-preview").hidden = true;
  el("issues").textContent = "";
  el("report-empty").hidden = false;
  el("summary").hidden = true;
  el("btn-check").disabled = false;
  el("btn-heal").disabled = true;
  el("btn-reset").disabled = true;
  setStatus("Breakage reseeded. Press Run health check.");
}

async function boot() {
  el("link-menu").classList.add("is-broken");
  el("link-hours").classList.add("is-broken");
  // Loading state first, then the seeded broken site.
  await delay(800);
  el("loading").hidden = true;
  el("site").hidden = false;
  state = "broken";
  el("btn-check").disabled = false;
  setStatus("Seeded site loaded with breakage. Press Run health check.");
}

el("btn-check").addEventListener("click", runCheck);
el("btn-heal").addEventListener("click", runHeal);
el("btn-reset").addEventListener("click", resetDemo);

el("link-menu").addEventListener("click", function (event) {
  event.preventDefault();
  if (state === "healed" || state === "healing") {
    el("menu-preview").hidden = false;
    setStatus("Rewritten link target pages/menu.html shown as a simulated preview.");
  } else {
    setStatus("That link is broken: menu.html is not on this site. Run the health check, then Heal.");
  }
});

el("link-hours").addEventListener("click", function (event) {
  event.preventDefault();
  setStatus(state === "healed"
    ? "Still broken, deliberately: healing was refused for this anchor. See the report for the reason."
    : "That anchor is broken: no opening-hours section exists.");
});

boot();
