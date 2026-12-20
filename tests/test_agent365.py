"""Tests for Microsoft Agent 365 / Entra Agent ID permission bridge."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from dungeon_master import (
    Agent365Bridge,
    ArtifactStatus,
    CapabilityDeniedError,
    DungeonMaster,
    Paladin,
)


class TestAgent365(unittest.TestCase):
    def test_requires_sponsor_and_blocks_high_privilege_scopes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm = DungeonMaster(Path(tmp))
            bridge = Agent365Bridge(dm)

            with self.assertRaises(CapabilityDeniedError):
                bridge.register_blueprint(
                    name="NoSponsor",
                    sponsor="",
                    allowed_scopes=["Files.ReadWrite.Selected"],
                    allowed_paths=["docs/a.md"],
                    allowed_tools=["write_file"],
                )

            with self.assertRaises(CapabilityDeniedError):
                bridge.register_blueprint(
                    name="OverPrivileged",
                    sponsor="alice@contoso.com",
                    allowed_scopes=["Directory.ReadWrite.All"],
                    allowed_paths=["docs/a.md"],
                    allowed_tools=["write_file"],
                )

    def test_conditional_access_ttl_cap_and_full_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm = DungeonMaster(Path(tmp))
            paladin = Paladin(dm)
            bridge = Agent365Bridge(dm)

            bp = bridge.import_entra_manifest(
                {
                    "displayName": "Legal-Agent-Blueprint",
                    "sponsor": "alice@contoso.com",
                    "scopes": ["Files.ReadWrite.Selected", "Sites.Selected"],
                    "allowedPaths": ["docs/memo.md"],
                    "allowedTools": ["write_file"],
                    "customSecurityAttributes": {
                        "Environment": "Production",
                        "DataSensitivity": "High",
                    },
                    "maxTtlSeconds": 900,
                }
            )

            # High sensitivity caps TTL to 300s even if 900s requested
            tok = bridge.spawn_agent_token(
                bp.blueprint_id,
                "copilot-01",
                ["Files.ReadWrite.Selected"],
                ttl_seconds=900,
            )
            self.assertEqual(tok.actor, "a365:copilot-01")
            self.assertAlmostEqual(tok.expires_at - tok.issued_at, 300.0, delta=1.0)

            # Requesting scope outside blueprint is denied
            with self.assertRaises(CapabilityDeniedError):
                bridge.spawn_agent_token(bp.blueprint_id, "copilot-01", ["Mail.Send"])

            prop = dm.propose(tok.token_id, "docs/memo.md", "write_file", "Entra-governed memo")
            art, _ = paladin.verify(prop.proposal_id, "paladin-alice")
            self.assertEqual(art.status, ArtifactStatus.VERIFIED.value)


if __name__ == "__main__":
    unittest.main()
