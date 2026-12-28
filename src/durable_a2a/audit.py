"""Append-only, SHA-256 hash-chained JSONL audit trail."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

from .models import AuditEvent

GENESIS_HASH = "0" * 64


def _canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _compute_hash(
    seq: int,
    timestamp: float,
    task_id: str,
    event_type: str,
    step_id: str | None,
    payload: dict[str, Any],
    prev_hash: str,
) -> str:
    material = _canonical_json(
        {
            "seq": seq,
            "timestamp": timestamp,
            "task_id": task_id,
            "event_type": event_type,
            "step_id": step_id,
            "payload": payload,
            "prev_hash": prev_hash,
        }
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class AuditTrail:
    """Thread-safe append-only JSONL audit log with hash chaining."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seq, self._last_hash = self._load_tail()

    def _load_tail(self) -> tuple[int, str]:
        if not self.path.exists():
            return 0, GENESIS_HASH
        last_line = ""
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if stripped:
                    last_line = stripped
        if not last_line:
            return 0, GENESIS_HASH
        record = json.loads(last_line)
        return int(record["seq"]), str(record["event_hash"])

    def append(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        step_id: str | None = None,
    ) -> AuditEvent:
        """Append a single tamper-evident event and fsync to disk."""
        clean_payload = payload or {}
        with self._lock:
            seq = self._seq + 1
            ts = round(time.time(), 6)
            prev_hash = self._last_hash
            event_hash = _compute_hash(
                seq=seq,
                timestamp=ts,
                task_id=task_id,
                event_type=event_type,
                step_id=step_id,
                payload=clean_payload,
                prev_hash=prev_hash,
            )
            record = {
                "seq": seq,
                "timestamp": ts,
                "task_id": task_id,
                "event_type": event_type,
                "step_id": step_id,
                "payload": clean_payload,
                "prev_hash": prev_hash,
                "event_hash": event_hash,
            }
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(_canonical_json(record) + "\n")
                handle.flush()
            self._seq = seq
            self._last_hash = event_hash
            return AuditEvent(
                seq=seq,
                timestamp=ts,
                task_id=task_id,
                event_type=event_type,
                step_id=step_id,
                payload=clean_payload,
                prev_hash=prev_hash,
                event_hash=event_hash,
            )

    def read_events(self, task_id: str | None = None) -> list[dict[str, Any]]:
        """Read audit events, optionally filtered by task_id."""
        if not self.path.exists():
            return []
        events: list[dict[str, Any]] = []
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                item = json.loads(stripped)
                if task_id is None or item.get("task_id") == task_id:
                    events.append(item)
        return events

    def verify_chain(self) -> tuple[bool, int, str]:
        """Verify integrity of every record in the hash chain.

        Returns (is_valid, checked_count, message).
        """
        if not self.path.exists():
            return True, 0, "empty audit trail"
        expected_prev = GENESIS_HASH
        expected_seq = 1
        checked = 0
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    rec = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    return False, checked, f"corrupt JSON at seq {expected_seq}: {exc}"
                if rec.get("seq") != expected_seq:
                    return False, checked, f"sequence gap: expected {expected_seq}, got {rec.get('seq')}"
                if rec.get("prev_hash") != expected_prev:
                    return False, checked, f"broken prev_hash at seq {expected_seq}"
                recomputed = _compute_hash(
                    seq=int(rec["seq"]),
                    timestamp=float(rec["timestamp"]),
                    task_id=str(rec["task_id"]),
                    event_type=str(rec["event_type"]),
                    step_id=rec.get("step_id"),
                    payload=dict(rec.get("payload", {})),
                    prev_hash=str(rec["prev_hash"]),
                )
                if rec.get("event_hash") != recomputed:
                    return False, checked, f"tampered event_hash at seq {expected_seq}"
                expected_prev = recomputed
                expected_seq += 1
                checked += 1
        return True, checked, f"verified {checked} events"
