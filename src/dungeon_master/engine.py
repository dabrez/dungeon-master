"""Core Propose -> Verify -> Rotate engine (DungeonMaster, Beholder, Paladin)."""

from __future__ import annotations

import difflib
import fnmatch
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from .audit import AuditLog
from .models import (
    ArtifactRecord,
    ArtifactStatus,
    CapabilityToken,
    Proposal,
    ProposalStatus,
    TokenStatus,
)


class CapabilityDeniedError(Exception):
    """Raised when an agent lacks a valid, in-scope capability token."""


class VerificationError(Exception):
    """Raised when a proposal cannot be verified or an artifact fails gate checks."""


def sha256_text(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str | None:
    if not path.exists() or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sign_token(token: CapabilityToken, signing_key: str) -> str:
    payload = {
        "token_id": token.token_id,
        "actor": token.actor,
        "allowed_paths": token.allowed_paths,
        "allowed_tools": token.allowed_tools,
        "policy_version": token.policy_version,
        "issued_at": token.issued_at,
        "expires_at": token.expires_at,
        "rotated_from": token.rotated_from,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(signing_key.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


class StateStore:
    """JSON-backed state store in <root>/.dm/state.json."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.dm_dir = self.root / ".dm"
        self.state_path = self.dm_dir / "state.json"
        self.audit = AuditLog(self.dm_dir / "audit.jsonl")

    def ensure_initialized(self) -> None:
        if not self.state_path.exists():
            self.dm_dir.mkdir(parents=True, exist_ok=True)
            self.save(
                {
                    "policy_version": 1,
                    "tokens": {},
                    "proposals": {},
                    "artifacts": {},
                }
            )
            self.audit.append("INIT", "dungeon-master", {"policy_version": 1})

    def load(self) -> dict[str, Any]:
        self.ensure_initialized()
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def save(self, state: dict[str, Any]) -> None:
        self.dm_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


class Beholder:
    """Watches hashes, enforces token scope/expiry, and invalidates tampered or stale artifacts."""

    def __init__(self, store: StateStore) -> None:
        self.store = store

    def normalize_path(self, raw_path: str) -> str:
        candidate = (self.store.root / raw_path).resolve()
        try:
            rel = candidate.relative_to(self.store.root)
        except ValueError as exc:
            raise CapabilityDeniedError(f"Path escapes workspace root: {raw_path}") from exc
        rel_str = rel.as_posix()
        if rel_str == ".dm" or rel_str.startswith(".dm/"):
            raise CapabilityDeniedError("Direct modification of .dm/ state is forbidden")
        return rel_str

    def check_token(
        self,
        token: CapabilityToken,
        rel_path: str,
        tool: str,
        policy_version: int,
        now: float | None = None,
    ) -> tuple[bool, str | None]:
        ts = time.time() if now is None else now
        if token.status != TokenStatus.ACTIVE.value:
            return False, f"Token {token.token_id} is {token.status}"
        if ts > token.expires_at:
            return False, f"Token {token.token_id} expired"
        if token.policy_version != policy_version:
            return (
                False,
                f"Token policy v{token.policy_version} != current policy v{policy_version}",
            )
        if not any(fnmatch.fnmatch(rel_path, pat) for pat in token.allowed_paths):
            return False, f"Path '{rel_path}' outside allowed_paths {token.allowed_paths}"
        if "*" not in token.allowed_tools and tool not in token.allowed_tools:
            return False, f"Tool '{tool}' outside allowed_tools {token.allowed_tools}"
        return True, None

    def scan_artifact(self, rel_path: str) -> ArtifactRecord:
        state = self.store.load()
        norm = self.normalize_path(rel_path)
        current_policy = state["policy_version"]
        disk_hash = sha256_file(self.store.root / norm)

        raw = state["artifacts"].get(norm)
        if raw is None:
            record = ArtifactRecord(
                path=norm,
                status=ArtifactStatus.UNVERIFIED.value,
                current_hash=disk_hash,
                policy_version=current_policy,
            )
            return record

        record = ArtifactRecord.from_dict(raw)
        record.current_hash = disk_hash
        changed = False

        if record.status == ArtifactStatus.VERIFIED.value:
            if disk_hash != record.verified_hash:
                record.status = ArtifactStatus.UNVERIFIED.value
                record.verified_hash = None
                record.verified_at = None
                record.flag_reason = "Artifact modified after verification"
                changed = True
                self.store.audit.append(
                    "EDIT_INVALIDATED",
                    "beholder",
                    {"path": norm, "disk_hash": disk_hash},
                )
            elif record.policy_version < current_policy:
                record.status = ArtifactStatus.FLAGGED.value
                record.flag_reason = (
                    f"Stale policy (verified under v{record.policy_version}, current v{current_policy})"
                )
                changed = True
                self.store.audit.append(
                    "POLICY_FLAGGED",
                    "beholder",
                    {
                        "path": norm,
                        "artifact_policy": record.policy_version,
                        "current_policy": current_policy,
                    },
                )

        if changed:
            state["artifacts"][norm] = record.to_dict()
            self.store.save(state)
        return record

    def can_export(self, rel_path: str) -> tuple[bool, str]:
        state = self.store.load()
        current_policy = state["policy_version"]
        record = self.scan_artifact(rel_path)
        if record.status != ArtifactStatus.VERIFIED.value:
            reason = record.flag_reason or f"status is {record.status}"
            return False, f"Export blocked for '{record.path}': {reason}"
        if record.current_hash is None or record.current_hash != record.verified_hash:
            return False, f"Export blocked for '{record.path}': hash mismatch"
        if record.policy_version != current_policy:
            return False, f"Export blocked for '{record.path}': stale policy version"
        return True, f"Export allowed for '{record.path}' (verified by {record.verifier})"


class DungeonMaster:
    """Issues, revokes, and rotates scoped capability tokens and manages policy versions."""

    def __init__(self, root: Path | str = ".", signing_key: str | None = None) -> None:
        self.store = StateStore(Path(root))
        self.beholder = Beholder(self.store)
        self.signing_key = signing_key if signing_key is not None else os.environ.get("DM_SIGNING_KEY")

    def init(self) -> dict[str, Any]:
        return self.store.load()

    def get_state(self) -> dict[str, Any]:
        return self.store.load()

    def issue_token(
        self,
        actor: str,
        allowed_paths: list[str],
        allowed_tools: list[str],
        ttl_seconds: int = 900,
        rotated_from: str | None = None,
        now: float | None = None,
    ) -> CapabilityToken:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        state = self.store.load()
        ts = time.time() if now is None else now
        norm_paths = [self.beholder.normalize_path(p) if "*" not in p and "?" not in p else p for p in allowed_paths]
        token = CapabilityToken(
            token_id=f"tok_{secrets.token_hex(6)}",
            actor=actor,
            allowed_paths=norm_paths,
            allowed_tools=list(allowed_tools),
            policy_version=state["policy_version"],
            issued_at=ts,
            expires_at=ts + ttl_seconds,
            status=TokenStatus.ACTIVE.value,
            rotated_from=rotated_from,
        )
        if self.signing_key:
            token.signature = sign_token(token, self.signing_key)
        state["tokens"][token.token_id] = token.to_dict()
        self.store.save(state)
        self.store.audit.append(
            "ISSUE_TOKEN",
            "dungeon-master",
            {
                "token_id": token.token_id,
                "actor": actor,
                "allowed_paths": norm_paths,
                "allowed_tools": allowed_tools,
                "policy_version": token.policy_version,
                "expires_at": token.expires_at,
                "rotated_from": rotated_from,
            },
            timestamp=ts,
        )
        return token

    def revoke_token(self, token_id: str, reason: str, actor: str = "dungeon-master") -> CapabilityToken:
        state = self.store.load()
        raw = state["tokens"].get(token_id)
        if raw is None:
            raise KeyError(f"Unknown token: {token_id}")
        token = CapabilityToken.from_dict(raw)
        token.status = TokenStatus.REVOKED.value
        token.revoked_reason = reason
        state["tokens"][token_id] = token.to_dict()
        self.store.save(state)
        self.store.audit.append(
            "TOKEN_REVOKED",
            actor,
            {"token_id": token_id, "target_actor": token.actor, "reason": reason},
        )
        return token

    def rotate_token(
        self,
        token_id: str,
        next_actor: str,
        allowed_paths: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        ttl_seconds: int = 900,
    ) -> CapabilityToken:
        state = self.store.load()
        raw = state["tokens"].get(token_id)
        if raw is None:
            raise KeyError(f"Unknown token: {token_id}")
        old = CapabilityToken.from_dict(raw)
        if old.status == TokenStatus.ACTIVE.value:
            old.status = TokenStatus.ROTATED.value
            state["tokens"][token_id] = old.to_dict()
            self.store.save(state)
        new_token = self.issue_token(
            actor=next_actor,
            allowed_paths=allowed_paths if allowed_paths is not None else old.allowed_paths,
            allowed_tools=allowed_tools if allowed_tools is not None else old.allowed_tools,
            ttl_seconds=ttl_seconds,
            rotated_from=token_id,
        )
        self.store.audit.append(
            "TOKEN_ROTATED",
            "dungeon-master",
            {"from_token": token_id, "to_token": new_token.token_id, "next_actor": next_actor},
        )
        return new_token

    def propose(
        self,
        token_id: str,
        path: str,
        tool: str,
        content: str,
        now: float | None = None,
    ) -> Proposal:
        state = self.store.load()
        raw_tok = state["tokens"].get(token_id)
        if raw_tok is None:
            raise CapabilityDeniedError(f"Unknown token: {token_id}")
        token = CapabilityToken.from_dict(raw_tok)
        if self.signing_key:
            expected = sign_token(token, self.signing_key)
            if not token.signature or not hmac.compare_digest(token.signature, expected):
                token.status = TokenStatus.REVOKED.value
                token.revoked_reason = "Invalid token HMAC signature"
                state["tokens"][token_id] = token.to_dict()
                self.store.save(state)
                raise CapabilityDeniedError("Invalid token HMAC signature")
        norm_path = self.beholder.normalize_path(path)
        ts = time.time() if now is None else now
        ok, reason = self.beholder.check_token(
            token, norm_path, tool, state["policy_version"], now=ts
        )
        if not ok:
            if ts > token.expires_at and token.status == TokenStatus.ACTIVE.value:
                token.status = TokenStatus.EXPIRED.value
            else:
                token.status = TokenStatus.REVOKED.value
            token.revoked_reason = reason
            state["tokens"][token_id] = token.to_dict()
            self.store.save(state)
            self.store.audit.append(
                "SCOPE_VIOLATION",
                token.actor,
                {"token_id": token_id, "path": norm_path, "tool": tool, "reason": reason},
                timestamp=ts,
            )
            raise CapabilityDeniedError(reason or "Capability denied")

        base_hash = sha256_file(self.store.root / norm_path)
        proposal = Proposal(
            proposal_id=f"prop_{secrets.token_hex(6)}",
            token_id=token_id,
            actor=token.actor,
            path=norm_path,
            tool=tool,
            proposed_content=content,
            proposed_hash=sha256_text(content),
            base_hash=base_hash,
            policy_version=state["policy_version"],
            created_at=ts,
        )
        state["proposals"][proposal.proposal_id] = proposal.to_dict()
        self.store.save(state)
        self.store.audit.append(
            "PROPOSE",
            token.actor,
            {
                "proposal_id": proposal.proposal_id,
                "token_id": token_id,
                "path": norm_path,
                "tool": tool,
                "proposed_hash": proposal.proposed_hash,
            },
            timestamp=ts,
        )
        return proposal

    def bump_policy(self, actor: str = "dungeon-master", reason: str = "Policy updated") -> int:
        state = self.store.load()
        new_version = state["policy_version"] + 1
        state["policy_version"] = new_version
        flagged_paths: list[str] = []
        for path, raw_art in state["artifacts"].items():
            art = ArtifactRecord.from_dict(raw_art)
            if art.status == ArtifactStatus.VERIFIED.value and art.policy_version < new_version:
                art.status = ArtifactStatus.FLAGGED.value
                art.flag_reason = f"Policy bumped to v{new_version}: {reason}"
                state["artifacts"][path] = art.to_dict()
                flagged_paths.append(path)
        self.store.save(state)
        self.store.audit.append(
            "POLICY_BUMP",
            actor,
            {"policy_version": new_version, "reason": reason, "flagged_artifacts": flagged_paths},
        )
        return new_version


class Paladin:
    """Verifier role: inspects proposal diffs, records sign-offs, or rejects & revokes."""

    def __init__(self, dm: DungeonMaster) -> None:
        self.dm = dm
        self.store = dm.store
        self.beholder = dm.beholder

    def diff_proposal(self, proposal_id: str) -> str:
        state = self.store.load()
        raw = state["proposals"].get(proposal_id)
        if raw is None:
            raise KeyError(f"Unknown proposal: {proposal_id}")
        proposal = Proposal.from_dict(raw)
        target = self.store.root / proposal.path
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        lines = difflib.unified_diff(
            existing.splitlines(keepends=True),
            proposal.proposed_content.splitlines(keepends=True),
            fromfile=f"a/{proposal.path}",
            tofile=f"b/{proposal.path}",
        )
        return "".join(lines) or "(no diff)"

    def verify(
        self,
        proposal_id: str,
        verifier: str,
        next_actor: str | None = None,
        ttl_seconds: int = 900,
        now: float | None = None,
    ) -> tuple[ArtifactRecord, CapabilityToken | None]:
        state = self.store.load()
        raw_prop = state["proposals"].get(proposal_id)
        if raw_prop is None:
            raise KeyError(f"Unknown proposal: {proposal_id}")
        proposal = Proposal.from_dict(raw_prop)
        if proposal.status != ProposalStatus.PENDING.value:
            raise VerificationError(f"Proposal {proposal_id} is {proposal.status}, not PENDING")

        raw_tok = state["tokens"].get(proposal.token_id)
        if raw_tok is None:
            raise VerificationError(f"Missing token {proposal.token_id}")
        token = CapabilityToken.from_dict(raw_tok)
        ts = time.time() if now is None else now
        ok, reason = self.beholder.check_token(
            token, proposal.path, proposal.tool, state["policy_version"], now=ts
        )
        if not ok:
            raise VerificationError(f"Cannot verify proposal: {reason}")

        target = self.store.root / proposal.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(proposal.proposed_content, encoding="utf-8")
        written_hash = sha256_file(target)
        if written_hash != proposal.proposed_hash:
            raise VerificationError("Written file hash does not match proposed hash")

        proposal.status = ProposalStatus.APPROVED.value
        proposal.verifier = verifier
        proposal.decided_at = ts
        state["proposals"][proposal_id] = proposal.to_dict()

        record = ArtifactRecord(
            path=proposal.path,
            status=ArtifactStatus.VERIFIED.value,
            verified_hash=written_hash,
            current_hash=written_hash,
            verifier=verifier,
            actor=proposal.actor,
            policy_version=state["policy_version"],
            verified_at=ts,
            flag_reason=None,
        )
        state["artifacts"][proposal.path] = record.to_dict()

        token.status = TokenStatus.ROTATED.value
        state["tokens"][token.token_id] = token.to_dict()
        self.store.save(state)

        self.store.audit.append(
            "VERIFY",
            verifier,
            {
                "proposal_id": proposal_id,
                "path": proposal.path,
                "verified_hash": written_hash,
                "policy_version": record.policy_version,
                "rogue": proposal.actor,
            },
            timestamp=ts,
        )

        next_token: CapabilityToken | None = None
        if next_actor:
            next_token = self.dm.issue_token(
                actor=next_actor,
                allowed_paths=token.allowed_paths,
                allowed_tools=token.allowed_tools,
                ttl_seconds=ttl_seconds,
                rotated_from=token.token_id,
                now=ts,
            )
            self.store.audit.append(
                "TOKEN_ROTATED",
                verifier,
                {
                    "from_token": token.token_id,
                    "to_token": next_token.token_id,
                    "next_actor": next_actor,
                },
                timestamp=ts,
            )
        return record, next_token

    def reject(
        self,
        proposal_id: str,
        verifier: str,
        reason: str,
        next_actor: str | None = None,
        ttl_seconds: int = 900,
        now: float | None = None,
    ) -> tuple[ArtifactRecord, CapabilityToken | None]:
        state = self.store.load()
        raw_prop = state["proposals"].get(proposal_id)
        if raw_prop is None:
            raise KeyError(f"Unknown proposal: {proposal_id}")
        proposal = Proposal.from_dict(raw_prop)
        if proposal.status != ProposalStatus.PENDING.value:
            raise VerificationError(f"Proposal {proposal_id} is {proposal.status}, not PENDING")

        ts = time.time() if now is None else now
        proposal.status = ProposalStatus.REJECTED.value
        proposal.verifier = verifier
        proposal.decision_reason = reason
        proposal.decided_at = ts
        state["proposals"][proposal_id] = proposal.to_dict()

        raw_tok = state["tokens"].get(proposal.token_id)
        if raw_tok is not None:
            tok = CapabilityToken.from_dict(raw_tok)
            tok.status = TokenStatus.REVOKED.value
            tok.revoked_reason = f"Proposal {proposal_id} rejected: {reason}"
            state["tokens"][tok.token_id] = tok.to_dict()

        disk_hash = sha256_file(self.store.root / proposal.path)
        record = ArtifactRecord(
            path=proposal.path,
            status=ArtifactStatus.UNVERIFIED.value,
            verified_hash=None,
            current_hash=disk_hash,
            verifier=None,
            actor=proposal.actor,
            policy_version=state["policy_version"],
            verified_at=None,
            flag_reason=f"Rejected by {verifier}: {reason}",
        )
        state["artifacts"][proposal.path] = record.to_dict()
        self.store.save(state)

        self.store.audit.append(
            "REJECT",
            verifier,
            {
                "proposal_id": proposal_id,
                "token_id": proposal.token_id,
                "path": proposal.path,
                "reason": reason,
            },
            timestamp=ts,
        )

        next_token: CapabilityToken | None = None
        if next_actor and raw_tok is not None:
            old_tok = CapabilityToken.from_dict(raw_tok)
            next_token = self.dm.issue_token(
                actor=next_actor,
                allowed_paths=old_tok.allowed_paths,
                allowed_tools=old_tok.allowed_tools,
                ttl_seconds=ttl_seconds,
                rotated_from=old_tok.token_id,
                now=ts,
            )
            self.store.audit.append(
                "TOKEN_ROTATED",
                verifier,
                {
                    "from_token": old_tok.token_id,
                    "to_token": next_token.token_id,
                    "next_actor": next_actor,
                },
                timestamp=ts,
            )
        return record, next_token
