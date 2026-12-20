"""Microsoft Agent 365 & Entra Agent ID permission bridge for Dungeon Master."""

from __future__ import annotations

import secrets
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from .engine import CapabilityDeniedError, DungeonMaster
from .models import CapabilityToken

# High-privilege Microsoft Graph / Entra directory roles blocked for autonomous agents
# under Entra Agent ID least-privilege enforcement.
BLOCKED_HIGH_PRIVILEGE_SCOPES: frozenset[str] = frozenset(
    {
        "Directory.ReadWrite.All",
        "RoleManagement.ReadWrite.Directory",
        "Application.ReadWrite.All",
        "AppRoleAssignment.ReadWrite.All",
        "User.ReadWrite.All",
        "Policy.ReadWrite.ConditionalAccess",
        "Group.ReadWrite.All",
        "PrivilegedAccess.ReadWrite.AzureAD",
    }
)


@dataclass
class AgentBlueprint:
    """Mirrors a Microsoft Entra Agent Identity Blueprint with a designated Sponsor."""

    blueprint_id: str
    name: str
    sponsor: str
    allowed_scopes: list[str]
    allowed_paths: list[str]
    allowed_tools: list[str]
    security_attributes: dict[str, str] = field(default_factory=dict)
    max_ttl_seconds: int = 900
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentBlueprint:
        return cls(**data)


class Agent365Bridge:
    """Enforces Entra Agent ID Blueprints, Sponsors, Least Privilege, and Conditional Access."""

    def __init__(self, dm: DungeonMaster) -> None:
        self.dm = dm

    def _validate_scopes(self, scopes: list[str]) -> None:
        if not scopes:
            raise CapabilityDeniedError("At least one Microsoft Graph / tool scope is required")
        blocked = [s for s in scopes if s in BLOCKED_HIGH_PRIVILEGE_SCOPES]
        if blocked:
            raise CapabilityDeniedError(
                f"Blocked by Agent 365 Least Privilege: high-privilege scope(s) {blocked} not permitted for agents"
            )

    def register_blueprint(
        self,
        name: str,
        sponsor: str,
        allowed_scopes: list[str],
        allowed_paths: list[str],
        allowed_tools: list[str],
        security_attributes: dict[str, str] | None = None,
        max_ttl_seconds: int = 900,
    ) -> AgentBlueprint:
        if not sponsor or not sponsor.strip():
            raise CapabilityDeniedError(
                "Agent 365 requires a designated Sponsor for business accountability"
            )
        if max_ttl_seconds <= 0:
            raise ValueError("max_ttl_seconds must be positive")
        self._validate_scopes(allowed_scopes)

        attrs = dict(security_attributes or {})
        state = self.dm.store.load()
        state.setdefault("blueprints", {})

        bp = AgentBlueprint(
            blueprint_id=f"bp_{secrets.token_hex(5)}",
            name=name.strip(),
            sponsor=sponsor.strip(),
            allowed_scopes=list(allowed_scopes),
            allowed_paths=list(allowed_paths),
            allowed_tools=list(allowed_tools),
            security_attributes=attrs,
            max_ttl_seconds=max_ttl_seconds,
        )
        state["blueprints"][bp.blueprint_id] = bp.to_dict()
        self.dm.store.save(state)
        self.dm.store.audit.append(
            "A365_BLUEPRINT_REGISTERED",
            bp.sponsor,
            {
                "blueprint_id": bp.blueprint_id,
                "name": bp.name,
                "sponsor": bp.sponsor,
                "allowed_scopes": bp.allowed_scopes,
                "security_attributes": bp.security_attributes,
            },
        )
        return bp

    def list_blueprints(self) -> dict[str, AgentBlueprint]:
        state = self.dm.store.load()
        raw = state.get("blueprints", {})
        return {k: AgentBlueprint.from_dict(v) for k, v in raw.items()}

    def import_entra_manifest(self, manifest: dict[str, Any]) -> AgentBlueprint:
        """Import a Microsoft Entra Agent Identity Blueprint JSON manifest."""
        return self.register_blueprint(
            name=manifest["displayName"],
            sponsor=manifest["sponsor"],
            allowed_scopes=manifest["scopes"],
            allowed_paths=manifest.get("allowedPaths", ["docs/*"]),
            allowed_tools=manifest.get("allowedTools", ["write_file"]),
            security_attributes=manifest.get("customSecurityAttributes", {}),
            max_ttl_seconds=int(manifest.get("maxTtlSeconds", 900)),
        )

    def spawn_agent_token(
        self,
        blueprint_id: str,
        agent_id: str,
        requested_scopes: list[str],
        ttl_seconds: int | None = None,
    ) -> CapabilityToken:
        state = self.dm.store.load()
        raw_bp = state.get("blueprints", {}).get(blueprint_id)
        if raw_bp is None:
            raise KeyError(f"Unknown Agent 365 blueprint: {blueprint_id}")
        bp = AgentBlueprint.from_dict(raw_bp)

        self._validate_scopes(requested_scopes)
        disallowed = [s for s in requested_scopes if s not in bp.allowed_scopes]
        if disallowed:
            self.dm.store.audit.append(
                "A365_SCOPE_DENIED",
                agent_id,
                {"blueprint_id": blueprint_id, "disallowed_scopes": disallowed},
            )
            raise CapabilityDeniedError(
                f"Requested scope(s) {disallowed} exceed blueprint '{bp.name}' allowed_scopes"
            )

        # Conditional Access for non-human agent identities using custom security attributes
        effective_ttl = bp.max_ttl_seconds if ttl_seconds is None else min(ttl_seconds, bp.max_ttl_seconds)
        if bp.security_attributes.get("DataSensitivity", "").lower() == "high":
            effective_ttl = min(effective_ttl, 300)
        if bp.security_attributes.get("Environment", "").lower() == "blocked":
            raise CapabilityDeniedError("Blocked by Agent 365 Conditional Access: Environment=Blocked")

        token = self.dm.issue_token(
            actor=f"a365:{agent_id}",
            allowed_paths=bp.allowed_paths,
            allowed_tools=bp.allowed_tools,
            ttl_seconds=effective_ttl,
        )
        self.dm.store.audit.append(
            "A365_TOKEN_SPAWNED",
            bp.sponsor,
            {
                "blueprint_id": bp.blueprint_id,
                "agent_id": agent_id,
                "token_id": token.token_id,
                "scopes": requested_scopes,
                "security_attributes": bp.security_attributes,
                "effective_ttl": effective_ttl,
            },
        )
        return token
