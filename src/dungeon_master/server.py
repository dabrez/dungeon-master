"""Zero-dependency 5-second interactive web demo for Dungeon Master."""

from __future__ import annotations

import json
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .engine import CapabilityDeniedError, DungeonMaster, Paladin, VerificationError

DEMO_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Dungeon Master — Propose → Verify → Rotate</title>
  <style>
    :root {
      --bg: #0d1117;
      --card: #161b22;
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
      margin: 0; padding: 24px;
      background: var(--bg); color: var(--text);
      font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
    }
    h1 { margin: 0 0 6px; font-size: 22px; }
    .sub { color: var(--muted); margin-bottom: 20px; font-size: 14px; }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
      gap: 16px;
    }
    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 10px; padding: 16px;
    }
    .card h2 { margin: 0 0 12px; font-size: 16px; color: var(--accent); }
    label { display: block; font-size: 12px; color: var(--muted); margin: 8px 0 4px; }
    input, textarea, select {
      width: 100%; padding: 8px 10px; border-radius: 6px;
      border: 1px solid var(--border); background: #0d1117; color: var(--text);
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px;
    }
    textarea { min-height: 76px; resize: vertical; }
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
      display: inline-block; padding: 2px 8px; border-radius: 999px;
      font-size: 11px; font-weight: 700;
    }
    .VERIFIED, .ACTIVE, .APPROVED { background: rgba(63,185,80,.2); color: var(--green); }
    .UNVERIFIED, .REVOKED, .REJECTED, .EXPIRED { background: rgba(248,81,73,.2); color: var(--red); }
    .FLAGGED, .PENDING, .ROTATED { background: rgba(210,153,34,.2); color: var(--yellow); }
    pre {
      background: #0d1117; border: 1px solid var(--border); border-radius: 6px;
      padding: 10px; overflow: auto; font-size: 11px; max-height: 240px;
    }
    #toast {
      margin-bottom: 14px; padding: 10px 12px; border-radius: 6px;
      border: 1px solid var(--border); background: #161b22; font-size: 13px;
      display: none;
    }
  </style>
</head>
<body>
  <h1>Dungeon Master <span id="policyBadge" class="badge FLAGGED">Policy v1</span></h1>
  <div class="sub">Rotating capability permissions &amp; verification loop: <b>Propose → Verify → Rotate</b> (Apache 2.0)</div>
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
      <pre id="gateOut">Ready.</pre>
    </div>
  </div>

  <div class="grid" style="margin-top:16px;">
    <div class="card">
      <h2>Tokens</h2>
      <pre id="tokensOut">[]</pre>
    </div>
    <div class="card">
      <h2>Proposals</h2>
      <pre id="proposalsOut">[]</pre>
    </div>
    <div class="card">
      <h2>Artifacts</h2>
      <pre id="artifactsOut">[]</pre>
    </div>
    <div class="card">
      <h2>Audit Log (Hash-Chained JSONL)</h2>
      <pre id="auditOut">[]</pre>
    </div>
  </div>

<script>
async function api(path, body) {
  const opts = body === undefined
    ? { method: 'GET' }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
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
    toast('Simulated external edit! Beholder will invalidate on next check.', false);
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
    """HTTP handler for the local Dungeon Master interactive demo."""

    def __init__(self, dm: DungeonMaster, *args: Any, **kwargs: Any) -> None:
        self.dm = dm
        self.paladin = Paladin(dm)
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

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
        if self.path == "/":
            body = DEMO_HTML.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/api/state":
            state = self.dm.get_state()
            audit = [e.to_dict() for e in self.dm.store.audit.read_all()]
            self._send_json(HTTPStatus.OK, {"state": state, "audit": audit})
            return

        if self.path == "/api/audit-verify":
            ok, msg = self.dm.store.audit.verify_chain()
            self._send_json(HTTPStatus.OK, {"valid": ok, "message": msg})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        try:
            data = self._read_json()
            if self.path == "/api/issue":
                tok = self.dm.issue_token(
                    actor=data["actor"],
                    allowed_paths=data["paths"],
                    allowed_tools=data["tools"],
                    ttl_seconds=int(data.get("ttl", 900)),
                )
                self._send_json(HTTPStatus.OK, tok.to_dict())
                return

            if self.path == "/api/propose":
                prop = self.dm.propose(
                    token_id=data["token_id"],
                    path=data["path"],
                    tool=data["tool"],
                    content=data["content"],
                )
                self._send_json(HTTPStatus.OK, prop.to_dict())
                return

            if self.path == "/api/verify":
                art, next_tok = self.paladin.verify(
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
                art, next_tok = self.paladin.reject(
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
                ok, msg = self.dm.beholder.can_export(data["path"])
                self._send_json(HTTPStatus.OK, {"allowed": ok, "message": msg})
                return

            if self.path == "/api/tamper":
                rel = self.dm.beholder.normalize_path(data["path"])
                target = self.dm.store.root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                existing = target.read_text(encoding="utf-8") if target.exists() else ""
                target.write_text(existing + "\n# unverified edit\n", encoding="utf-8")
                rec = self.dm.beholder.scan_artifact(rel)
                self._send_json(HTTPStatus.OK, rec.to_dict())
                return

            if self.path == "/api/policy-bump":
                ver = self.dm.bump_policy(reason=data.get("reason", "Policy updated"))
                self._send_json(HTTPStatus.OK, {"policy_version": ver})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
        except (CapabilityDeniedError, VerificationError, KeyError, ValueError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})


def serve(root: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    dm = DungeonMaster(root)
    dm.init()
    handler = partial(DemoHandler, dm)
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"Dungeon Master demo running at http://{host}:{port} (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
