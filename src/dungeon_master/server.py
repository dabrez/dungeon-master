"""Zero-dependency hosted & local interactive web app for Dungeon Master."""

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

from .engine import CapabilityDeniedError, DungeonMaster, Paladin, VerificationError

SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,64}$")

DEMO_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Dungeon Master — Agent Permissions &amp; Verification Layer</title>
  <style>
    :root {
      --bg: #0d1117;
      --card: #161b22;
      --card2: #12171e;
      --border: #30363d;
      --text: #e6edf3;
      --muted: #8b949e;
      --accent: #58a6ff;
      --green: #3fb950;
      --red: #f85149;
      --yellow: #d29922;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 28px 24px 48px;
      background: var(--bg); color: var(--text);
      font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
      max-width: 1220px; margin-inline: auto;
      line-height: 1.5;
    }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .hero {
      background: linear-gradient(135deg, #161b22 0%, #0f1621 100%);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 24px;
      margin-bottom: 20px;
    }
    .hero-top {
      display: flex; justify-content: space-between; align-items: flex-start;
      gap: 16px; flex-wrap: wrap;
    }
    h1 { margin: 0 0 8px; font-size: 26px; letter-spacing: -0.02em; }
    .lead { color: var(--muted); margin: 0 0 16px; font-size: 15px; max-width: 780px; }
    .roles {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 10px;
      margin-top: 14px;
    }
    .role {
      background: var(--card2); border: 1px solid var(--border);
      border-radius: 8px; padding: 10px 12px; font-size: 13px;
    }
    .role b { color: var(--accent); display: block; margin-bottom: 2px; }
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
    .card h2 { margin: 0 0 10px; font-size: 15px; color: var(--accent); }
    label { display: block; font-size: 12px; color: var(--muted); margin: 8px 0 4px; }
    input, textarea {
      width: 100%; padding: 8px 10px; border-radius: 6px;
      border: 1px solid var(--border); background: #0d1117; color: var(--text);
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px;
    }
    textarea { min-height: 72px; resize: vertical; }
    button {
      margin-top: 10px; padding: 8px 12px; border-radius: 6px; border: 0;
      background: var(--accent); color: #0d1117; font-weight: 600; cursor: pointer;
      font-size: 12px;
    }
    button.danger { background: var(--red); color: #fff; }
    button.warn { background: var(--yellow); color: #0d1117; }
    button.good { background: var(--green); color: #0d1117; }
    button.ghost { background: #21262d; color: var(--text); border: 1px solid var(--border); }
    .row { display: flex; gap: 8px; flex-wrap: wrap; }
    .badge {
      display: inline-block; padding: 2px 9px; border-radius: 999px;
      font-size: 11px; font-weight: 700; vertical-align: middle;
    }
    .VERIFIED, .ACTIVE, .APPROVED { background: rgba(63,185,80,.2); color: var(--green); }
    .UNVERIFIED, .REVOKED, .REJECTED, .EXPIRED { background: rgba(248,81,73,.2); color: var(--red); }
    .FLAGGED, .PENDING, .ROTATED { background: rgba(210,153,34,.2); color: var(--yellow); }
    pre {
      background: #0d1117; border: 1px solid var(--border); border-radius: 6px;
      padding: 10px; overflow: auto; font-size: 11px; max-height: 240px;
      margin: 8px 0 0;
    }
    #toast {
      margin-bottom: 14px; padding: 10px 12px; border-radius: 6px;
      border: 1px solid var(--border); background: #161b22; font-size: 13px;
      display: none;
    }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--muted); }
  </style>
</head>
<body>
  <section class="hero">
    <div class="hero-top">
      <div>
        <h1>Dungeon Master <span id="policyBadge" class="badge FLAGGED">Policy v1</span></h1>
        <p class="lead">
          An open-source (Apache 2.0) <b>agent permissions &amp; verification layer</b> built around
          <code>Propose → Verify → Rotate</code>. Agents don't get standing write ownership—they get
          short-lived, scoped capability tokens. Every write is staged, hashed, verified, and logged
          to a tamper-evident audit chain.
        </p>
      </div>
      <div class="row" style="align-items:center;">
        <a href="https://github.com/dabrez/dungeon-master" target="_blank" rel="noopener noreferrer">
          <button class="ghost" style="margin-top:0;">GitHub (Apache 2.0)</button>
        </a>
        <button class="ghost" style="margin-top:0;" onclick="resetSession()">Reset Sandbox</button>
      </div>
    </div>

    <div class="roles">
      <div class="role"><b>Dungeon Master</b>Issues scoped, expiring capability tokens (paths, tools, TTL, policy version) and rotates party permissions.</div>
      <div class="role"><b>Rogue (Agent)</b>Proposes a write using an active token. Out-of-scope paths or tools immediately revoke the token.</div>
      <div class="role"><b>Paladin (Verifier)</b>Reviews and signs off on the proposal hash (rotating the token), or rejects it (revoking &amp; rotating).</div>
      <div class="role"><b>Beholder (Watcher)</b>Enforces SHA-256 integrity, invalidates verified files on external edits, and flags stale artifacts on policy bumps.</div>
    </div>
  </section>

  <div class="toolbar">
    <div class="mono">Isolated Browser Sandbox: <span id="sessionLabel">...</span></div>
    <div class="mono">Run locally: <code>pip install -e . &amp;&amp; dm serve</code></div>
  </div>

  <div id="toast"></div>

  <div class="grid">
    <div class="card">
      <h2>1. Dungeon Master — Issue Token</h2>
      <label>Rogue Actor</label>
      <input id="actor" value="rogue-1" />
      <label>Allowed Paths (comma-separated)</label>
      <input id="paths" value="docs/memo.md" />
      <label>Allowed Tools (comma-separated)</label>
      <input id="tools" value="write_file" />
      <label>TTL (seconds)</label>
      <input id="ttl" type="number" value="900" />
      <button onclick="issueToken()">Issue Scoped Token</button>
    </div>

    <div class="card">
      <h2>2. Rogue — Propose Write</h2>
      <label>Token ID</label>
      <input id="propToken" placeholder="tok_..." />
      <label>Target Path</label>
      <input id="propPath" value="docs/memo.md" />
      <label>Tool</label>
      <input id="propTool" value="write_file" />
      <label>Proposed Content</label>
      <textarea id="propContent">Draft memo v1 from rogue-1</textarea>
      <div class="row">
        <button onclick="proposeWrite()">Propose Write</button>
        <button class="danger" onclick="proposeOutOfScope()">Try Out-of-Scope Path</button>
      </div>
    </div>

    <div class="card">
      <h2>3. Paladin — Verify &amp; Rotate</h2>
      <label>Proposal ID</label>
      <input id="verProposal" placeholder="prop_..." />
      <label>Paladin Verifier</label>
      <input id="verifier" value="paladin-alice" />
      <label>Rotate Next Token To</label>
      <input id="nextActor" value="rogue-2" />
      <div class="row">
        <button class="good" onclick="verifyProposal()">Verify &amp; Rotate</button>
        <button class="danger" onclick="rejectProposal()">Reject &amp; Revoke</button>
      </div>
    </div>

    <div class="card">
      <h2>4. Beholder — Gate &amp; Invalidation</h2>
      <label>Artifact Path</label>
      <input id="checkPath" value="docs/memo.md" />
      <div class="row">
        <button onclick="checkExport()">Check Export Gate</button>
        <button class="warn" onclick="tamperArtifact()">Simulate External Edit</button>
        <button class="warn" onclick="bumpPolicy()">Bump Policy Version</button>
        <button class="ghost" onclick="verifyAudit()">Verify Audit Chain</button>
      </div>
      <pre id="gateOut">Ready. Start at Step 1 by issuing a token.</pre>
    </div>
  </div>

  <div class="grid" style="margin-top:16px;">
    <div class="card">
      <h2>Tokens</h2>
      <pre id="tokensOut">{}</pre>
    </div>
    <div class="card">
      <h2>Proposals</h2>
      <pre id="proposalsOut">{}</pre>
    </div>
    <div class="card">
      <h2>Artifacts</h2>
      <pre id="artifactsOut">{}</pre>
    </div>
    <div class="card">
      <h2>Audit Log (Hash-Chained JSONL)</h2>
      <pre id="auditOut">[]</pre>
    </div>
  </div>

<script>
function getSessionId() {
  let sid = localStorage.getItem('dm_session_id');
  if (!sid || !/^[a-zA-Z0-9_-]{8,64}$/.test(sid)) {
    sid = 'sess_' + Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
    localStorage.setItem('dm_session_id', sid);
  }
  return sid;
}
const SESSION_ID = getSessionId();
document.getElementById('sessionLabel').textContent = SESSION_ID;

async function api(path, body) {
  const headers = { 'X-Session-Id': SESSION_ID };
  const opts = body === undefined
    ? { method: 'GET', headers }
    : { method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || 'Request failed');
  return data;
}
function toast(msg, ok = true) {
  const el = document.getElementById('toast');
  el.style.display = 'block';
  el.style.borderColor = ok ? '#3fb950' : '#f85149';
  el.textContent = msg;
}
async function refresh() {
  const data = await api('/api/state');
  document.getElementById('policyBadge').textContent = 'Policy v' + data.state.policy_version;
  document.getElementById('tokensOut').textContent = JSON.stringify(data.state.tokens, null, 2);
  document.getElementById('proposalsOut').textContent = JSON.stringify(data.state.proposals, null, 2);
  document.getElementById('artifactsOut').textContent = JSON.stringify(data.state.artifacts, null, 2);
  document.getElementById('auditOut').textContent = JSON.stringify(data.audit.slice(-15), null, 2);
}
async function resetSession() {
  await api('/api/reset', {});
  document.getElementById('propToken').value = '';
  document.getElementById('verProposal').value = '';
  document.getElementById('propPath').value = 'docs/memo.md';
  document.getElementById('gateOut').textContent = 'Sandbox reset.';
  toast('Sandbox reset to clean state.');
  await refresh();
}
async function issueToken() {
  try {
    const tok = await api('/api/issue', {
      actor: document.getElementById('actor').value,
      paths: document.getElementById('paths').value.split(',').map(s => s.trim()).filter(Boolean),
      tools: document.getElementById('tools').value.split(',').map(s => s.trim()).filter(Boolean),
      ttl: Number(document.getElementById('ttl').value || 900),
    });
    document.getElementById('propToken').value = tok.token_id;
    toast('Issued token ' + tok.token_id + ' to ' + tok.actor);
    await refresh();
  } catch (e) { toast(e.message, false); await refresh(); }
}
async function proposeWrite() {
  try {
    const prop = await api('/api/propose', {
      token_id: document.getElementById('propToken').value,
      path: document.getElementById('propPath').value,
      tool: document.getElementById('propTool').value,
      content: document.getElementById('propContent').value,
    });
    document.getElementById('verProposal').value = prop.proposal_id;
    toast('Proposal ' + prop.proposal_id + ' staged for verification');
    await refresh();
  } catch (e) { toast(e.message, false); await refresh(); }
}
async function proposeOutOfScope() {
  document.getElementById('propPath').value = 'secrets/keys.txt';
  await proposeWrite();
}
async function verifyProposal() {
  try {
    const res = await api('/api/verify', {
      proposal_id: document.getElementById('verProposal').value,
      verifier: document.getElementById('verifier').value,
      next_actor: document.getElementById('nextActor').value || null,
    });
    if (res.next_token) document.getElementById('propToken').value = res.next_token.token_id;
    toast('Verified! Artifact is VERIFIED and token rotated.');
    await refresh();
  } catch (e) { toast(e.message, false); await refresh(); }
}
async function rejectProposal() {
  try {
    const res = await api('/api/reject', {
      proposal_id: document.getElementById('verProposal').value,
      verifier: document.getElementById('verifier').value,
      reason: 'Failed Paladin review',
      next_actor: document.getElementById('nextActor').value || null,
    });
    if (res.next_token) document.getElementById('propToken').value = res.next_token.token_id;
    toast('Rejected! Token revoked & rotated.', false);
    await refresh();
  } catch (e) { toast(e.message, false); await refresh(); }
}
async function checkExport() {
  const res = await api('/api/check', { path: document.getElementById('checkPath').value });
  document.getElementById('gateOut').textContent = JSON.stringify(res, null, 2);
  toast(res.message, res.allowed);
  await refresh();
}
async function tamperArtifact() {
  try {
    const res = await api('/api/tamper', { path: document.getElementById('checkPath').value });
    document.getElementById('gateOut').textContent = JSON.stringify(res, null, 2);
    toast('Simulated external edit! Beholder invalidated verification.', false);
    await refresh();
  } catch (e) { toast(e.message, false); }
}
async function bumpPolicy() {
  const res = await api('/api/policy-bump', { reason: 'New compliance rule' });
  toast('Policy bumped to v' + res.policy_version + ' — stale artifacts FLAGGED');
  await refresh();
}
async function verifyAudit() {
  const res = await api('/api/audit-verify');
  document.getElementById('gateOut').textContent = JSON.stringify(res, null, 2);
  toast(res.message, res.valid);
}
refresh();
</script>
</body>
</html>
"""


class DemoHandler(BaseHTTPRequestHandler):
    """HTTP handler with per-session isolated DungeonMaster workspaces."""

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
        sessions_dir = Path(tempfile.gettempdir()) / "dm_sessions"
        session_path = (sessions_dir / raw_sid).resolve()
        session_path.relative_to(sessions_dir.resolve())
        return session_path

    def _get_dm(self) -> tuple[DungeonMaster, Paladin]:
        dm = DungeonMaster(self._session_root())
        dm.init()
        return dm, Paladin(dm)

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
            body = DEMO_HTML.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        try:
            dm, _ = self._get_dm()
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
                dm, _ = self._get_dm()
                self._send_json(HTTPStatus.OK, {"reset": True, "policy_version": dm.get_state()["policy_version"]})
                return

            dm, paladin = self._get_dm()
            data = self._read_json()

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
