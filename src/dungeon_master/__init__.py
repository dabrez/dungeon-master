"""Dungeon Master: rotating capability permissions and verification for AI agents."""

from .agent365 import BLOCKED_HIGH_PRIVILEGE_SCOPES, Agent365Bridge, AgentBlueprint
from .audit import AuditLog
from .engine import (
    Beholder,
    CapabilityDeniedError,
    DungeonMaster,
    Paladin,
    VerificationError,
)
from .models import (
    ArtifactRecord,
    ArtifactStatus,
    AuditEvent,
    CapabilityToken,
    Proposal,
    ProposalStatus,
    TokenStatus,
)

__all__ = [
    "Agent365Bridge",
    "AgentBlueprint",
    "ArtifactRecord",
    "ArtifactStatus",
    "AuditEvent",
    "AuditLog",
    "BLOCKED_HIGH_PRIVILEGE_SCOPES",
    "Beholder",
    "CapabilityDeniedError",
    "CapabilityToken",
    "DungeonMaster",
    "Paladin",
    "Proposal",
    "ProposalStatus",
    "TokenStatus",
    "VerificationError",
]
