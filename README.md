# Dungeon Master (`dm`)

**Rotating capability permissions and verification loop for AI agents.**  
Apache 2.0 licensed. Zero runtime dependencies. Works in 5 seconds.

> Agents don't get blanket ownership. They get a scoped, expiring capability token.  
> **Propose → Verify → Rotate.**

## The Mental Model

| Role | What It Does |
| :--- | :--- |
| **Dungeon Master** | Issues short-lived, scoped capability tokens (`allowed_paths`, `allowed_tools`, `ttl`, `policy_version`), revokes on violation, and rotates party permissions. |
| **Rogue** | The agent. Proposes a write/action using an active token. Cannot bypass verification to mark an artifact `VERIFIED`. |
| **Beholder** | Computes SHA-256 hashes, enforces path/tool/expiry scope, auto-invalidates on direct edits, and flags stale artifacts on policy version bumps. |
| **Paladin** | The verifier (human or verifier agent). Reviews the proposal diff and hash; either signs off (and rotates the token) or rejects (revoking and rotating). |

## 5-Second Quickstart

### 1. Interactive Web Demo
```bash
PYTHONPATH=src python3 -m dungeon_master.cli serve
```
Open `http://127.0.0.1:8765` to run the full `Propose → Verify → Rotate` loop in your browser.

### 2. CLI
```bash
# Initialize state in current directory (.dm/)
PYTHONPATH=src python3 -m dungeon_master.cli init

# Issue a 15-minute scoped token to a Rogue agent
PYTHONPATH=src python3 -m dungeon_master.cli issue \
  --actor rogue-1 \
  --paths docs/memo.md \
  --tools write_file \
  --ttl 900

# Rogue proposes a change
PYTHONPATH=src python3 -m dungeon_master.cli propose \
  --token <TOKEN_ID> \
  --path docs/memo.md \
  --tool write_file \
  --content "Updated memo text"

# Paladin verifies and signs off (rotates token automatically)
PYTHONPATH=src python3 -m dungeon_master.cli verify \
  --proposal <PROPOSAL_ID> \
  --verifier paladin-alice \
  --next-actor rogue-2

# Check export/handoff gate (blocks if UNVERIFIED or FLAGGED)
PYTHONPATH=src python3 -m dungeon_master.cli check --path docs/memo.md

# Verify append-only audit log integrity
PYTHONPATH=src python3 -m dungeon_master.cli audit-verify
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).
