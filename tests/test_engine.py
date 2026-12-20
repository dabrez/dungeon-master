"""Unit tests for Dungeon Master Propose -> Verify -> Rotate loop."""

from __future__ import annotations

import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from dungeon_master import (
    ArtifactStatus,
    CapabilityDeniedError,
    DungeonMaster,
    Paladin,
    ProposalStatus,
    TokenStatus,
)
from dungeon_master.cli import main as cli_main


class TestDungeonMaster(unittest.TestCase):
    def test_happy_path_propose_verify_rotate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dm = DungeonMaster(tmp_path)
            paladin = Paladin(dm)

            tok1 = dm.issue_token("rogue-1", ["docs/memo.md"], ["write_file"], ttl_seconds=600)
            prop = dm.propose(tok1.token_id, "docs/memo.md", "write_file", "Hello world")

            self.assertEqual(prop.status, ProposalStatus.PENDING.value)
            self.assertFalse((tmp_path / "docs/memo.md").exists())

            allowed, _ = dm.beholder.can_export("docs/memo.md")
            self.assertFalse(allowed)

            art, tok2 = paladin.verify(prop.proposal_id, "paladin-alice", next_actor="rogue-2")
            self.assertEqual(art.status, ArtifactStatus.VERIFIED.value)
            self.assertEqual(art.verifier, "paladin-alice")
            self.assertEqual((tmp_path / "docs/memo.md").read_text(encoding="utf-8"), "Hello world")

            allowed, _ = dm.beholder.can_export("docs/memo.md")
            self.assertTrue(allowed)

            state = dm.get_state()
            self.assertEqual(state["tokens"][tok1.token_id]["status"], TokenStatus.ROTATED.value)
            with self.assertRaises(CapabilityDeniedError):
                dm.propose(tok1.token_id, "docs/memo.md", "write_file", "Reuse attempt")

            self.assertIsNotNone(tok2)
            assert tok2 is not None
            self.assertEqual(tok2.actor, "rogue-2")
            self.assertEqual(tok2.rotated_from, tok1.token_id)

            ok, msg = dm.store.audit.verify_chain()
            self.assertTrue(ok, msg)

    def test_scope_violation_revokes_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm = DungeonMaster(Path(tmp))
            tok = dm.issue_token("rogue-1", ["docs/*.md"], ["write_file"], ttl_seconds=600)

            with self.assertRaises(CapabilityDeniedError):
                dm.propose(tok.token_id, "secrets/keys.txt", "write_file", "steal")

            state = dm.get_state()
            self.assertEqual(state["tokens"][tok.token_id]["status"], TokenStatus.REVOKED.value)

            tok2 = dm.issue_token("rogue-1", ["docs/*.md"], ["write_file"], ttl_seconds=600)
            with self.assertRaises(CapabilityDeniedError):
                dm.propose(tok2.token_id, "docs/ok.md", "shell_exec", "rm -rf /")

            state = dm.get_state()
            self.assertEqual(state["tokens"][tok2.token_id]["status"], TokenStatus.REVOKED.value)

    def test_expired_token_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm = DungeonMaster(Path(tmp))
            now = time.time()
            tok = dm.issue_token("rogue-1", ["docs/a.md"], ["write_file"], ttl_seconds=10, now=now)

            with self.assertRaises(CapabilityDeniedError):
                dm.propose(tok.token_id, "docs/a.md", "write_file", "late", now=now + 20)

            state = dm.get_state()
            self.assertEqual(state["tokens"][tok.token_id]["status"], TokenStatus.EXPIRED.value)

    def test_reject_revokes_and_rotates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dm = DungeonMaster(tmp_path)
            paladin = Paladin(dm)

            tok1 = dm.issue_token("rogue-1", ["docs/memo.md"], ["write_file"])
            prop = dm.propose(tok1.token_id, "docs/memo.md", "write_file", "bad content")
            art, tok2 = paladin.reject(
                prop.proposal_id, "paladin-bob", "hallucinated", next_actor="rogue-2"
            )

            self.assertEqual(art.status, ArtifactStatus.UNVERIFIED.value)
            self.assertFalse((tmp_path / "docs/memo.md").exists())
            state = dm.get_state()
            self.assertEqual(state["tokens"][tok1.token_id]["status"], TokenStatus.REVOKED.value)
            self.assertIsNotNone(tok2)
            assert tok2 is not None
            self.assertEqual(tok2.actor, "rogue-2")

    def test_external_edit_invalidates_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dm = DungeonMaster(tmp_path)
            paladin = Paladin(dm)

            tok = dm.issue_token("rogue-1", ["docs/memo.md"], ["write_file"])
            prop = dm.propose(tok.token_id, "docs/memo.md", "write_file", "clean")
            paladin.verify(prop.proposal_id, "paladin-alice")

            (tmp_path / "docs/memo.md").write_text("tampered", encoding="utf-8")

            allowed, msg = dm.beholder.can_export("docs/memo.md")
            self.assertFalse(allowed)
            self.assertIn("modified after verification", msg.lower())

    def test_policy_bump_flags_stale_artifacts_and_invalidates_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm = DungeonMaster(Path(tmp))
            paladin = Paladin(dm)

            tok1 = dm.issue_token("rogue-1", ["docs/memo.md"], ["write_file"])
            prop = dm.propose(tok1.token_id, "docs/memo.md", "write_file", "v1 doc")
            paladin.verify(prop.proposal_id, "paladin-alice")

            tok_active = dm.issue_token("rogue-2", ["docs/memo.md"], ["write_file"])
            new_ver = dm.bump_policy(reason="Require dual sign-off")
            self.assertEqual(new_ver, 2)

            allowed, msg = dm.beholder.can_export("docs/memo.md")
            self.assertFalse(allowed)
            self.assertIn("Policy bumped", msg)

            with self.assertRaises(CapabilityDeniedError):
                dm.propose(tok_active.token_id, "docs/memo.md", "write_file", "stale token")

    def test_audit_log_detects_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm = DungeonMaster(Path(tmp))
            dm.issue_token("rogue-1", ["docs/a.md"], ["write_file"])

            ok, _ = dm.store.audit.verify_chain()
            self.assertTrue(ok)

            lines = dm.store.audit.log_path.read_text(encoding="utf-8").splitlines()
            tampered = json.loads(lines[-1])
            tampered["actor"] = "evil-actor"
            lines[-1] = json.dumps(tampered)
            dm.store.audit.log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            ok, msg = dm.store.audit.verify_chain()
            self.assertFalse(ok)
            self.assertIn("Hash mismatch", msg)

    def test_cli_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(cli_main(["--root", tmp, "init"]), 0)

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(
                    cli_main(
                        [
                            "--root",
                            tmp,
                            "issue",
                            "--actor",
                            "rogue-1",
                            "--paths",
                            "docs/a.md",
                            "--tools",
                            "write_file",
                        ]
                    ),
                    0,
                )
            tok = json.loads(buf.getvalue())

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(
                    cli_main(
                        [
                            "--root",
                            tmp,
                            "propose",
                            "--token",
                            tok["token_id"],
                            "--path",
                            "docs/a.md",
                            "--tool",
                            "write_file",
                            "--content",
                            "cli test",
                        ]
                    ),
                    0,
                )
            prop = json.loads(buf.getvalue())

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(
                    cli_main(
                        [
                            "--root",
                            tmp,
                            "verify",
                            "--proposal",
                            prop["proposal_id"],
                            "--verifier",
                            "paladin-1",
                        ]
                    ),
                    0,
                )

            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli_main(["--root", tmp, "check", "--path", "docs/a.md"]), 0)
                self.assertEqual(cli_main(["--root", tmp, "audit-verify"]), 0)


    def test_hmac_signing_key_blocks_forged_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm = DungeonMaster(Path(tmp), signing_key="super-secret-railway-key")
            tok = dm.issue_token("rogue-1", ["docs/a.md"], ["write_file"])
            self.assertIsNotNone(tok.signature)

            # Tamper with token signature in state
            state = dm.get_state()
            state["tokens"][tok.token_id]["signature"] = "0" * 64
            dm.store.save(state)

            with self.assertRaises(CapabilityDeniedError):
                dm.propose(tok.token_id, "docs/a.md", "write_file", "forged")


if __name__ == "__main__":
    unittest.main()
