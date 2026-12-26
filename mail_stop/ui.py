"""Zero-dependency localhost review UI for Mail Stop Kit.

Binds strictly to 127.0.0.1, requires a per-session CSRF token on mutations,
makes zero outbound network requests, and enforces all policy/ledger invariants.
"""
from __future__ import annotations

import json
import mimetypes
import re
import secrets
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .audit import audit_recurrence, render_audit_markdown
from .brief import build_brief, render_ics, render_markdown, render_reminders_applescript
from .execute import execute_email, execute_form
from .ingest import _write_private_json, staged_mail
from .workspace import ledger_dir as resolve_ledger_dir, prepare
from .ledger import AD_CASES, Ledger, validate_event
from .policy import InputError, plan, validate_household
from .routes import attach, next_step, search as search_routes, template as route_template

MAX_BODY_BYTES = 2_000_000

HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mail Stop Kit — Local Review</title>
<style>
  :root {
    --bg: #f6f7f5;
    --surface: #ffffff;
    --surface-2: #f0f2ee;
    --border: #dfe3dc;
    --ink: #171a17;
    --muted: #5c635c;
    --accent: #1d5b4c;
    --accent-soft: #e6f2ef;
    --warn: #9a5b13;
    --warn-soft: #fdf3e3;
    --danger: #a62b2b;
    --danger-soft: #fdecec;
    --info: #1d4e89;
    --info-soft: #e9f1fb;
    --radius: 10px;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: var(--sans); background: var(--bg); color: var(--ink);
    line-height: 1.45; -webkit-font-smoothing: antialiased;
  }
  header {
    position: sticky; top: 0; z-index: 20; background: var(--surface);
    border-bottom: 1px solid var(--border); padding: 14px 24px;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand h1 { margin: 0; font-size: 17px; font-weight: 700; letter-spacing: -0.02em; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px; padding: 3px 9px;
    border-radius: 999px; font-size: 12px; font-weight: 600; background: var(--accent-soft); color: var(--accent);
  }
  .pill.warn { background: var(--warn-soft); color: var(--warn); }
  .pill.danger { background: var(--danger-soft); color: var(--danger); }
  .pill.info { background: var(--info-soft); color: var(--info); }
  .pill.neutral { background: var(--surface-2); color: var(--muted); }
  nav { display: flex; gap: 6px; flex-wrap: wrap; }
  nav button {
    border: 1px solid var(--border); background: var(--surface); color: var(--ink);
    padding: 7px 13px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer;
  }
  nav button.active { background: var(--accent); border-color: var(--accent); color: #fff; }
  main { max-width: 1240px; margin: 0 auto; padding: 20px 24px 64px; }
  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-bottom: 20px; }
  .stat {
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 14px 16px;
  }
  .stat .num { font-size: 24px; font-weight: 700; letter-spacing: -0.03em; }
  .stat .lbl { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 18px; margin-bottom: 16px;
  }
  .card-header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 12px; }
  .split { display: grid; grid-template-columns: minmax(260px, 380px) 1fr; gap: 20px; align-items: start; }
  @media (max-width: 840px) { .split { grid-template-columns: 1fr; } }
  .preview-box {
    background: var(--surface-2); border: 1px solid var(--border); border-radius: 8px;
    min-height: 220px; display: flex; align-items: center; justify-content: center; overflow: hidden;
    flex-direction: column; padding: 10px; text-align: center;
  }
  .preview-box img { max-width: 100%; max-height: 360px; border-radius: 6px; object-fit: contain; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }
  label { display: block; font-size: 12px; font-weight: 600; color: var(--muted); margin-bottom: 4px; }
  input[type="text"], input[type="date"], select, textarea {
    width: 100%; padding: 8px 10px; border: 1px solid var(--border); border-radius: 7px;
    font: inherit; font-size: 13px; background: #fff; color: var(--ink);
  }
  textarea { min-height: 62px; resize: vertical; }
  .checks { display: flex; flex-wrap: wrap; gap: 12px; margin: 10px 0; }
  .checks label { display: inline-flex; align-items: center; gap: 5px; font-weight: 500; color: var(--ink); cursor: pointer; margin: 0; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; align-items: center; }
  button.btn, a.btn {
    display: inline-flex; align-items: center; gap: 6px; padding: 8px 13px;
    border-radius: 7px; border: 1px solid var(--border); background: var(--surface);
    color: var(--ink); font-size: 13px; font-weight: 600; cursor: pointer; text-decoration: none;
  }
  button.btn.primary, a.btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  button.btn:hover, a.btn:hover { filter: brightness(0.96); }
  .decision {
    padding: 10px 12px; border-radius: 8px; font-size: 13px; margin-bottom: 12px;
    background: var(--surface-2); border-left: 3px solid var(--muted);
  }
  .decision.protected { background: var(--danger-soft); border-left-color: var(--danger); }
  .decision.ready { background: var(--accent-soft); border-left-color: var(--accent); }
  .decision.warn { background: var(--warn-soft); border-left-color: var(--warn); }
  pre {
    background: var(--surface-2); padding: 12px; border-radius: 8px; overflow-x: auto;
    font-family: var(--mono); font-size: 12px; white-space: pre-wrap; margin: 8px 0;
  }
  .muted { color: var(--muted); font-size: 13px; }
  .mono { font-family: var(--mono); font-size: 12px; }
  .toast {
    position: fixed; bottom: 20px; right: 20px; background: var(--ink); color: #fff;
    padding: 10px 15px; border-radius: 8px; font-size: 13px; display: none; z-index: 40;
    box-shadow: 0 8px 24px rgba(0,0,0,0.18);
  }
  .route-chip {
    background: var(--surface-2); border: 1px solid var(--border); border-radius: 8px;
    padding: 10px 12px; margin-top: 8px; font-size: 13px;
  }
  .hidden { display: none; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>Mail Stop Kit</h1>
    <span class="pill">100% Local · Loopback Only</span>
  </div>
  <nav id="tabs">
    <button data-tab="review" class="active">Review Queue</button>
    <button data-tab="drafts">Drafts &amp; Execute</button>
    <button data-tab="audit">Recurrence Audit</button>
    <button data-tab="brief">Morning Brief</button>
    <button data-tab="routes">73 US Routes</button>
  </nav>
</header>

<main>
  <div class="stats" id="stats"></div>

  <section id="tab-review">
    <div class="card" style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;">
      <div>
        <strong>Household:</strong> <span id="hh-summary" class="muted"></span>
      </div>
      <div class="actions" style="margin:0;">
        <button class="btn primary" id="btn-prepare">Prepare Eligible Drafts into Ledger</button>
      </div>
    </div>
    <div id="pieces-list"></div>
  </section>

  <section id="tab-drafts" class="hidden">
    <div id="drafts-list"></div>
  </section>

  <section id="tab-audit" class="hidden">
    <div class="card">
      <div class="card-header">
        <div>
          <strong>Repeat mail after a request · sender-specific review windows</strong>
          <div class="muted">Detects senders still mailing after your opt-out submission and recommends escalations.</div>
        </div>
      </div>
      <pre id="audit-markdown"></pre>
    </div>
  </section>

  <section id="tab-brief" class="hidden">
    <div class="card">
      <div class="card-header">
        <div>
          <strong>Daily Physical Mail Brief</strong>
          <div class="muted">Separates important/protected mail from junk opt-outs and ledger follow-ups.</div>
        </div>
        <div class="actions" style="margin:0;">
          <a class="btn" href="/api/brief/export?format=markdown" download="mail-brief.md">Download Markdown</a>
          <a class="btn" href="/api/brief/export?format=ics" download="mail-brief.ics">Download Calendar (.ics)</a>
          <a class="btn" href="/api/brief/export?format=applescript" download="mail-reminders.applescript">Apple Reminders Script</a>
        </div>
      </div>
      <pre id="brief-markdown"></pre>
    </div>
  </section>

  <section id="tab-routes" class="hidden">
    <div class="card">
      <div class="grid-2">
        <div>
          <label for="route-q">Search top US senders</label>
          <input type="text" id="route-q" placeholder="e.g. Uline, Spectrum, Valpak, AARP, RH, Red Cross...">
        </div>
        <div>
          <label for="route-ch">Channel</label>
          <select id="route-ch">
            <option value="">All channels</option>
            <option value="form">Web Form</option>
            <option value="email">Email</option>
            <option value="phone">Phone</option>
            <option value="postal">Postal</option>
          </select>
        </div>
      </div>
      <div class="muted" style="margin-top:8px;">Public research only. Always confirm sender scope and authority before submitting.</div>
    </div>
    <div id="routes-list"></div>
  </section>
</main>

<div class="toast" id="toast"></div>

<script>
const TOKEN = __MAIL_STOP_TOKEN__;
let STATE = null;

function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(window._t);
  window._t = setTimeout(() => { el.style.display = "none"; }, 3200);
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function api(path, body) {
  const opts = body === undefined ? { method: "GET" } : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-MailStop-Token": TOKEN },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

async function refresh() {
  STATE = await api("/api/state");
  renderStats();
  renderReview();
  renderDrafts();
  renderAudit();
  renderBrief();
}

function renderAudit() {
  const el = document.getElementById("audit-markdown");
  if (el) el.textContent = STATE.audit_markdown || "";
}

function renderStats() {
  const c = STATE.brief.counts;
  const hh = STATE.household;
  document.getElementById("hh-summary").textContent =
    `${hh.address.replace(/\\n/g, ", ")} · Residents: ${hh.residents.join(", ") || "none"} · Former: ${hh.former_residents.join(", ") || "none"}`;
  document.getElementById("stats").innerHTML = `
    <div class="stat"><div class="num">${c.total_pieces}</div><div class="lbl">Staged pieces</div></div>
    <div class="stat"><div class="num" style="color:var(--danger)">${c.needs_attention}</div><div class="lbl">Needs attention / protected</div></div>
    <div class="stat"><div class="num" style="color:var(--accent)">${c.junk_opt_outs}</div><div class="lbl">Junk opt-outs ready</div></div>
    <div class="stat"><div class="num">${c.awaiting_review}</div><div class="lbl">Awaiting human review</div></div>
    <div class="stat"><div class="num" style="color:var(--info)">${STATE.ledger.length}</div><div class="lbl">Cases in local ledger</div></div>
  `;
}

function decisionClass(d) {
  if (d.protected) return "protected";
  if (d.route.startsWith("draft_") || d.route === "self_service_prescreen") return "ready";
  return "warn";
}

function renderReview() {
  const container = document.getElementById("pieces-list");
  document.getElementById("btn-prepare").disabled = STATE.conflicts.length > 0;
  if (!STATE.plan.pieces.length) {
    container.innerHTML = `<div class="card"><p class="muted">No staged mail pieces yet. Run <code>mail-stop ingest &lt;eml-or-photos-dir&gt; --data &lt;workspace&gt;</code> to stage envelopes.</p></div>`;
    return;
  }
  container.innerHTML = STATE.plan.pieces.map((row, idx) => {
    const p = row.piece, d = row.decision;
    const src = STATE.sources[p.id] || null;
    const rev = new Set(p.reviewed_fields || []);
    const imgHtml = src && src.image_file
      ? (src.image_file.endsWith(".pdf")
          ? `<a class="btn" href="/images/${encodeURIComponent(src.image_file)}" target="_blank">Open Staged PDF ↗</a><div class="muted" style="margin-top:6px;">${esc(src.image_file)}</div>`
          : `<img src="/images/${encodeURIComponent(src.image_file)}" alt="Envelope preview"><div class="muted" style="margin-top:6px;">${esc(src.source_type)} · ${esc(src.digest_date || src.observed_on || "")}</div>`)
      : `<div class="muted">No image staged for <code>${esc(p.id)}</code></div>`;
    const matches = (STATE.suggestions[p.id] || []).slice(0, 3);
    const matchHtml = matches.length ? `<div class="route-chip"><strong>Directory suggestions (unverified):</strong> ${matches.map(m => `<span class="mono">${esc(m.directory_id)}</span> (${esc(m.channel)}: ${esc(m.destination)})`).join(" · ")}</div>` : "";
    return `
    <div class="card" data-piece-id="${esc(p.id)}">
      <div class="card-header">
        <div>
          <span class="mono">${esc(p.id)}</span>
          <span class="pill ${d.protected ? "danger" : d.route.startsWith("draft_") ? "" : "warn"}">${esc(d.route)}</span>
          <span class="pill neutral">${esc(d.recipient_role)}</span>
        </div>
        <span class="muted">${esc(p.received_on || "date unrecorded")}</span>
      </div>
      <div class="decision ${decisionClass(d)}">${esc(d.reason)}${d.return_note ? "<br>" + esc(d.return_note) : ""}</div>
      ${row.conflict ? `<div class="decision warn">${esc(row.conflict)}</div>` : ""}
      <div class="split">
        <div class="preview-box">${imgHtml}</div>
        <form class="piece-form" data-idx="${idx}" data-id="${esc(p.id)}">
          <div class="grid-2">
            <div><label>Sender</label><input type="text" name="sender" value="${esc(p.sender)}"></div>
            <div><label>Recipient (as printed)</label><input type="text" name="recipient" value="${esc(p.recipient)}"></div>
            <div><label>Kind</label>
              <select name="kind">
                ${["unknown","advertisement","potentially_important","personal"].map(k => `<option value="${k}" ${p.kind===k?"selected":""}>${k}</option>`).join("")}
              </select>
            </div>
            <div><label>Mail class</label>
              <select name="mail_class">
                ${["unknown","marketing","first_class","periodical"].map(k => `<option value="${k}" ${p.mail_class===k?"selected":""}>${k}</option>`).join("")}
              </select>
            </div>
            <div><label>Delivery evidence</label>
              <select name="observation_type" ${p.observation_type==="preview"?"disabled":""}>
                <option value="unknown">Unconfirmed</option>
                <option value="physical" ${p.observation_type==="physical"?"selected":""}>Physical piece in hand</option>
                <option value="preview" ${p.observation_type==="preview"?"selected":""}>Preview only · add delivery separately</option>
              </select>
            </div>
            <div><label>Observed date (check against delivery)</label><input type="date" name="received_on" value="${esc(p.received_on || "")}"></div>
            <div><label>Delivery address</label><textarea name="address" style="min-height:42px;">${esc(p.address || "")}</textarea></div>
          </div>
          <div style="margin-top:8px;"><label>Visible cues / evidence</label><textarea name="evidence">${esc(p.evidence)}</textarea></div>
          <div class="checks">
            <label><input type="checkbox" name="current_resident" ${p.current_resident?"checked":""}> “or Current Resident”</label>
            <label><input type="checkbox" name="prescreen_notice" ${p.prescreen_notice?"checked":""}> Prescreen offer</label>
            <label><input type="checkbox" name="forwarded" ${p.forwarded?"checked":""}> Forwarded</label>
            <label><input type="checkbox" name="lookalike" ${p.lookalike?"checked":""}> Lookalike / suspicious</label>
            <label><input type="checkbox" name="is_mailpiece" ${p.is_mailpiece?"checked":""}> Real mailpiece</label>
          </div>
          <div class="checks" style="background:var(--surface-2);padding:8px 10px;border-radius:7px;">
            <strong>Endorsements on the piece</strong>
            ${["Return","Address","Change","Electronic","Forwarding"].map(k => k + " Service Requested").map(k =>
              `<label><input type="checkbox" name="endorsements" value="${k}" ${p.endorsements.includes(k)?"checked":""}> ${k}</label>`
            ).join("")}
          </div>
          <div class="checks">
            <strong>I checked:</strong>
            ${["sender","recipient","address","kind","mail_class","endorsements","evidence"].map(f =>
              `<label><input type="checkbox" name="rev_${f}" ${rev.has(f)?"checked":""}> ${f}</label>`
            ).join("")}
          </div>
          ${matchHtml}
          <div class="actions">
            <button type="submit" class="btn primary">Save Review</button>
          </div>
        </form>
      </div>
    </div>`;
  }).join("");

  container.querySelectorAll(".piece-form").forEach(form => {
    const save = async () => {
      const fd = new FormData(form);
      const rev = [];
      for (const f of ["sender","recipient","address","kind","mail_class","endorsements","evidence"]) {
        if (fd.get("rev_" + f) === "on") {
          rev.push(f);
        }
      }
      const payload = {
        id: form.dataset.id,
        sender: fd.get("sender") || "",
        recipient: fd.get("recipient") || "",
        address: fd.get("address") || "",
        kind: fd.get("kind") || "unknown",
        mail_class: fd.get("mail_class") || "unknown",
        observation_type: fd.get("observation_type") || "preview",
        endorsements: fd.getAll("endorsements"),
        received_on: fd.get("received_on") || null,
        evidence: fd.get("evidence") || "",
        current_resident: fd.get("current_resident") === "on",
        prescreen_notice: fd.get("prescreen_notice") === "on",
        forwarded: fd.get("forwarded") === "on",
        lookalike: fd.get("lookalike") === "on",
        is_mailpiece: fd.get("is_mailpiece") === "on",
        reviewed_fields: rev,
      };
      try {
        await api("/api/piece", payload);
        toast("Review saved in staging. Case history is unchanged.");
        await refresh();
      } catch (err) {
        toast("Error: " + err.message);
      }
    };
    form.addEventListener("submit", e => { e.preventDefault(); save(); });
  });
}

function renderObservations(item, caseIndex) {
  if (!item.ad_case) return "";
  const seen = new Set();
  const saved = item.observations.map((piece, index) => {
    const first = !seen.has(piece.id);
    seen.add(piece.id);
    return `<li>${esc(piece.received_on || "Undated")} · <code>${esc(piece.id)}</code> · ${esc(piece.evidence)}
      ${first ? `<button type="button" class="btn btn-correct" data-case="${caseIndex}" data-index="${index}">Exclude this piece from ads</button>` : ""}
    </li>`;
  });
  const excluded = item.excluded_observations.map(piece =>
    `<li>Excluded · ${esc(piece.received_on || "Undated")} · <code>${esc(piece.id)}</code> · ${esc(piece.evidence)}</li>`);
  return `<strong>Saved observations</strong><ul>${saved.join("")}${excluded.join("")}</ul>`;
}

function renderDrafts() {
  const container = document.getElementById("drafts-list");
  if (!STATE.ledger.length) {
    container.innerHTML = `<div class="card"><p class="muted">No drafts saved in the local ledger yet. Confirm pieces in Review Queue, then click <strong>Prepare Eligible Drafts into Ledger</strong>.</p></div>`;
    return;
  }
  container.innerHTML = STATE.ledger.map((item, caseIndex) => {
    const req = item.request, sum = item.summary, step = item.next_step;
    const ready = !item.archived && step.next === "ready_for_review";
    const latestRoute = ready && req.kind !== "former_resident" && item.routes.length ? item.routes[item.routes.length - 1] : null;
    let actionLink = "";
    if (latestRoute && latestRoute.channel === "form") {
      actionLink = `<a class="btn primary" href="${esc(latestRoute.destination)}" target="_blank" rel="noopener noreferrer">Open Official Opt-Out Form ↗</a>`;
    } else if (latestRoute && latestRoute.channel === "email") {
      const mailto = `mailto:${encodeURIComponent(latestRoute.destination)}?subject=${encodeURIComponent(req.subject)}&body=${encodeURIComponent(req.body)}`;
      actionLink = `<a class="btn primary" href="${mailto}">Open in Mail App ↗</a>`;
    } else if (latestRoute && latestRoute.channel === "phone") {
      actionLink = `<span class="pill info">Call: ${esc(latestRoute.destination)}</span>`;
    }
    const suggestions = !item.archived && step.next === "verify_route" ? item.directory_matches : [];
    const suggestBtns = suggestions.map(s =>
      `<form class="route-review" data-id="${esc(req.id)}" data-dir="${esc(s.directory_id)}">
        <strong>${esc(s.sender_exact)} · ${esc(s.channel)}</strong> ${esc(s.destination)}
        <a href="${esc(s.source_url)}" target="_blank" rel="noopener noreferrer">Check original source ↗</a>
        <p>${esc(s.provider_scope)} · ${esc(s.eligibility)}</p>
        <ul>${s.required_steps.map(x => `<li>${esc(x)}</li>`).join("")}</ul>
        <label><input type="checkbox" name="scope" required> I checked the sender, scope and destination against the official source today.</label>
        <label><input type="checkbox" name="authority" required> I can make this request in my own capacity.</label>
        <label><input type="checkbox" name="steps" required> I checked all required steps and enclosures.</label>
        <button class="btn" type="submit">Attach reviewed route</button>
      </form>`
    ).join(" ");
    return `
    <div class="card">
      <div class="card-header">
        <div>
          <strong>${esc(req.sender)}</strong> <span class="muted">→ ${esc(req.recipient)}</span>
          <span class="pill neutral">${esc(req.kind)}</span>
          <span class="pill ${sum.state === "draft" ? "warn" : ""}">${esc(sum.state)}</span>
          <span class="pill info">next: ${esc(step.next)}</span>
        </div>
        <span class="mono">${esc(req.id)}</span>
      </div>
      <div class="muted" style="margin-bottom:8px;">${esc(step.instruction)}</div>
      ${step.review_on ? `<p>Review on ${esc(step.review_on)}</p>` : ""}
      ${renderObservations(item, caseIndex)}
      ${item.archived ? '<p>Draft archived. All ad observations were excluded. Keep any receipts.</p>' : `<pre>${esc(req.body)}</pre>`}
      <div class="actions">
        ${ready ? `<button class="btn btn-copy" data-text="${esc(req.body)}">Copy Draft</button>` : ""}
        ${actionLink}
        ${suggestBtns}
      </div>
      <form class="record-form actions" data-id="${esc(req.id)}" style="margin-top:12px;border-top:1px solid var(--border);padding-top:12px;">
        <select name="event" required style="max-width:190px;">
          <option value="">Choose an event</option>
          <option value="submitted">submitted</option>
          <option value="acknowledged">acknowledged</option>
          <option value="change_reported">change_reported</option>
          <option value="confirmation_completed">confirmation_completed</option>
          <option value="mail_observed">mail_observed</option>
          <option value="uncertain">uncertain</option>
          <option value="closed">closed</option>
        </select>
        <select name="source" style="max-width:170px;">
          <option value="user_report">user_report</option>
          <option value="provider_message">provider_message</option>
          <option value="selected_envelope">selected_envelope</option>
          <option value="selected_digest">selected_digest</option>
          <option value="local_note">local_note</option>
        </select>
        <input type="text" name="evidence" placeholder="Short factual note (e.g. Submitted official form)" style="flex:1;min-width:200px;" required>
        <label>Actual submission or mail observation date <input type="date" name="observed_on"></label>
        <label class="hidden">Optional review date for your submission <input type="date" name="review_on" disabled></label>
        <input type="text" name="reference" placeholder="Receipt / ref (optional)" style="max-width:160px;">
        <button type="submit" class="btn">Record Event</button>
      </form>
    </div>`;
  }).join("");

  container.querySelectorAll(".btn-correct").forEach(btn => {
    const item = STATE.ledger[btn.dataset.case];
    const piece = item.observations[btn.dataset.index];
    btn.addEventListener("click", async () => {
      if (!window.confirm("Permanently exclude this piece and all copies with the same ID from ad counts and drafts? The original and receipts stay in history. Staged mail stays unchanged.")) return;
      btn.disabled = true;
      try {
        const result = await api("/api/correct", {id: item.request.id, piece_id: piece.id, confirmed: true});
        await refresh();
        toast(result.correction_added ? "Piece excluded. Original kept. Nothing sent." : "Already excluded. Nothing changed.");
      } catch (err) {
        btn.disabled = false;
        toast("Error: " + err.message);
      }
    });
  });

  container.querySelectorAll(".btn-copy").forEach(btn => {
    btn.addEventListener("click", async () => {
      await navigator.clipboard.writeText(btn.dataset.text);
      toast("Draft copied to clipboard");
    });
  });

  container.querySelectorAll(".route-review").forEach(btn => {
    btn.addEventListener("submit", async e => {
      e.preventDefault();
      const fd = new FormData(btn);
      try {
        await api("/api/attach-directory-route", {
          id: btn.dataset.id,
          directory_id: btn.dataset.dir,
          scope_confirmed: fd.get("scope") === "on",
          authority_confirmed: fd.get("authority") === "on",
          steps_confirmed: fd.get("steps") === "on",
        });
        toast("Verified & attached route " + btn.dataset.dir);
        await refresh();
      } catch (err) {
        toast("Error: " + err.message);
      }
    });
  });

  container.querySelectorAll(".record-form").forEach(form => {
    form.addEventListener("change", () => {
      const fields = form.elements;
      const chooseDate = fields.event.value === "submitted" && fields.source.value === "user_report";
      fields.review_on.disabled = !chooseDate;
      fields.review_on.parentElement.classList.toggle("hidden", !chooseDate);
    });
    form.addEventListener("submit", async e => {
      e.preventDefault();
      const fd = new FormData(form);
      const body = {
        id: form.dataset.id,
        event: fd.get("event"),
        source: fd.get("source"),
        evidence: fd.get("evidence"),
        reference: fd.get("reference") || null,
        observed_on: ["mail_observed", "submitted"].includes(fd.get("event")) ? fd.get("observed_on") || null : null,
        review_on: fd.get("review_on") || null,
      };
      try {
        await api("/api/record", body);
        toast("Recorded " + body.event);
        await refresh();
      } catch (err) {
        toast("Error: " + err.message);
      }
    });
  });
}

function renderBrief() {
  document.getElementById("brief-markdown").textContent = STATE.brief_markdown;
}

async function loadRoutes() {
  const q = document.getElementById("route-q").value.trim();
  const ch = document.getElementById("route-ch").value;
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (ch) params.set("channel", ch);
  const data = await api("/api/routes?" + params.toString());
  const container = document.getElementById("routes-list");
  container.innerHTML = `<div class="muted" style="margin-bottom:10px;">Showing ${data.count} researched routes (checked ${esc(data.checked_on)})</div>` +
    data.routes.map(r => `
      <div class="card">
        <div class="card-header">
          <div>
            <strong>${esc(r.sender_exact)}</strong>
            <span class="pill neutral">${esc(r.channel)}</span>
            <span class="mono muted">${esc(r.directory_id)}</span>
          </div>
          <a class="btn" href="${esc(r.source_url)}" target="_blank" rel="noopener noreferrer">Official Source ↗</a>
        </div>
        <div style="margin-bottom:6px;"><strong>Destination:</strong> <span class="mono">${esc(r.destination)}</span></div>
        <div class="muted" style="margin-bottom:6px;">${esc(r.provider_scope)} · ${esc(r.eligibility)}</div>
        <ul style="margin:6px 0 0 18px;padding:0;font-size:13px;">${r.required_steps.map(s => `<li>${esc(s)}</li>`).join("")}</ul>
      </div>
    `).join("");
}

document.querySelectorAll("#tabs button").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#tabs button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    const target = btn.dataset.tab;
    ["review","drafts","audit","brief","routes"].forEach(t => {
      document.getElementById("tab-" + t).classList.toggle("hidden", t !== target);
    });
    if (target === "routes") loadRoutes();
  });
});

document.getElementById("btn-prepare").addEventListener("click", async () => {
  try {
    const res = await api("/api/prepare", {});
    const matched = res.draft_ids.length - res.created.length;
    toast(`Cases saved · ${res.created.length} new · ${matched} matched. Nothing sent.`);
    await refresh();
  } catch (err) {
    toast("Error: " + err.message);
  }
});

document.getElementById("route-q").addEventListener("input", loadRoutes);
document.getElementById("route-ch").addEventListener("change", loadRoutes);

refresh().catch(err => toast("Load error: " + err.message));
</script>
</body>
</html>
"""


class WorkspaceContext:
    """Manages local paths for the loopback review UI."""

    def __init__(self, *, data_dir: Path, household_path: Path | None = None, mail_path: Path | None = None, ledger_dir: Path | None = None):
        self.data_dir = Path(data_dir).expanduser().absolute()
        self.household_path = Path(household_path).expanduser().absolute() if household_path else (self.data_dir / "household.json")
        self.mail_path = Path(mail_path).expanduser().absolute() if mail_path else (self.data_dir / "mail.json")
        self.sources_path = self.data_dir / "sources.json"
        self.images_dir = self.data_dir / "images"
        default_ledger = resolve_ledger_dir(self.data_dir)
        self.ledger_dir = resolve_ledger_dir(ledger_dir) if ledger_dir else default_ledger
        self.token = secrets.token_hex(16)

    def load_household(self) -> dict:
        if not self.household_path.exists():
            raise InputError("household.json not found. Run `mail-stop init --data <folder>` or pass --household.")
        return validate_household(json.loads(self.household_path.read_text(encoding="utf-8")))

    def load_mail(self) -> list[dict]:
        if not self.mail_path.exists():
            return []
        raw = json.loads(self.mail_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise InputError("mail.json must be a JSON array.")
        return staged_mail(self.data_dir, raw)

    def load_sources(self) -> dict:
        if not self.sources_path.exists():
            return {}
        data = json.loads(self.sources_path.read_text(encoding="utf-8"))
        return data.get("items", {}) if isinstance(data, dict) else {}

    def ledger(self) -> Ledger:
        return Ledger(self.ledger_dir)

    def build_state(self) -> dict:
        household = self.load_household()
        pieces = self.load_mail()
        plan_value = plan(household, pieces)
        ledger = Ledger(self.ledger_dir, read_only=True) if (self.ledger_dir / "mail-stop.sqlite3").exists() else None
        ledger_entries = ledger.list() if ledger else []
        conflicts = ledger.conflicts(plan_value) if ledger else []
        audit_report = audit_recurrence(ledger_entries, plan_value=plan_value)
        excluded = {p["id"] for entry in ledger_entries for p in entry["excluded_observations"]}
        # Hold conflicting ad drafts on screen, keeping the original staged file
        # unchanged. The ledger checks again in the write transaction on prepare.
        for number in conflicts:
            row = plan_value["pieces"][number - 1]
            row["conflict"] = (
                "This piece was excluded. Change its staged kind to match the actual piece before preparing the batch."
                if row["piece"]["id"] in excluded else
                "This conflicts with saved mail. Compare the original under Drafts & Execute. If it was never an ad, exclude it there."
            )
            if row["request"]:
                row["request"] = None
                row["decision"] = dict(row["decision"], route="review", reason="Draft on hold until reviewed.")
        brief = build_brief(plan_value, ledger_entries=ledger_entries)
        suggestions = {}
        for row in plan_value["pieces"]:
            sender = row["piece"]["sender"]
            suggestions[row["piece"]["id"]] = search_routes(sender)["routes"] if row["request"] else []
        late = {item["id"] for item in audit_report["repeat_offenders"]}
        enriched_ledger = []
        for entry in ledger_entries:
            sender = entry["request"]["sender"]
            archived = bool(entry["excluded_observations"] and not entry["observations"])
            matches = [
                r for r in search_routes(sender)["routes"]
                if r["sender_exact"].casefold() == sender.casefold()
            ] if sender.strip() and not archived else []
            enriched_ledger.append({
                **entry,
                "ad_case": entry["request"]["kind"] in AD_CASES,
                "archived": archived,
                "next_step": next_step(entry, late_ids=late),
                "directory_matches": matches,
            })
        return {
            "household": household,
            "plan": plan_value,
            "conflicts": conflicts,
            "sources": self.load_sources(),
            "suggestions": suggestions,
            "ledger": enriched_ledger,
            "brief": brief,
            "brief_markdown": render_markdown(brief),
            "audit": audit_report,
            "audit_markdown": render_audit_markdown(audit_report),
        }

    def save_piece(self, payload: dict) -> dict:
        updated = staged_mail(self.data_dir, [payload])[0]
        if updated.get("observation_type") == "physical" and not updated["received_on"]:
            raise InputError("Check the physical delivery date before saving.")
        pieces = self.load_mail()
        replaced = False
        for i, existing in enumerate(pieces):
            if existing["id"] == updated["id"]:
                pieces[i] = updated
                replaced = True
                break
        if not replaced:
            pieces.append(updated)
        _write_private_json(self.mail_path, pieces)
        return updated

    def resolve_image(self, filename: str) -> Path | None:
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return None
        base = self.images_dir.resolve()
        candidate = (base / filename).resolve()
        try:
            candidate.relative_to(base)
        except ValueError:
            return None
        if not candidate.is_file() or candidate.is_symlink():
            return None
        return candidate


SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
}


def dispatch_request(
    ctx: WorkspaceContext,
    method: str,
    raw_path: str,
    *,
    body_bytes: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Pure in-process HTTP router used by both ThreadingHTTPServer and offline tests."""
    hdrs = {k.casefold(): v for k, v in (headers or {}).items()}
    parsed = urlparse(raw_path)
    path = parsed.path

    def make_response(status: int, content_type: str, raw: bytes, extra: dict[str, str] | None = None):
        out_headers = {**SECURITY_HEADERS, "Content-Type": content_type, "Content-Length": str(len(raw))}
        if extra:
            out_headers.update(extra)
        return int(status), out_headers, raw

    def json_response(status: int, value):
        return make_response(status, "application/json; charset=utf-8", json.dumps(value, ensure_ascii=False).encode("utf-8"))

    if "host" in hdrs and not re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?", hdrs["host"], re.I):
        return json_response(HTTPStatus.FORBIDDEN, {"error": "Local review only."})

    if method == "GET":
        try:
            if path == "/":
                html = HTML_TEMPLATE.replace("__MAIL_STOP_TOKEN__", json.dumps(ctx.token)).encode("utf-8")
                return make_response(HTTPStatus.OK, "text/html; charset=utf-8", html)
            if path == "/api/state":
                return json_response(HTTPStatus.OK, ctx.build_state())
            if path == "/api/routes":
                qs = parse_qs(parsed.query)
                q = (qs.get("q") or [""])[0]
                ch = (qs.get("channel") or [""])[0] or None
                return json_response(HTTPStatus.OK, search_routes(q, channel=ch))
            if path == "/api/brief/export":
                qs = parse_qs(parsed.query)
                fmt = (qs.get("format") or ["markdown"])[0]
                brief = ctx.build_state()["brief"]
                if fmt == "ics":
                    return make_response(
                        HTTPStatus.OK, "text/calendar; charset=utf-8", render_ics(brief).encode("utf-8"),
                        {"Content-Disposition": 'attachment; filename="mail-brief.ics"'},
                    )
                if fmt == "applescript":
                    return make_response(
                        HTTPStatus.OK, "text/plain; charset=utf-8", render_reminders_applescript(brief).encode("utf-8"),
                        {"Content-Disposition": 'attachment; filename="mail-reminders.applescript"'},
                    )
                return make_response(
                    HTTPStatus.OK, "text/markdown; charset=utf-8", render_markdown(brief).encode("utf-8"),
                    {"Content-Disposition": 'attachment; filename="mail-brief.md"'},
                )
            if path.startswith("/images/"):
                filename = unquote(path[len("/images/"):])
                img_path = ctx.resolve_image(filename)
                if img_path is None:
                    return json_response(HTTPStatus.NOT_FOUND, {"error": "Staged image not found."})
                ctype = mimetypes.guess_type(str(img_path))[0] or "application/octet-stream"
                return make_response(HTTPStatus.OK, ctype, img_path.read_bytes())
            return json_response(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        except InputError as exc:
            return json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception:
            return json_response(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Unable to read local workspace."})

    if method == "POST":
        try:
            if hdrs.get("x-mailstop-token") != ctx.token:
                raise PermissionError("Invalid or missing local session token.")
            if len(body_bytes) > MAX_BODY_BYTES:
                raise InputError("Request body too large.")
            body = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
            if not isinstance(body, dict):
                raise InputError("JSON body must be an object.")
            if path == "/api/piece":
                return json_response(HTTPStatus.OK, {"piece": ctx.save_piece(body)})
            if path == "/api/prepare":
                result = prepare(ctx.ledger(), plan(ctx.load_household(), ctx.load_mail()))
                return json_response(HTTPStatus.OK, {**result, "submitted": False})
            if path == "/api/correct":
                if set(body) != {"id", "piece_id", "confirmed"} or body.get("confirmed") is not True:
                    raise InputError("Choose a saved piece and explicitly confirm its permanent exclusion.")
                if not (ctx.ledger_dir / "mail-stop.sqlite3").is_file():
                    raise InputError("No saved cases here.")
                changed = ctx.ledger().correct_observation(body["id"], body["piece_id"])
                return json_response(HTTPStatus.OK, {"correction_added": changed, "external_actions": 0})
            if path == "/api/attach-directory-route":
                ident = body.get("id")
                dir_id = body.get("directory_id")
                if not isinstance(ident, str) or not isinstance(dir_id, str):
                    raise InputError("Both id and directory_id are required.")
                route = dict(route_template(dir_id))
                route["checked_on"] = date.today().isoformat()
                route["verification"] = "verified"
                for key in ("scope_confirmed", "authority_confirmed", "steps_confirmed"):
                    if body.get(key) is not True:
                        raise InputError("Individually verify scope, authority and required steps first.")
                    route[key] = True
                if next_step(ctx.ledger().get(ident))["next"] != "verify_route":
                    raise InputError("Inspect the existing route and case before making changes.")
                changed = attach(ctx.ledger(), ident, route)
                return json_response(HTTPStatus.OK, {"route_added": changed, "next_step": next_step(ctx.ledger().get(ident))})
            if path == "/api/record":
                ident = body.get("id")
                if not isinstance(ident, str):
                    raise InputError("Draft id is required.")
                event = validate_event(
                    body.get("event"),
                    body.get("source"),
                    body.get("evidence"),
                    body.get("observed_on"),
                    body.get("reference"),
                )
                added = ctx.ledger().record(ident, event, review_on=body.get("review_on"))
                return json_response(HTTPStatus.OK, {"event_added": added, "summary": ctx.ledger().get(ident)["summary"]})
            if path == "/api/execute-preview":
                ident = body.get("id")
                channel = body.get("channel")
                if not isinstance(ident, str) or channel not in {"email", "form"}:
                    raise InputError("Provide draft id and channel ('email' or 'form').")
                if channel == "email":
                    res = execute_email(ctx.ledger(), ident, from_email=body.get("from_email") or "user@example.invalid", send=False)
                else:
                    res = execute_form(
                        ctx.ledger(),
                        ident,
                        contact_name=body.get("contact_name") or "",
                        contact_email=body.get("contact_email") or "",
                        contact_phone=body.get("contact_phone") or "",
                        launch=False,
                    )
                return json_response(HTTPStatus.OK, res)
            return json_response(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        except PermissionError as exc:
            return json_response(HTTPStatus.FORBIDDEN, {"error": str(exc)})
        except (InputError, json.JSONDecodeError) as exc:
            return json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception:
            return json_response(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Unable to update local workspace."})

    return json_response(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed."})


def _make_handler(ctx: WorkspaceContext):
    class MailStopUIHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            # Never log household paths/names to stdout/stderr.
            return

        def _dispatch(self, method: str):
            if len(self.headers.get_all("Host", [])) != 1:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            body_bytes = b""
            if method == "POST":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = MAX_BODY_BYTES + 1
                if 0 < length <= MAX_BODY_BYTES:
                    body_bytes = self.rfile.read(length)
                elif length > MAX_BODY_BYTES:
                    body_bytes = b" " * (MAX_BODY_BYTES + 1)
            status, resp_headers, raw = dispatch_request(
                ctx, method, self.path, body_bytes=body_bytes, headers=dict(self.headers.items())
            )
            self.send_response(status)
            for k, v in resp_headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

    return MailStopUIHandler


def create_server(
    *,
    data_dir,
    household_path=None,
    mail_path=None,
    ledger_dir=None,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> tuple[ThreadingHTTPServer, WorkspaceContext]:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise InputError("The local review UI only binds to loopback (127.0.0.1 or localhost).")
    ctx = WorkspaceContext(data_dir=Path(data_dir), household_path=household_path, mail_path=mail_path, ledger_dir=ledger_dir)
    # Fail fast if household is invalid/missing.
    ctx.load_household()
    server = ThreadingHTTPServer((host, port), _make_handler(ctx))
    return server, ctx
