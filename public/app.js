// CiteReady front end: plain JS, no framework, no build step.
//
// Flow: form submit → POST /api/audit → render(audit). Example cards load the same JSON shape
// from /examples, so they work even when the live API is down.
//
// Safety: everything in an audit comes from a third-party page (headings, passages, quotes), so
// it is only ever inserted with textContent / createTextNode via h(). No innerHTML with data.

"use strict";

const $ = (sel, root = document) => root.querySelector(sel);

/** Build an element: h("p", {class: "x", onclick: fn}, "text", child, [more]) */
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, String(v));
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const state = { audit: null, lastRequest: null };

const COMPONENT_LABELS = {
  relevance: "Query relevance",
  structure: "Extractability & structure",
  evidence: "Evidence & specificity",
  credibility: "Credibility signals",
  coverage: "Topic coverage",
};

// Messages for API error codes (PRD §8.6 D). The server's own message is shown underneath.
const ERROR_TITLES = {
  invalid_input: "Check the form", invalid_url: "Check the URL", invalid_scheme: "Use an http or https URL",
  invalid_query: "Check the query", blocked_host: "That address can't be audited", blocked_port: "That port can't be audited",
  page_too_large: "That page is too large", not_html: "That isn't a web page", js_rendered: "This page needs JavaScript to show its content",
  no_main_content: "No readable content found", timeout: "The site was too slow", dns_failed: "That site couldn't be found",
  http_error: "The site returned an error", too_many_redirects: "Too many redirects", bad_redirect: "The site sent a broken redirect",
  fetch_failed: "The page couldn't be fetched", rate_limited: "Too many audits for now", internal_error: "Something went wrong",
  network: "Couldn't reach the audit service",
};
const RETRYABLE = new Set(["timeout", "fetch_failed", "internal_error", "network", "http_error"]);  // not rate_limited: retrying won't help for an hour

// ------------------------------------------------------------ theme

function setupTheme() {
  const btn = $("#theme-toggle");
  const sync = () => {
    const dark = document.documentElement.dataset.theme === "dark";
    btn.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
  };
  btn.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (e) { /* private mode: theme just won't persist */ }
    sync();
  });
  sync();
}

// ------------------------------------------------------------ views

function show(view) {
  for (const id of ["landing", "loading", "results"]) $("#" + id).hidden = id !== view;
}

function setBusy(button, busy, label) {
  button.disabled = busy;
  button.classList.toggle("is-busy", busy);
  if (label) $(".button-label", button).textContent = label;
}

// ------------------------------------------------------------ running an audit

async function runAudit(event) {
  event.preventDefault();
  const url = $("#url").value.trim();
  const query = $("#query").value.trim();
  $("#form-error").hidden = true;
  for (const el of [$("#url"), $("#query")]) el.removeAttribute("aria-invalid");

  if (!/^https?:\/\/\S+$/i.test(url)) return formError({ code: "invalid_url", message: "Enter a full address starting with http:// or https://." }, "#url");
  if (query.length < 3 || query.length > 200) return formError({ code: "invalid_query", message: "The query must be 3–200 characters." }, "#query");

  state.lastRequest = { url, query };
  const button = $("#run-button");
  setBusy(button, true, "Running audit…");
  show("loading");

  try {
    const res = await fetch("/api/audit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, query }),
    });
    let body = null;
    try { body = await res.json(); } catch (e) { /* non-JSON error page */ }
    if ((res.ok || res.status === 503) && body && body.score) {
      render(body);  // a 503 still carries a partial audit; render() shows what was missing
    } else {
      // A 429 comes from the Vercel Firewall rule, not our API, so its body has no code we know.
      const err = res.status === 429
        ? { code: "rate_limited", message: "You've run 5 audits in the last hour, the limit that keeps this free demo within its AI quota. Try again later, or open one of the example reports below." }
        : (body && body.error) || { code: "internal_error", message: `The server answered with HTTP ${res.status}.` };
      show("landing");
      // every other error is about the page at that URL, so put the cursor back there to edit it
      const serviceProblem = ["rate_limited", "internal_error", "network"].includes(err.code);
      formError(err, err.code === "invalid_query" ? "#query" : serviceProblem ? null : "#url");
    }
  } catch (e) {
    show("landing");
    formError({ code: "network", message: "Check your connection and try again." });
  } finally {
    setBusy(button, false, "Run audit");
  }
}

function formError(err, field) {
  const box = $("#form-error");
  box.replaceChildren(
    h("strong", {}, ERROR_TITLES[err.code] || "The audit failed"),
    h("span", {}, err.message || ""),
  );
  if (RETRYABLE.has(err.code) && state.lastRequest) {
    box.append(h("div", {}, h("button", { class: "button button-small", type: "button", onclick: () => $("#audit-form").requestSubmit() }, "Try again")));
  }
  box.hidden = false;
  if (field) {
    if (err.code.startsWith("invalid")) $(field).setAttribute("aria-invalid", "true");  // only malformed input
    $(field).focus();
  }
}

// ------------------------------------------------------------ examples

async function loadExamples() {
  const list = $("#example-list");
  try {
    const res = await fetch("examples/index.json");
    const items = await res.json();
    list.replaceChildren(...items.map((ex) => h("li", {},
      h("button", { class: "example-card", type: "button", onclick: () => openExample(ex.file) },
        h("span", { class: "example-top" },
          h("span", { class: "example-title" }, shortTitle(ex.title)),
          h("span", { class: "example-score", "aria-label": `score ${ex.score} out of 100` }, ex.score)),
        h("span", { class: "example-query" }, `“${ex.query}”`),
        h("span", { class: "example-host" }, hostOf(ex.url))))));
  } catch (e) {
    list.replaceChildren(h("li", { class: "muted small" }, "Examples couldn't be loaded."));
  }
}

async function openExample(file) {
  show("loading");
  try {
    const res = await fetch("examples/" + encodeURIComponent(file));
    render(await res.json());
  } catch (e) {
    show("landing");
    formError({ code: "internal_error", message: "That example couldn't be loaded." });
  }
}

// ------------------------------------------------------------ helpers

function hostOf(url) { try { return new URL(url).host; } catch (e) { return url; } }
function shortTitle(t) { return (t || "Untitled page").split(/\s[|·–-]\s/)[0]; }
function pct(x) { return Math.round((x || 0) * 100) + "%"; }
function fmtPoints(p) { return Number.isInteger(p) ? String(p) : p.toFixed(1); }
function pathText(path) { return path && path.length ? path.join(" › ") : "(no heading)"; }
function pathNodes(path) {
  if (!path || !path.length) return [h("span", {}, "(no heading)")];
  return path.flatMap((p, i) => (i ? [h("span", { class: "path-sep", "aria-hidden": "true" }, "›"), p] : [p]));
}
function band(total) { return total >= 75 ? "Strong readiness" : total >= 50 ? "Fair readiness" : "Weak readiness"; }

function copyButton(getText, label = "Copy") {
  const btn = h("button", { class: "button button-small copy-button", type: "button" },
    $("#copy-icon").content.cloneNode(true), h("span", {}, label));
  btn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(getText());
      $("span", btn).textContent = "Copied";
    } catch (e) {
      $("span", btn).textContent = "Copy failed";
    }
    setTimeout(() => { $("span", btn).textContent = label; }, 1600);
  });
  return btn;
}

function statusCell(status) {
  const map = { pass: ["✓", "Pass"], warn: ["!", "Warn"], fail: ["✕", "Fail"] };
  const [icon, label] = map[status] || ["–", "Not assessed"];
  return h("td", { class: `status-cell status-${status || "na"}` }, h("span", { class: "status-icon", "aria-hidden": "true" }, icon), label);
}

// ------------------------------------------------------------ render

function render(audit) {
  state.audit = audit;
  renderSummary(audit);
  renderNotices(audit);
  renderOverview(audit);
  renderPassages(audit);
  renderFixes(audit);
  renderTechnical(audit);
  selectTab("tab-overview", false);
  $("#docx-error").hidden = true;
  show("results");
  window.scrollTo({ top: 0 });
  $("#result-title").setAttribute("tabindex", "-1");
  $("#result-title").focus({ preventScroll: true });
}

function renderSummary(a) {
  const s = a.score;
  $("#score-total").textContent = s.total;
  const circumference = 2 * Math.PI * 52;
  const ring = $("#ring-value");
  ring.style.strokeDasharray = String(circumference);
  ring.style.strokeDashoffset = String(circumference);
  requestAnimationFrame(() => { ring.style.strokeDashoffset = String(circumference * (1 - s.total / 100)); });
  $("#score-ring-label").textContent = `GEO readiness score ${s.total} out of 100`;
  $("#score-band").textContent = band(s.total);

  $("#result-title").textContent = a.meta.title || "Untitled page";
  const link = $("#result-url");
  link.textContent = a.meta.final_url;
  link.href = /^https?:/i.test(a.meta.final_url) ? a.meta.final_url : "#";
  $("#result-query").textContent = `Query: “${a.meta.query}”`;
  const when = new Date(a.meta.fetched_at);
  $("#result-fetched").textContent = `Fetched ${isNaN(when) ? a.meta.fetched_at : when.toLocaleString()}` +
    (a.meta.timings && a.meta.timings.total ? ` · audit took ${a.meta.timings.total.toFixed(1)}s` : "");
  $("#print-header").textContent = `GEO readiness report · ${a.meta.final_url} · ${isNaN(when) ? a.meta.fetched_at : when.toLocaleDateString()}`;

  const dl = $("#components");
  dl.replaceChildren();
  for (const [key, comp] of Object.entries(s.breakdown)) {
    const unassessed = comp.max_available === 0;
    const width = comp.max ? (comp.points / comp.max) * 100 : 0;
    dl.append(h("div", { class: "component-row" },
      h("dt", {}, COMPONENT_LABELS[key] || key),
      h("dd", {}, `${comp.points} / ${comp.max}`),
      h("div", { class: "bar" + (unassessed ? " bar-unassessed" : ""), role: "presentation" }, h("span", { style: `width:${width}%` }))));
  }

  const notes = ["Weights are v1 design heuristics."];
  if (s.partial) notes.unshift(`${s.max_available} of 100 points could be assessed.`);
  if (!s.calibrated) notes.push("Relevance thresholds are provisional (not yet calibrated on labelled pages).");
  notes.push("See Technical for every point.");
  $("#score-note").textContent = notes.join(" ");
}

function renderNotices(a) {
  const box = $("#result-notices");
  box.replaceChildren();
  if (a.example) {
    box.append(h("div", { class: "notice" }, h("strong", {}, "Example report"),
      `Pre-run audit from ${a.meta.fetched_at.slice(0, 10)}. ${a.example.source_note}`));
  }
  for (const w of a.meta.warnings || []) box.append(h("div", { class: "notice notice-warn" }, w));
  for (const e of a.errors || []) {
    const title = e.code.startsWith("embedding") ? "Relevance ranking unavailable"
      : e.code.startsWith("llm") || e.code === "model_unavailable" || e.code === "missing_api_key" ? "AI analysis unavailable"
      : e.code === "analysis_partial" ? "AI analysis is incomplete" : "Part of the audit failed";
    const extra = e.code.startsWith("embedding") ? " Passages are ordered by keyword overlap instead." : "";
    box.append(h("div", { class: "notice notice-bad" }, h("strong", {}, title), e.message + extra));
  }
}

function bestChunk(a) {
  const id = a.analysis && a.analysis.best_passage_chunk_id;
  return a.chunks.find((c) => c.id === id) || a.chunks.find((c) => c.rank === 1) || null;
}

function renderOverview(a) {
  const panel = $("#panel-overview");
  panel.querySelectorAll(":scope > :not(.panel-print-title)").forEach((n) => n.remove());
  const an = a.analysis;

  // verdict
  const verdict = h("section", { class: "block" }, h("h3", { class: "block-title" }, "Does the page answer the query?"));
  if (an && an.answers_query_directly !== null && an.answers_query_directly !== undefined) {
    const yes = an.answers_query_directly;
    verdict.append(h("div", { class: "verdict" },
      h("span", { class: `verdict-mark ${yes ? "verdict-yes" : "verdict-no"}`, "aria-hidden": "true" }, yes ? "✓" : "✕"),
      h("p", { class: "verdict-text" },
        h("strong", {}, yes ? "Yes, directly" : "Not directly"),
        yes ? "At least one passage answers the query on its own, so an answer engine can quote it as is."
            : "No single passage answers the query on its own. Engines prefer passages they can quote without extra context.")));
  } else {
    verdict.append(h("p", { class: "empty" }, "Not assessed: the AI analysis is unavailable for this audit."));
  }

  // best passage
  const best = bestChunk(a);
  const bestBlock = h("section", { class: "block" }, h("h3", { class: "block-title" }, "Most quotable passage"));
  if (best) {
    bestBlock.append(h("blockquote", { class: "quote" },
      h("p", { class: "quote-path" }, pathNodes(best.heading_path)),
      h("p", { class: "quote-text" }, best.text)));
    const facts = [`${best.word_count} words`, best.relevance !== null ? `relevance ${best.relevance.toFixed(3)}` : null, best.rank ? `ranked #${best.rank} of ${a.chunks.length}` : null].filter(Boolean);
    bestBlock.append(h("p", { class: "muted small" }, facts.join(" · ")));
    if (an && an.best_passage_reason) bestBlock.append(h("p", {}, an.best_passage_reason));
  } else {
    bestBlock.append(h("p", { class: "empty" }, "No passages were found."));
  }

  // keyword coverage
  const kc = a.keyword_coverage;
  const kw = h("section", { class: "block" }, h("h3", { class: "block-title" }, "Keyword coverage"),
    h("p", { class: "muted small" }, "Share of the query's key terms that appear word for word. Some engines still match exact terms."));
  if (kc.terms.length) {
    kw.append(h("div", { class: "stats" },
      h("div", { class: "stat" }, h("div", { class: "stat-value" }, pct(kc.page)), h("div", { class: "stat-label" }, "on the page")),
      h("div", { class: "stat" }, h("div", { class: "stat-value" }, pct(kc.top_passage)), h("div", { class: "stat-label" }, "in the top passage"))));
    if (kc.missing_from_page.length) {
      kw.append(h("p", { class: "small" }, "Not found on the page (word stems):"),
        h("ul", { class: "chips" }, kc.missing_from_page.map((t) => h("li", { class: "chip chip-plain mono" }, t))));
    }
  } else {
    kw.append(h("p", { class: "empty" }, "The query has no key terms to check."));
  }

  panel.append(verdict, bestBlock, kw);
}

function renderPassages(a) {
  const panel = $("#panel-passages");
  panel.querySelectorAll(":scope > :not(.panel-print-title)").forEach((n) => n.remove());
  const best = bestChunk(a);
  const ordered = [...a.chunks].sort((x, y) => (x.rank || 1e9) - (y.rank || 1e9));
  const maxRel = Math.max(...a.chunks.map((c) => c.relevance || 0), 0);
  const minRel = Math.min(...a.chunks.map((c) => (c.relevance === null ? 1 : c.relevance)), 1);

  const intro = h("p", { class: "muted small" }, a.ranking_method === "dense"
    ? `All ${a.chunks.length} passages, ranked by meaning-based similarity to the query (cosine). Bars are scaled from the lowest to the highest score on this page. Click a passage to read it.`
    : `All ${a.chunks.length} passages, ranked by keyword overlap because meaning-based ranking was unavailable.`);

  const list = h("ol", { class: "passage-list" });
  for (const c of ordered) {
    const bodyId = `passage-body-${c.id}`;
    const scaled = c.relevance === null || maxRel === minRel ? 0 : ((c.relevance - minRel) / (maxRel - minRel)) * 100;
    const toggle = h("button", { class: "passage-toggle", type: "button", "aria-expanded": "false", "aria-controls": bodyId, id: `passage-${c.id}` },
      h("span", { class: "passage-rank" }, `#${c.rank ?? "–"}`),
      h("span", { class: "passage-main" },
        h("span", { class: "passage-path" }, pathNodes(c.heading_path)),
        h("span", { class: "passage-meta" },
          h("span", {}, `${c.word_count} words`),
          best && best.id === c.id ? h("span", { class: "badge badge-accent" }, "best passage") : null,
          c.heading_is_question ? h("span", { class: "badge" }, "question heading") : null,
          c.has_numbers ? h("span", { class: "badge" }, "numbers") : null,
          c.has_list ? h("span", { class: "badge" }, "list") : null)),
      h("span", { class: "relevance" },
        h("span", { class: "relevance-value" }, c.relevance === null ? "relevance –" : c.relevance.toFixed(3)),
        h("span", { class: "bar", role: "presentation" }, h("span", { style: `width:${Math.max(scaled, 2)}%` }))));
    const body = h("div", { class: "passage-body", id: bodyId, hidden: true }, c.text);
    toggle.addEventListener("click", () => {
      const open = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", String(!open));
      body.hidden = open;
    });
    list.append(h("li", { class: "passage" + (best && best.id === c.id ? " is-best" : "") }, toggle, body));
  }
  panel.append(intro, list);
}

function goToPassage(id) {
  selectTab("tab-passages", true);
  const toggle = $(`#passage-${id}`);
  if (!toggle) return;
  if (toggle.getAttribute("aria-expanded") !== "true") toggle.click();
  toggle.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  toggle.focus({ preventScroll: true });
}

function renderFixes(a) {
  const panel = $("#panel-fixes");
  panel.querySelectorAll(":scope > :not(.panel-print-title)").forEach((n) => n.remove());
  const an = a.analysis;
  if (!an) {
    panel.append(h("section", { class: "block" }, h("p", { class: "empty" }, "Fixes come from the AI analysis, which is unavailable for this audit. The rule checks under Technical still apply.")));
    return;
  }
  const byId = Object.fromEntries(a.chunks.map((c) => [c.id, c]));

  // vague claims
  const claims = h("section", { class: "block" });
  claims.append(h("div", { class: "block-head" }, h("h3", { class: "block-title" }, "Vague claims to sharpen"),
    an.vague_claims.length ? copyButton(() => an.vague_claims.map((c) => `- "${c.text}" → ${c.suggestion}`).join("\n"), "Copy all") : null));
  if (an.vague_claims.length) {
    claims.append(h("p", { class: "muted small" }, "Each quote was checked word for word against the page. [Brackets] mark facts only you can fill in."));
    for (const c of an.vague_claims) {
      const chunk = byId[c.chunk_id];
      claims.append(h("div", { class: "claim" },
        h("div", {}, h("p", { class: "claim-label" }, "On the page"), h("p", { class: "claim-before" }, `“${c.text}”`)),
        h("span", { class: "claim-arrow", "aria-hidden": "true" }, "→"),
        h("div", {}, h("p", { class: "claim-label" }, "More specific"), h("p", {}, c.suggestion)),
        chunk ? h("p", { class: "claim-section muted" }, "In ",
          h("button", { class: "link-button", type: "button", onclick: () => goToPassage(chunk.id) }, pathText(chunk.heading_path))) : null));
    }
  } else {
    claims.append(h("p", { class: "empty" }, "No vague claims found in the most relevant passages."));
  }

  // missing subtopics
  const subs = h("section", { class: "block" }, h("div", { class: "block-head" }, h("h3", { class: "block-title" }, "Missing subtopics"),
    an.missing_subtopics.length ? copyButton(() => an.missing_subtopics.join("\n")) : null));
  subs.append(an.missing_subtopics.length
    ? h("ul", { class: "chips" }, an.missing_subtopics.map((t) => h("li", { class: "chip" }, t)))
    : h("p", { class: "empty" }, "No essential subtopics missing for this query."));

  // FAQs
  const faqs = h("section", { class: "block" }, h("div", { class: "block-head" }, h("h3", { class: "block-title" }, "Suggested FAQs"),
    an.suggested_faqs.length ? copyButton(() => an.suggested_faqs.map((f) => `Q: ${f.question}\nA: ${f.answer}`).join("\n\n")) : null));
  if (an.suggested_faqs.length) {
    for (const f of an.suggested_faqs) faqs.append(h("div", { class: "faq" }, h("p", { class: "faq-q" }, f.question), h("p", {}, f.answer)));
  } else {
    faqs.append(h("p", { class: "empty" }, "No FAQ suggestions."));
  }

  // intro rewrite
  const intro = h("section", { class: "block" }, h("div", { class: "block-head" }, h("h3", { class: "block-title" }, "Answer-first intro"),
    an.intro_rewrite ? copyButton(() => an.intro_rewrite) : null));
  intro.append(an.intro_rewrite
    ? h("blockquote", { class: "quote" }, h("p", { class: "quote-text" }, an.intro_rewrite))
    : h("p", { class: "empty" }, "No intro rewrite available."));
  if (an.intro_rewrite) intro.append(h("p", { class: "muted small" }, "Answers the query in its first sentence. [Brackets] mark facts to fill in."));

  panel.append(claims, subs, faqs, intro);
}

function renderTechnical(a) {
  const panel = $("#panel-technical");
  panel.querySelectorAll(":scope > :not(.panel-print-title)").forEach((n) => n.remove());

  const checks = h("section", { class: "block" }, h("h3", { class: "block-title" }, "Rule checks"),
    h("p", { class: "muted small" }, "Deterministic checks on the page's HTML. Length limits are common SEO conventions, not GEO research findings."),
    h("div", { class: "table-wrap" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Status"), h("th", {}, "Check"), h("th", {}, "Detail"))),
      h("tbody", {}, a.rules.map((r) => h("tr", {}, statusCell(r.status), h("td", {}, r.label), h("td", { class: "muted" }, r.detail)))))));

  const rows = [];
  for (const [key, comp] of Object.entries(a.score.breakdown)) {
    rows.push(h("tr", { class: "group-row" }, h("td", {}, COMPONENT_LABELS[key] || key), h("td", {}), h("td", { class: "num" }, `${comp.points} / ${comp.max}`)));
    for (const it of comp.items) {
      rows.push(h("tr", {}, h("td", {}, it.label), h("td", { class: "muted" }, it.detail),
        h("td", { class: "num" }, it.points === null ? "not assessed" : `${fmtPoints(it.points)} / ${fmtPoints(it.max)}`)));
    }
  }
  const breakdown = h("section", { class: "block" }, h("h3", { class: "block-title" }, "How the score was calculated"),
    h("p", { class: "muted small" }, "The score is the sum of these items. None of it is a number the AI model chose."),
    h("div", { class: "table-wrap" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Item"), h("th", {}, "Why"), h("th", { class: "num" }, "Points"))),
      h("tbody", {}, rows))));

  const m = a.meta;
  const t = m.timings || {};
  const info = a.analysis_info;
  const facts = [
    ["Main text", `${m.word_count} words via ${m.main_source === "dom_fallback" ? "DOM rebuild (headings were lost by the extractor)" : "trafilatura"}`],
    ["Passages", `${a.chunks.length}, ranked by ${a.ranking_method === "dense" ? "embeddings" : "keyword overlap"}`],
    ["Models", [m.models.llm && `LLM ${m.models.llm}`, m.models.embedding && `embeddings ${m.models.embedding}`].filter(Boolean).join(" · ") || "none"],
    ["AI output", info ? `${info.first_try_valid ? "valid on first try" : `${info.attempts} attempts${info.partial ? ", partial" : ""}`}; ${info.dropped_claims} unverifiable quote(s) dropped; ${(info.dropped_subtopics || []).length} subtopic(s) dropped as already covered` : "unavailable"],
    ["Timings", ["fetch", "extract", "embed", "llm", "total"].filter((k) => t[k] !== undefined).map((k) => `${k} ${t[k].toFixed(1)}s`).join(" · ")],
  ];
  const run = h("section", { class: "block" }, h("h3", { class: "block-title" }, "About this run"),
    h("div", { class: "table-wrap" }, h("table", {}, h("tbody", {}, facts.map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", { class: "muted" }, v)))))));

  panel.append(checks, breakdown, run);
}

// ------------------------------------------------------------ tabs (ARIA tabs pattern)

function selectTab(id, focus) {
  for (const tab of document.querySelectorAll('[role="tab"]')) {
    const on = tab.id === id;
    tab.setAttribute("aria-selected", String(on));
    tab.tabIndex = on ? 0 : -1;
    $("#" + tab.getAttribute("aria-controls")).hidden = !on;
    if (on && focus) tab.focus();
  }
}

function setupTabs() {
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => selectTab(tab.id, false));
    tab.addEventListener("keydown", (e) => {
      const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (next === undefined) return;
      e.preventDefault();
      selectTab(tabs[(next + tabs.length) % tabs.length].id, true);
    });
  });
}

// ------------------------------------------------------------ exports

function slug(a) {
  const host = hostOf(a.meta.final_url).replace(/^www\./, "").replace(/[^a-z0-9.-]/gi, "-");
  return `geo-audit-${host}-${(a.meta.fetched_at || "").slice(0, 10)}`;
}

function download(name, type, data) {
  const url = URL.createObjectURL(new Blob([data], { type }));
  const link = h("a", { href: url, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function toMarkdown(a) {
  const an = a.analysis;
  const best = bestChunk(a);
  const L = [];
  L.push(`# GEO readiness report`, "", `**Page:** ${a.meta.title || "Untitled"}  `, `**URL:** ${a.meta.final_url}  `,
    `**Query:** ${a.meta.query}  `, `**Fetched:** ${a.meta.fetched_at}`, "",
    `## Score: ${a.score.total} / 100`, "", "| Component | Points |", "|---|---:|");
  for (const [k, c] of Object.entries(a.score.breakdown)) L.push(`| ${COMPONENT_LABELS[k] || k} | ${c.points} / ${c.max} |`);
  if (a.score.partial) L.push("", `_${a.score.max_available} of 100 points could be assessed._`);
  L.push("", "## Summary", "");
  if (an && an.answers_query_directly !== null && an.answers_query_directly !== undefined) {
    L.push(`**Answers the query directly:** ${an.answers_query_directly ? "Yes" : "No"}`, "");
  }
  if (best) {
    L.push(`**Most quotable passage** (${pathText(best.heading_path)}):`, "", ...best.text.split("\n").map((l) => `> ${l}`), "");
    if (an && an.best_passage_reason) L.push(an.best_passage_reason, "");
  }
  const kc = a.keyword_coverage;
  if (kc.terms.length) L.push(`**Keyword coverage:** ${pct(kc.page)} on the page, ${pct(kc.top_passage)} in the top passage.`, "");
  if (an) {
    L.push("## Fixes", "", "### Vague claims", "");
    if (an.vague_claims.length) {
      const byId = Object.fromEntries(a.chunks.map((c) => [c.id, c]));
      for (const c of an.vague_claims) L.push(`- "${c.text}" → ${c.suggestion}${byId[c.chunk_id] ? ` _(in ${pathText(byId[c.chunk_id].heading_path)})_` : ""}`);
    } else L.push("None found.");
    L.push("", "### Missing subtopics", "", ...(an.missing_subtopics.length ? an.missing_subtopics.map((t) => `- ${t}`) : ["None."]));
    L.push("", "### Suggested FAQs", "");
    for (const f of an.suggested_faqs) L.push(`**${f.question}**  `, f.answer, "");
    if (an.intro_rewrite) L.push("### Answer-first intro", "", an.intro_rewrite, "");
  }
  L.push("## Technical checks", "", "| Status | Check | Detail |", "|---|---|---|");
  for (const r of a.rules) L.push(`| ${r.status.toUpperCase()} | ${r.label} | ${r.detail.replace(/\|/g, "\\|")} |`);
  L.push("", "## Method and limitations", "",
    "The score is the sum of explainable components (relevance, structure, evidence, credibility, coverage) whose weights are v1 design heuristics. " +
    "It estimates how ready the page is to be quoted by AI answer engines; it does not measure actual citations." +
    (a.score.calibrated ? "" : " Relevance thresholds are provisional."), "");
  return L.join("\n");
}

async function downloadDocx() {
  const btn = $("#dl-docx");
  const box = $("#docx-error");
  box.hidden = true;
  setBusy(btn, true, "Preparing DOCX…");
  try {
    const res = await fetch("/api/report.docx", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(state.audit),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    download(slug(state.audit) + ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", await res.blob());
  } catch (e) {
    box.replaceChildren(h("strong", {}, "The DOCX couldn't be generated"), `(${e.message}). The PDF, Markdown and JSON downloads still work.`,
      h("div", {}, h("button", { class: "button button-small", type: "button", onclick: downloadDocx }, "Try again")));
    box.hidden = false;
  } finally {
    setBusy(btn, false, "Download DOCX");
  }
}

function setupActions() {
  $("#dl-pdf").addEventListener("click", () => window.print());
  $("#dl-docx").addEventListener("click", downloadDocx);
  $("#dl-md").addEventListener("click", () => download(slug(state.audit) + ".md", "text/markdown;charset=utf-8", toMarkdown(state.audit)));
  $("#dl-json").addEventListener("click", () => download(slug(state.audit) + ".json", "application/json", JSON.stringify(state.audit, null, 2)));
  $("#new-audit").addEventListener("click", () => {
    show("landing");
    window.scrollTo({ top: 0 });
    $("#url").focus();
  });
}

// ------------------------------------------------------------ start

setupTheme();
setupTabs();
setupActions();
$("#audit-form").addEventListener("submit", runAudit);
loadExamples();
