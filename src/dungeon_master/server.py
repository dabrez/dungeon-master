"""Zero-dependency D&D-themed hosted & local web app + blog for Dungeon Master."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .agent365 import Agent365Bridge
from .engine import CapabilityDeniedError, DungeonMaster, Paladin, VerificationError

SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,64}$")

SHARED_CSS = """
  :root {
    --bg: #0b0a0e;
    --card: #15121b;
    --card2: #1c1824;
    --border: #3a3147;
    --gold: #d4af37;
    --gold-dim: #9e8228;
    --text: #efe9dc;
    --muted: #a69bb3;
    --emerald: #3fb978;
    --crimson: #e05252;
    --amber: #e0a938;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 28px 24px 56px;
    background: radial-gradient(circle at top, #1b1626 0%, var(--bg) 55%);
    color: var(--text);
    font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
    max-width: 1240px; margin-inline: auto;
    line-height: 1.55;
  }
  h1, h2, h3 {
    font-family: Georgia, "Times New Roman", serif;
    letter-spacing: 0.01em;
  }
  a { color: var(--gold); text-decoration: none; }
  a:hover { text-decoration: underline; }
  .nav {
    display: flex; justify-content: space-between; align-items: center;
    gap: 14px; flex-wrap: wrap;
    padding-bottom: 14px; margin-bottom: 20px;
    border-bottom: 1px solid var(--border);
  }
  .brand { font-family: Georgia, "Times New Roman", serif; font-size: 20px; color: var(--gold); font-weight: 700; }
  .nav-links { display: flex; gap: 16px; align-items: center; flex-wrap: wrap; font-size: 14px; }
  .hero {
    background: linear-gradient(145deg, #1b1625 0%, #120f18 100%);
    border: 1px solid var(--gold-dim);
    box-shadow: 0 0 28px rgba(212, 175, 55, 0.08);
    border-radius: 12px;
    padding: 24px;
    margin-bottom: 20px;
  }
  .hero-top {
    display: flex; justify-content: space-between; align-items: flex-start;
    gap: 16px; flex-wrap: wrap;
  }
  h1 { margin: 0 0 8px; font-size: 28px; color: var(--gold); }
  .lead { color: var(--muted); margin: 0 0 14px; font-size: 15px; max-width: 820px; }
  .roles {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 10px;
    margin-top: 14px;
  }
  .role {
    background: var(--card2); border: 1px solid var(--border);
    border-radius: 8px; padding: 11px 13px; font-size: 13px;
  }
  .role b { color: var(--gold); display: block; margin-bottom: 3px; font-family: Georgia, serif; }
  .toolbar {
    display: flex; justify-content: space-between; align-items: center;
    gap: 12px; flex-wrap: wrap; margin-bottom: 14px;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
    gap: 16px;
  }
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 10px; padding: 16px;
  }
  .card h2 { margin: 0 0 10px; font-size: 16px; color: var(--gold); }
  label { display: block; font-size: 12px; color: var(--muted); margin: 8px 0 4px; }
  input, textarea, select {
    width: 100%; padding: 8px 10px; border-radius: 6px;
    border: 1px solid var(--border); background: #0b0a0e; color: var(--text);
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px;
  }
  textarea { min-height: 70px; resize: vertical; }
  button {
    margin-top: 10px; padding: 8px 12px; border-radius: 6px; border: 1px solid transparent;
    background: var(--gold); color: #0b0a0e; font-weight: 700; cursor: pointer;
    font-size: 12px;
  }
  button.danger { background: var(--crimson); color: #fff; }
  button.warn { background: var(--amber); color: #0b0a0e; }
  button.good { background: var(--emerald); color: #0b0a0e; }
  button.ghost { background: var(--card2); color: var(--text); border-color: var(--border); }
  .row { display: flex; gap: 8px; flex-wrap: wrap; }
  .badge {
    display: inline-block; padding: 2px 9px; border-radius: 999px;
    font-size: 11px; font-weight: 700; vertical-align: middle;
    font-family: ui-sans-serif, system-ui, sans-serif;
  }
  .VERIFIED, .ACTIVE, .APPROVED { background: rgba(63,185,120,.2); color: var(--emerald); border: 1px solid rgba(63,185,120,.4); }
  .UNVERIFIED, .REVOKED, .REJECTED, .EXPIRED { background: rgba(224,82,82,.2); color: var(--crimson); border: 1px solid rgba(224,82,82,.4); }
  .FLAGGED, .PENDING, .ROTATED { background: rgba(224,169,56,.2); color: var(--amber); border: 1px solid rgba(224,169,56,.4); }
  pre, code {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }
  pre {
    background: #0b0a0e; border: 1px solid var(--border); border-radius: 6px;
    padding: 10px; overflow: auto; font-size: 11px; max-height: 240px;
    margin: 8px 0 0;
  }
  #toast {
    margin-bottom: 14px; padding: 10px 12px; border-radius: 6px;
    border: 1px solid var(--border); background: var(--card2); font-size: 13px;
    display: none;
  }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--muted); }
"""

DEMO_HTML = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Dungeon Master — Arcane Agent Permissions &amp; Agent 365</title>
  <style>{SHARED_CSS}</style>
</head>
<body>
  <nav class="nav">
    <div class="brand">&#9876;&#65039; Dungeon Master</div>
    <div class="nav-links">
      <a href="/">The Guild Hall (Sandbox)</a>
      <a href="/blog">The Chronicle (Blog: Microsoft Agent 365)</a>
      <a href="https://github.com/dabrez/dungeon-master" target="_blank" rel="noopener noreferrer">GitHub (Apache 2.0)</a>
    </div>
  </nav>

  <section class="hero">
    <div class="hero-top">
      <div>
        <h1>The Guild Hall <span id="policyBadge" class="badge FLAGGED">Edict v1</span></h1>
        <p class="lead">
          An open-source (Apache 2.0) <b>agent permissions &amp; verification layer</b> built on
          <code>Propose → Verify → Rotate</code>—with native support for
          <b>Microsoft Agent 365</b> Blueprints, Sponsors, Least Privilege, and Conditional Access.
          Rogues never hold standing ownership; every quest requires a scoped, expiring writ.
        </p>
      </div>
      <div class="row" style="align-items:center;">
        <a href="/blog"><button style="margin-top:0;">Read the Agent 365 Blog</button></a>
        <button class="ghost" style="margin-top:0;" onclick="resetSession()">Reset Tavern Sandbox</button>
      </div>
    </div>

    <div class="roles">
      <div class="role"><b>&#128081; Dungeon Master</b>Issues scoped, expiring capability writs (paths, tools, TTL, edict version) and rotates party permissions.</div>
      <div class="role"><b>&#128481;&#65039; Rogue (Agent)</b>Proposes a write under an active writ. Out-of-scope paths or tools shatter the writ immediately.</div>
      <div class="role"><b>&#128737;&#65039; Paladin (Verifier)</b>Swears verification on the proposal's SHA-256 hash (rotating the writ), or rejects it (revoking &amp; rotating).</div>
      <div class="role"><b>&#128065;&#65039; Beholder (Watcher)</b>Guards file integrity, strips verification on external tampering, and flags stale artifacts on policy bumps.</div>
    </div>
  </section>

  <div class="toolbar">
    <div class="mono">Isolated Tavern Table: <span id="sessionLabel">...</span></div>
    <div class="mono">CLI: <code>pip install -e . &amp;&amp; dm serve</code></div>
  </div>

  <div id="toast"></div>

  <div class="card" style="margin-bottom:16px; border-color: var(--gold-dim);">
    <h2>&#128220; Microsoft Agent 365 — Blueprint &amp; Sponsor Forge</h2>
    <div class="grid">
      <div>
        <label>Blueprint Name</label>
        <input id="bpName" value="Legal-Memo-Agent-Blueprint" />
        <label>Designated Business Sponsor (Required)</label>
        <input id="bpSponsor" value="alice.sponsor@contoso.com" />
        <label>Graph / Tool Scopes (comma-separated)</label>
        <input id="bpScopes" value="Files.ReadWrite.Selected, Sites.Selected" />
      </div>
      <div>
        <label>Allowed Paths</label>
        <input id="bpPaths" value="docs/memo.md" />
        <label>Allowed Tools</label>
        <input id="bpTools" value="write_file" />
        <div class="row">
          <div style="flex:1;">
            <label>Environment</label>
            <select id="bpEnv"><option>Production</option><option>Staging</option><option>Blocked</option></select>
          </div>
          <div style="flex:1;">
            <label>DataSensitivity</label>
            <select id="bpSens"><option>High</option><option>Standard</option></select>
          </div>
        </div>
      </div>
      <div>
        <label>Active Blueprint ID</label>
        <input id="bpId" placeholder="bp_..." />
        <label>Agent Instance ID</label>
        <input id="a365Agent" value="copilot-rogue-01" />
        <div class="row">
          <button onclick="registerBlueprint()">Register Blueprint</button>
          <button class="danger" onclick="testBlockedScope()">Test Blocked Scope</button>
          <button class="good" onclick="spawnA365Token()">Spawn Agent Token</button>
        </div>
      </div>
    </div>
  </div>

  <div class="grid">
    <div class="card">
      <h2>1. Dungeon Master — Issue Writ</h2>
      <label>Rogue Actor</label>
      <input id="actor" value="rogue-1" />
      <label>Allowed Paths (comma-separated)</label>
      <input id="paths" value="docs/memo.md" />
      <label>Allowed Tools (comma-separated)</label>
      <input id="tools" value="write_file" />
      <label>TTL (seconds)</label>
      <input id="ttl" type="number" value="900" />
      <button onclick="issueToken()">Issue Scoped Writ</button>
    </div>

    <div class="card">
      <h2>2. Rogue — Propose Gambit</h2>
      <label>Writ / Token ID</label>
      <input id="propToken" placeholder="tok_..." />
      <label>Target Scroll (Path)</label>
      <input id="propPath" value="docs/memo.md" />
      <label>Tool</label>
      <input id="propTool" value="write_file" />
      <label>Proposed Content</label>
      <textarea id="propContent">Draft decree v1 from the Rogue</textarea>
      <div class="row">
        <button onclick="proposeWrite()">Propose Write</button>
        <button class="danger" onclick="proposeOutOfScope()">Raid Forbidden Vault</button>
      </div>
    </div>

    <div class="card">
      <h2>3. Paladin — Oath &amp; Rotation</h2>
      <label>Proposal ID</label>
      <input id="verProposal" placeholder="prop_..." />
      <label>Paladin Verifier</label>
      <input id="verifier" value="paladin-alice" />
      <label>Rotate Next Writ To</label>
      <input id="nextActor" value="rogue-2" />
      <div class="row">
        <button class="good" onclick="verifyProposal()">Verify &amp; Rotate</button>
        <button class="danger" onclick="rejectProposal()">Reject &amp; Revoke</button>
      </div>
    </div>

    <div class="card">
      <h2>4. Beholder — Gaze &amp; Export Gate</h2>
      <label>Artifact Path</label>
      <input id="checkPath" value="docs/memo.md" />
      <div class="row">
        <button onclick="checkExport()">Check Export Gate</button>
        <button class="warn" onclick="tamperArtifact()">Simulate Tampering</button>
        <button class="warn" onclick="bumpPolicy()">Bump Edict Version</button>
        <button class="ghost" onclick="verifyAudit()">Verify Chronicle Chain</button>
      </div>
      <pre id="gateOut">Ready. Register an Agent 365 Blueprint or issue a writ to begin.</pre>
    </div>
  </div>

  <div class="grid" style="margin-top:16px;">
    <div class="card">
      <h2>Agent 365 Blueprints</h2>
      <pre id="blueprintsOut">{{}}</pre>
    </div>
    <div class="card">
      <h2>Active &amp; Rotated Writs (Tokens)</h2>
      <pre id="tokensOut">{{}}</pre>
    </div>
    <div class="card">
      <h2>Proposals &amp; Artifacts</h2>
      <pre id="artifactsOut">{{}}</pre>
    </div>
    <div class="card">
      <h2>Hash-Chained Chronicle (Audit Log)</h2>
      <pre id="auditOut">[]</pre>
    </div>
  </div>

<script>
function getSessionId() {{
  let sid = localStorage.getItem('dm_session_id');
  if (!sid || !/^[a-zA-Z0-9_-]{{8,64}}$/.test(sid)) {{
    sid = 'sess_' + Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
    localStorage.setItem('dm_session_id', sid);
  }}
  return sid;
}}
const SESSION_ID = getSessionId();
document.getElementById('sessionLabel').textContent = SESSION_ID;

async function api(path, body) {{
  const headers = {{ 'X-Session-Id': SESSION_ID }};
  const opts = body === undefined
    ? {{ method: 'GET', headers }}
    : {{ method: 'POST', headers: {{ ...headers, 'Content-Type': 'application/json' }}, body: JSON.stringify(body) }};
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || 'Request failed');
  return data;
}}
function toast(msg, ok = true) {{
  const el = document.getElementById('toast');
  el.style.display = 'block';
  el.style.borderColor = ok ? '#3fb978' : '#e05252';
  el.textContent = msg;
}}
async function refresh() {{
  const data = await api('/api/state');
  document.getElementById('policyBadge').textContent = 'Edict v' + data.state.policy_version;
  document.getElementById('blueprintsOut').textContent = JSON.stringify(data.state.blueprints || {{}}, null, 2);
  document.getElementById('tokensOut').textContent = JSON.stringify(data.state.tokens, null, 2);
  document.getElementById('artifactsOut').textContent = JSON.stringify({{
    proposals: data.state.proposals,
    artifacts: data.state.artifacts
  }}, null, 2);
  document.getElementById('auditOut').textContent = JSON.stringify(data.audit.slice(-15), null, 2);
}}
async function resetSession() {{
  await api('/api/reset', {{}});
  document.getElementById('bpId').value = '';
  document.getElementById('propToken').value = '';
  document.getElementById('verProposal').value = '';
  document.getElementById('propPath').value = 'docs/memo.md';
  document.getElementById('gateOut').textContent = 'Tavern sandbox reset.';
  toast('Tavern sandbox reset to clean state.');
  await refresh();
}}
async function registerBlueprint() {{
  try {{
    const bp = await api('/api/a365/register', {{
      name: document.getElementById('bpName').value,
      sponsor: document.getElementById('bpSponsor').value,
      scopes: document.getElementById('bpScopes').value.split(',').map(s => s.trim()).filter(Boolean),
      paths: document.getElementById('bpPaths').value.split(',').map(s => s.trim()).filter(Boolean),
      tools: document.getElementById('bpTools').value.split(',').map(s => s.trim()).filter(Boolean),
      environment: document.getElementById('bpEnv').value,
      sensitivity: document.getElementById('bpSens').value,
    }});
    document.getElementById('bpId').value = bp.blueprint_id;
    toast('Registered Agent 365 Blueprint ' + bp.blueprint_id + ' (Sponsor: ' + bp.sponsor + ')');
    await refresh();
  }} catch (e) {{ toast(e.message, false); await refresh(); }}
}}
async function testBlockedScope() {{
  document.getElementById('bpScopes').value = 'Directory.ReadWrite.All';
  await registerBlueprint();
}}
async function spawnA365Token() {{
  try {{
    const tok = await api('/api/a365/spawn', {{
      blueprint_id: document.getElementById('bpId').value,
      agent_id: document.getElementById('a365Agent').value,
      scopes: document.getElementById('bpScopes').value.split(',').map(s => s.trim()).filter(Boolean),
    }});
    document.getElementById('propToken').value = tok.token_id;
    toast('Spawned Agent 365 token ' + tok.token_id + ' for ' + tok.actor);
    await refresh();
  }} catch (e) {{ toast(e.message, false); await refresh(); }}
}}
async function issueToken() {{
  try {{
    const tok = await api('/api/issue', {{
      actor: document.getElementById('actor').value,
      paths: document.getElementById('paths').value.split(',').map(s => s.trim()).filter(Boolean),
      tools: document.getElementById('tools').value.split(',').map(s => s.trim()).filter(Boolean),
      ttl: Number(document.getElementById('ttl').value || 900),
    }});
    document.getElementById('propToken').value = tok.token_id;
    toast('Issued writ ' + tok.token_id + ' to ' + tok.actor);
    await refresh();
  }} catch (e) {{ toast(e.message, false); await refresh(); }}
}}
async function proposeWrite() {{
  try {{
    const prop = await api('/api/propose', {{
      token_id: document.getElementById('propToken').value,
      path: document.getElementById('propPath').value,
      tool: document.getElementById('propTool').value,
      content: document.getElementById('propContent').value,
    }});
    document.getElementById('verProposal').value = prop.proposal_id;
    toast('Gambit ' + prop.proposal_id + ' staged for Paladin review');
    await refresh();
  }} catch (e) {{ toast(e.message, false); await refresh(); }}
}}
async function proposeOutOfScope() {{
  document.getElementById('propPath').value = 'secrets/vault.txt';
  await proposeWrite();
}}
async function verifyProposal() {{
  try {{
    const res = await api('/api/verify', {{
      proposal_id: document.getElementById('verProposal').value,
      verifier: document.getElementById('verifier').value,
      next_actor: document.getElementById('nextActor').value || null,
    }});
    if (res.next_token) document.getElementById('propToken').value = res.next_token.token_id;
    toast('Paladin verified! Artifact sealed and writ rotated.');
    await refresh();
  }} catch (e) {{ toast(e.message, false); await refresh(); }}
}}
async function rejectProposal() {{
  try {{
    const res = await api('/api/reject', {{
      proposal_id: document.getElementById('verProposal').value,
      verifier: document.getElementById('verifier').value,
      reason: 'Failed Paladin inspection',
      next_actor: document.getElementById('nextActor').value || null,
    }});
    if (res.next_token) document.getElementById('propToken').value = res.next_token.token_id;
    toast('Rejected! Writ shattered & rotated.', false);
    await refresh();
  }} catch (e) {{ toast(e.message, false); await refresh(); }}
}}
async function checkExport() {{
  const res = await api('/api/check', {{ path: document.getElementById('checkPath').value }});
  document.getElementById('gateOut').textContent = JSON.stringify(res, null, 2);
  toast(res.message, res.allowed);
  await refresh();
}}
async function tamperArtifact() {{
  try {{
    const res = await api('/api/tamper', {{ path: document.getElementById('checkPath').value }});
    document.getElementById('gateOut').textContent = JSON.stringify(res, null, 2);
    toast('External edit detected! Beholder invalidated verification.', false);
    await refresh();
  }} catch (e) {{ toast(e.message, false); }}
}}
async function bumpPolicy() {{
  const res = await api('/api/policy-bump', {{ reason: 'New Guild Edict' }});
  toast('Edict bumped to v' + res.policy_version + ' — stale artifacts FLAGGED');
  await refresh();
}}
async function verifyAudit() {{
  const res = await api('/api/audit-verify');
  document.getElementById('gateOut').textContent = JSON.stringify(res, null, 2);
  toast(res.message, res.valid);
}}
refresh();
</script>
</body>
</html>
"""

BLOG_HTML = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>The Chronicle — Why Microsoft Agent 365 Agrees With Rotating Agent Permissions</title>
  <style>
    {SHARED_CSS}
    article {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 32px;
      max-width: 860px;
      margin-inline: auto;
    }}
    article h1 {{ font-size: 30px; line-height: 1.25; }}
    article h2 {{ color: var(--gold); margin-top: 28px; font-size: 20px; }}
    article p, article li {{ color: #dcd4c4; font-size: 15px; line-height: 1.7; }}
    .meta {{ color: var(--muted); font-size: 13px; margin-bottom: 22px; }}
    table {{
      width: 100%; border-collapse: collapse; margin: 18px 0; font-size: 13px;
    }}
    th, td {{
      border: 1px solid var(--border); padding: 10px 12px; text-align: left;
    }}
    th {{ background: var(--card2); color: var(--gold); }}
  </style>
</head>
<body>
  <nav class="nav">
    <div class="brand">&#9876;&#65039; Dungeon Master</div>
    <div class="nav-links">
      <a href="/">The Guild Hall (Sandbox)</a>
      <a href="/blog">The Chronicle (Blog)</a>
      <a href="https://github.com/dabrez/dungeon-master" target="_blank" rel="noopener noreferrer">GitHub (Apache 2.0)</a>
    </div>
  </nav>

  <article>
    <h1>Why Microsoft's Agent 365 Architecture Agrees With Rotating Agent Permissions</h1>
    <div class="meta">Published in The Chronicle &bull; Apache 2.0 Open Source &bull; Dungeon Master + Entra Agent ID</div>

    <p>
      For years, governance tools treated AI-assisted work like a static spreadsheet: assign one
      <code>Named Owner</code>, check a box when they sign off, and call it done. That model collapses
      the moment autonomous agents enter the loop. Agents don't own one document forever—they execute
      dozens of short-lived micro-tasks across different tools, repositories, and sensitivity boundaries.
    </p>

    <p>
      Microsoft's <b>Agent 365</b> and <b>Entra Agent ID</b> architecture arrives at the exact same
      conclusion: AI agents cannot be governed with static human ownership or standing high-privilege
      credentials. They require scoped templates, explicit accountability, least-privilege guardrails,
      and continuous policy evaluation.
    </p>

    <h2>1. Agent Identity Blueprints vs. Standing Ownership</h2>
    <p>
      In Entra Agent ID, administrators don't hand-craft permanent credentials for every spawned agent.
      Instead, they define an <b>Agent Identity Blueprint</b>—a centralized template that governs
      OAuth flows, allowed scopes, and credential rotation across every agent instance created from it.
    </p>
    <p>
      In <b>Dungeon Master</b>, the <code>DungeonMaster</code> authority plays the exact same role:
      a <code>Rogue</code> agent never receives blanket write access. It receives a short-lived,
      scoped capability writ (<code>allowed_paths</code>, <code>allowed_tools</code>, <code>ttl</code>,
      <code>policy_version</code>) that expires or rotates after every verification cycle.
    </p>

    <h2>2. Sponsors &amp; Business Accountability</h2>
    <p>
      Microsoft Agent 365 distinguishes between technical configuration and business accountability by
      requiring a designated <b>Sponsor</b> on every blueprint and agent identity. If an agent behaves
      anomalously or its justification expires, the Sponsor is accountable.
    </p>
    <p>
      Dungeon Master enforces this directly in its Agent 365 bridge: registering a blueprint without
      a designated <code>sponsor</code> is rejected, and every spawned token records its Sponsor in the
      hash-chained audit chronicle.
    </p>

    <h2>3. Blocking High-Privilege Scopes (Least Privilege)</h2>
    <p>
      Entra Agent ID explicitly blocks agents from requesting or receiving high-privilege Microsoft Graph
      directory roles (such as <code>Directory.ReadWrite.All</code> or
      <code>RoleManagement.ReadWrite.Directory</code>). Dungeon Master mirrors this guardrail: any
      attempt to register a blueprint or spawn a token with blocked tenant-wide scopes is denied before
      a single tool call runs.
    </p>

    <h2>4. Where Dungeon Master Completes the Loop</h2>
    <p>
      Entra Agent ID gives an agent a governed <i>identity</i> and OAuth boundary. What happens
      <i>inside</i> the workspace—between the moment an agent proposes a file edit and the moment it
      ships—still needs an execution loop:
    </p>

    <table>
      <thead>
        <tr>
          <th>Microsoft Agent 365 / Entra Concept</th>
          <th>Dungeon Master Equivalent</th>
          <th>What It Prevents</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Agent Identity Blueprint</td>
          <td><code>AgentBlueprint</code> + <code>DungeonMaster</code></td>
          <td>Shadow agents &amp; standing credentials</td>
        </tr>
        <tr>
          <td>Designated Sponsor</td>
          <td>Mandatory <code>sponsor</code> field + Chronicle</td>
          <td>Orphaned or unaccountable automation</td>
        </tr>
        <tr>
          <td>Least Privilege (Blocked Graph Roles)</td>
          <td><code>BLOCKED_HIGH_PRIVILEGE_SCOPES</code> + path/tool scope</td>
          <td>Privilege escalation &amp; out-of-scope writes</td>
        </tr>
        <tr>
          <td>Conditional Access (Security Attributes)</td>
          <td>TTL caps on <code>DataSensitivity=High</code> &amp; <code>Blocked</code> envs</td>
          <td>Long-lived tokens in sensitive environments</td>
        </tr>
        <tr>
          <td>Sign-in &amp; Audit Logs</td>
          <td><code>Propose → Verify → Rotate</code> + SHA-256 JSONL chain</td>
          <td>Unverified writes, silent edits, &amp; stale policies</td>
        </tr>
      </tbody>
    </table>

    <p>
      Together, identity governance (Entra Agent ID) and artifact-level verification
      (<code>Propose → Verify → Rotate</code>) mean an agent can never silently overwrite a verified
      artifact, reuse an old permission after a policy bump, or bypass review.
    </p>

    <p style="margin-top:24px;">
      <a href="/"><button style="margin-top:0;">Try It Live in The Guild Hall &rarr;</button></a>
    </p>
  </article>
</body>
</html>
"""


class DemoHandler(BaseHTTPRequestHandler):
    """HTTP handler with per-session isolated DungeonMaster + Agent365 workspaces."""

    def __init__(self, base_root: Path, *args: Any, **kwargs: Any) -> None:
        self.base_root = base_root.resolve()
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _session_root(self) -> Path:
        raw_sid = self.headers.get("X-Session-Id", "").strip()
        if not raw_sid:
            return self.base_root
        if not SESSION_ID_RE.match(raw_sid):
            raise ValueError("Invalid X-Session-Id header")
        sessions_dir = Path(os.environ.get("DM_SESSION_DIR") or (Path(tempfile.gettempdir()) / "dm_sessions"))
        session_path = (sessions_dir / raw_sid).resolve()
        session_path.relative_to(sessions_dir.resolve())
        return session_path

    def _get_dm(self) -> tuple[DungeonMaster, Paladin, Agent365Bridge]:
        dm = DungeonMaster(self._session_root())
        dm.init()
        return dm, Paladin(dm), Agent365Bridge(dm)

    def _send_html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return

        if self.path == "/":
            self._send_html(DEMO_HTML)
            return

        if self.path == "/blog":
            self._send_html(BLOG_HTML)
            return

        try:
            dm, _, _ = self._get_dm()
            if self.path == "/api/state":
                state = dm.get_state()
                audit = [e.to_dict() for e in dm.store.audit.read_all()]
                self._send_json(HTTPStatus.OK, {"state": state, "audit": audit})
                return

            if self.path == "/api/audit-verify":
                ok, msg = dm.store.audit.verify_chain()
                self._send_json(HTTPStatus.OK, {"valid": ok, "message": msg})
                return
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        try:
            if self.path == "/api/reset":
                sroot = self._session_root()
                if sroot != self.base_root and sroot.exists():
                    shutil.rmtree(sroot)
                dm, _, _ = self._get_dm()
                self._send_json(
                    HTTPStatus.OK,
                    {"reset": True, "policy_version": dm.get_state()["policy_version"]},
                )
                return

            dm, paladin, a365 = self._get_dm()
            data = self._read_json()

            if self.path == "/api/a365/register":
                bp = a365.register_blueprint(
                    name=data["name"],
                    sponsor=data["sponsor"],
                    allowed_scopes=data["scopes"],
                    allowed_paths=data["paths"],
                    allowed_tools=data["tools"],
                    security_attributes={
                        "Environment": data.get("environment", "Production"),
                        "DataSensitivity": data.get("sensitivity", "Standard"),
                    },
                    max_ttl_seconds=int(data.get("max_ttl", 900)),
                )
                self._send_json(HTTPStatus.OK, bp.to_dict())
                return

            if self.path == "/api/a365/spawn":
                tok = a365.spawn_agent_token(
                    blueprint_id=data["blueprint_id"],
                    agent_id=data["agent_id"],
                    requested_scopes=data["scopes"],
                )
                self._send_json(HTTPStatus.OK, tok.to_dict())
                return

            if self.path == "/api/issue":
                tok = dm.issue_token(
                    actor=data["actor"],
                    allowed_paths=data["paths"],
                    allowed_tools=data["tools"],
                    ttl_seconds=int(data.get("ttl", 900)),
                )
                self._send_json(HTTPStatus.OK, tok.to_dict())
                return

            if self.path == "/api/propose":
                prop = dm.propose(
                    token_id=data["token_id"],
                    path=data["path"],
                    tool=data["tool"],
                    content=data["content"],
                )
                self._send_json(HTTPStatus.OK, prop.to_dict())
                return

            if self.path == "/api/verify":
                art, next_tok = paladin.verify(
                    proposal_id=data["proposal_id"],
                    verifier=data["verifier"],
                    next_actor=data.get("next_actor"),
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "artifact": art.to_dict(),
                        "next_token": next_tok.to_dict() if next_tok else None,
                    },
                )
                return

            if self.path == "/api/reject":
                art, next_tok = paladin.reject(
                    proposal_id=data["proposal_id"],
                    verifier=data["verifier"],
                    reason=data.get("reason", "Rejected"),
                    next_actor=data.get("next_actor"),
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "artifact": art.to_dict(),
                        "next_token": next_tok.to_dict() if next_tok else None,
                    },
                )
                return

            if self.path == "/api/check":
                ok, msg = dm.beholder.can_export(data["path"])
                self._send_json(HTTPStatus.OK, {"allowed": ok, "message": msg})
                return

            if self.path == "/api/tamper":
                rel = dm.beholder.normalize_path(data["path"])
                target = dm.store.root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                existing = target.read_text(encoding="utf-8") if target.exists() else ""
                target.write_text(existing + "\n# unverified edit\n", encoding="utf-8")
                rec = dm.beholder.scan_artifact(rel)
                self._send_json(HTTPStatus.OK, rec.to_dict())
                return

            if self.path == "/api/policy-bump":
                ver = dm.bump_policy(reason=data.get("reason", "Policy updated"))
                self._send_json(HTTPStatus.OK, {"policy_version": ver})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
        except (CapabilityDeniedError, VerificationError, KeyError, ValueError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})


def create_server(root: Path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    handler = partial(DemoHandler, root)
    return ThreadingHTTPServer((host, port), handler)


def serve(root: Path, host: str | None = None, port: int | None = None) -> None:
    bind_host = host or os.environ.get("DM_HOST", "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
    bind_port = port if port is not None else int(os.environ.get("PORT", "8765"))
    httpd = create_server(root, host=bind_host, port=bind_port)
    print(f"Dungeon Master demo running at http://{bind_host}:{bind_port} (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
