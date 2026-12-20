"""CLI entrypoint for Dungeon Master (dm)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent365 import Agent365Bridge
from .engine import CapabilityDeniedError, DungeonMaster, Paladin, VerificationError
from .server import serve


def _print_json(obj: object) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dm",
        description="Dungeon Master: Propose -> Verify -> Rotate capability permissions for AI agents.",
    )
    parser.add_argument("--root", default=".", help="Workspace root directory (default: .)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Initialize .dm/ state and audit log")

    p_issue = sub.add_parser("issue", help="Issue a scoped capability token to an agent")
    p_issue.add_argument("--actor", required=True, help="Agent/Rogue identifier")
    p_issue.add_argument("--paths", nargs="+", required=True, help="Allowed relative path patterns")
    p_issue.add_argument("--tools", nargs="+", required=True, help="Allowed tool names")
    p_issue.add_argument("--ttl", type=int, default=900, help="Token TTL in seconds (default: 900)")

    p_propose = sub.add_parser("propose", help="Propose a write using an active capability token")
    p_propose.add_argument("--token", required=True, help="Capability token ID")
    p_propose.add_argument("--path", required=True, help="Target relative file path")
    p_propose.add_argument("--tool", required=True, help="Tool name used")
    group = p_propose.add_mutually_exclusive_group(required=True)
    group.add_argument("--content", help="Inline content string")
    group.add_argument("--file", help="Read proposed content from file")

    p_verify = sub.add_parser("verify", help="Paladin verifies a pending proposal and rotates token")
    p_verify.add_argument("--proposal", required=True, help="Proposal ID")
    p_verify.add_argument("--verifier", required=True, help="Paladin/verifier identifier")
    p_verify.add_argument("--next-actor", help="Optional next actor to rotate capability to")
    p_verify.add_argument("--ttl", type=int, default=900, help="TTL for rotated token")

    p_reject = sub.add_parser("reject", help="Paladin rejects a proposal and revokes token")
    p_reject.add_argument("--proposal", required=True, help="Proposal ID")
    p_reject.add_argument("--verifier", required=True, help="Paladin/verifier identifier")
    p_reject.add_argument("--reason", required=True, help="Rejection reason")
    p_reject.add_argument("--next-actor", help="Optional next actor to rotate capability to")

    p_revoke = sub.add_parser("revoke", help="Manually revoke a capability token")
    p_revoke.add_argument("--token", required=True, help="Token ID")
    p_revoke.add_argument("--reason", required=True, help="Revocation reason")

    p_rotate = sub.add_parser("rotate", help="Rotate an active token to another actor")
    p_rotate.add_argument("--token", required=True, help="Token ID")
    p_rotate.add_argument("--next-actor", required=True, help="Next actor")
    p_rotate.add_argument("--ttl", type=int, default=900, help="TTL in seconds")

    p_bump = sub.add_parser("policy-bump", help="Increment policy version and flag stale artifacts")
    p_bump.add_argument("--reason", default="Policy updated", help="Reason for policy change")

    p_check = sub.add_parser("check", help="Check whether an artifact passes the export/handoff gate")
    p_check.add_argument("--path", required=True, help="Relative path to artifact")

    sub.add_parser("status", help="Show full Dungeon Master state")
    sub.add_parser("audit-verify", help="Verify hash-chain integrity of .dm/audit.jsonl")

    p_serve = sub.add_parser("serve", help="Start the 5-second interactive web demo")
    p_serve.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1, or 0.0.0.0 when PORT is set)")
    p_serve.add_argument("--port", type=int, default=None, help="Bind port (default: $PORT or 8765)")

    p_a365_reg = sub.add_parser("a365-register", help="Register a Microsoft Agent 365 Blueprint")
    p_a365_reg.add_argument("--name", required=True, help="Blueprint display name")
    p_a365_reg.add_argument("--sponsor", required=True, help="Business Sponsor email/ID")
    p_a365_reg.add_argument("--scopes", nargs="+", required=True, help="Allowed Graph/tool scopes")
    p_a365_reg.add_argument("--paths", nargs="+", required=True, help="Allowed relative paths")
    p_a365_reg.add_argument("--tools", nargs="+", required=True, help="Allowed tools")
    p_a365_reg.add_argument("--env", default="Production", help="Environment security attribute")
    p_a365_reg.add_argument("--sensitivity", default="Standard", help="DataSensitivity attribute (Standard/High)")
    p_a365_reg.add_argument("--max-ttl", type=int, default=900, help="Max TTL seconds")

    p_a365_spawn = sub.add_parser("a365-spawn", help="Spawn a scoped token from an Agent 365 Blueprint")
    p_a365_spawn.add_argument("--blueprint", required=True, help="Blueprint ID")
    p_a365_spawn.add_argument("--agent", required=True, help="Agent instance ID")
    p_a365_spawn.add_argument("--scopes", nargs="+", required=True, help="Requested scopes")
    p_a365_spawn.add_argument("--ttl", type=int, default=None, help="Requested TTL seconds")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dm = DungeonMaster(Path(args.root))
    paladin = Paladin(dm)

    try:
        if args.command == "init":
            state = dm.init()
            _print_json({"initialized": True, "policy_version": state["policy_version"]})
            return 0

        if args.command == "issue":
            tok = dm.issue_token(args.actor, args.paths, args.tools, ttl_seconds=args.ttl)
            _print_json(tok.to_dict())
            return 0

        if args.command == "propose":
            content = args.content if args.content is not None else Path(args.file).read_text(encoding="utf-8")
            prop = dm.propose(args.token, args.path, args.tool, content)
            _print_json(prop.to_dict())
            return 0

        if args.command == "verify":
            art, next_tok = paladin.verify(
                args.proposal, args.verifier, next_actor=args.next_actor, ttl_seconds=args.ttl
            )
            _print_json(
                {
                    "artifact": art.to_dict(),
                    "next_token": next_tok.to_dict() if next_tok else None,
                }
            )
            return 0

        if args.command == "reject":
            art, next_tok = paladin.reject(
                args.proposal, args.verifier, args.reason, next_actor=args.next_actor
            )
            _print_json(
                {
                    "artifact": art.to_dict(),
                    "next_token": next_tok.to_dict() if next_tok else None,
                }
            )
            return 0

        if args.command == "revoke":
            tok = dm.revoke_token(args.token, args.reason)
            _print_json(tok.to_dict())
            return 0

        if args.command == "rotate":
            tok = dm.rotate_token(args.token, args.next_actor, ttl_seconds=args.ttl)
            _print_json(tok.to_dict())
            return 0

        if args.command == "policy-bump":
            ver = dm.bump_policy(reason=args.reason)
            _print_json({"policy_version": ver})
            return 0

        if args.command == "check":
            ok, msg = dm.beholder.can_export(args.path)
            _print_json({"allowed": ok, "message": msg})
            return 0 if ok else 2

        if args.command == "status":
            _print_json(dm.get_state())
            return 0

        if args.command == "audit-verify":
            ok, msg = dm.store.audit.verify_chain()
            _print_json({"valid": ok, "message": msg})
            return 0 if ok else 2

        if args.command == "serve":
            serve(Path(args.root), host=args.host, port=args.port)
            return 0

        if args.command == "a365-register":
            bridge = Agent365Bridge(dm)
            bp = bridge.register_blueprint(
                name=args.name,
                sponsor=args.sponsor,
                allowed_scopes=args.scopes,
                allowed_paths=args.paths,
                allowed_tools=args.tools,
                security_attributes={"Environment": args.env, "DataSensitivity": args.sensitivity},
                max_ttl_seconds=args.max_ttl,
            )
            _print_json(bp.to_dict())
            return 0

        if args.command == "a365-spawn":
            bridge = Agent365Bridge(dm)
            tok = bridge.spawn_agent_token(
                blueprint_id=args.blueprint,
                agent_id=args.agent,
                requested_scopes=args.scopes,
                ttl_seconds=args.ttl,
            )
            _print_json(tok.to_dict())
            return 0

    except (CapabilityDeniedError, VerificationError, KeyError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
