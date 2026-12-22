"""Tamper-evident commit receipts: each record carries the SHA-256 of its predecessor."""

import hashlib
import hmac
import json
from collections.abc import Iterable

from .model import canonical

SCHEMA = "korson.receipt/1"
GENESIS = "0" * 64


def seal(content: dict, key: bytes | None) -> dict:
    digest = hashlib.sha256(canonical(content)).hexdigest()
    signature = hmac.new(key, digest.encode(), hashlib.sha256).hexdigest() if key else None
    return {**content, "hash": digest, "signature": signature}


def export(rows: Iterable[dict]) -> bytes:
    return b"".join(canonical(row) + b"\n" for row in rows)


def verify_chain(data: bytes | str | Iterable[dict], key: bytes | None = None) -> dict:
    """Verify a complete export starting at sequence 1.

    The chain proves order and integrity of what is present. Detecting a truncated tail needs the
    returned head hash to be compared with a copy kept outside the writer's control.
    """
    if key is not None and len(key) < 32:
        raise ValueError("Receipt key must be at least 32 bytes")
    if isinstance(data, (bytes, str)):
        text = data.decode() if isinstance(data, bytes) else data
        try:
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        except json.JSONDecodeError as error:
            raise ValueError("Receipt export is not JSONL") from error
    else:
        rows = list(data)
    previous = GENESIS
    tenant = None
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or row.get("schema") != SCHEMA:
            raise ValueError(f"Receipt {index} has an unknown schema")
        content = {name: value for name, value in row.items() if name not in {"hash", "signature"}}
        if row.get("sequence") != index or row.get("prev_hash") != previous:
            raise ValueError(f"Receipt {index} breaks the chain order")
        if tenant is not None and row.get("tenant") != tenant:
            raise ValueError(f"Receipt {index} belongs to another chain")
        tenant = row.get("tenant")
        digest = hashlib.sha256(canonical(content)).hexdigest()
        if not hmac.compare_digest(str(row.get("hash")), digest):
            raise ValueError(f"Receipt {index} content does not match its hash")
        if key is not None:
            expected = hmac.new(key, digest.encode(), hashlib.sha256).hexdigest()
            if not isinstance(row.get("signature"), str) or not hmac.compare_digest(row["signature"], expected):
                raise ValueError(f"Receipt {index} signature is invalid")
        previous = digest
    return {"records": len(rows), "head": previous, "tenant": tenant, "signed": key is not None}
