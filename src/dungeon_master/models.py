"""Data models for Dungeon Master capability tokens, proposals, artifacts, and audit events."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ArtifactStatus(str, Enum):
    UNVERIFIED = "UNVERIFIED"
    VERIFIED = "VERIFIED"
    FLAGGED = "FLAGGED"


class TokenStatus(str, Enum):
    ACTIVE = "ACTIVE"
    ROTATED = "ROTATED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class ProposalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    REVOKED = "REVOKED"


@dataclass
class CapabilityToken:
    """Scoped, expiring permission token issued to an agent (Rogue)."""

    token_id: str
    actor: str
    allowed_paths: list[str]
    allowed_tools: list[str]
    policy_version: int
    issued_at: float
    expires_at: float
    status: str = TokenStatus.ACTIVE.value
    rotated_from: str | None = None
    revoked_reason: str | None = None
    signature: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CapabilityToken:
        return cls(**data)


@dataclass
class Proposal:
    """A staged write/action proposed by an agent under a capability token."""

    proposal_id: str
    token_id: str
    actor: str
    path: str
    tool: str
    proposed_content: str
    proposed_hash: str
    base_hash: str | None
    policy_version: int
    created_at: float
    status: str = ProposalStatus.PENDING.value
    verifier: str | None = None
    decision_reason: str | None = None
    decided_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Proposal:
        return cls(**data)


@dataclass
class ArtifactRecord:
    """Verification state of a tracked artifact."""

    path: str
    status: str = ArtifactStatus.UNVERIFIED.value
    verified_hash: str | None = None
    current_hash: str | None = None
    verifier: str | None = None
    actor: str | None = None
    policy_version: int = 1
    verified_at: float | None = None
    flag_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArtifactRecord:
        return cls(**data)


@dataclass
class AuditEvent:
    """Tamper-evident append-only audit log entry."""

    seq: int
    timestamp: float
    event_type: str
    actor: str
    details: dict[str, Any] = field(default_factory=dict)
    prev_hash: str = ""
    event_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AuditEvent:
        return cls(**data)
