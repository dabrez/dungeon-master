"""Append-only, hash-chained JSONL audit log."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from .models import AuditEvent

GENESIS_HASH = "0" * 64


def _compute_event_hash(
    seq: int,
    timestamp: float,
    event_type: str,
    actor: str,
    details: dict[str, Any],
    prev_hash: str,
) -> str:
    payload = {
        "seq": seq,
        "timestamp": timestamp,
        "event_type": event_type,
        "actor": actor,
        "details": details,
        "prev_hash": prev_hash,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class AuditLog:
    """Manages an append-only, SHA-256 hash-chained JSONL audit log."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path

    def append(
        self,
        event_type: str,
        actor: str,
        details: dict[str, Any] | None = None,
        timestamp: float | None = None,
    ) -> AuditEvent:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        events = self.read_all()
        seq = len(events) + 1
        prev_hash = events[-1].event_hash if events else GENESIS_HASH
        ts = time.time() if timestamp is None else timestamp
        event_details = details or {}
        event_hash = _compute_event_hash(seq, ts, event_type, actor, event_details, prev_hash)
        event = AuditEvent(
            seq=seq,
            timestamp=ts,
            event_type=event_type,
            actor=actor,
            details=event_details,
            prev_hash=prev_hash,
            event_hash=event_hash,
        )
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event.to_dict(), sort_keys=True) + "\n")
        return event

    def read_all(self) -> list[AuditEvent]:
        if not self.log_path.exists():
            return []
        events: list[AuditEvent] = []
        with self.log_path.open("r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue
                events.append(AuditEvent.from_dict(json.loads(stripped)))
        return events

    def verify_chain(self) -> tuple[bool, str]:
        """Verify sequence numbers, prev_hash links, and SHA-256 hashes."""
        events = self.read_all()
        expected_prev = GENESIS_HASH
        for idx, ev in enumerate(events, start=1):
            if ev.seq != idx:
                return False, f"Sequence mismatch at index {idx}: got {ev.seq}"
            if ev.prev_hash != expected_prev:
                return False, f"Broken prev_hash link at seq {ev.seq}"
            recomputed = _compute_event_hash(
                ev.seq,
                ev.timestamp,
                ev.event_type,
                ev.actor,
                ev.details,
                ev.prev_hash,
            )
            if ev.event_hash != recomputed:
                return False, f"Hash mismatch (tampered entry) at seq {ev.seq}"
            expected_prev = ev.event_hash
        return True, f"Verified {len(events)} audit events"
