from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID, uuid4

from flask import request
from sqlalchemy import text
from sqlalchemy.engine import Connection


@dataclass(frozen=True)
class BusinessEventClaim:
    source_id: UUID | None
    replay: bool
    conflict: bool
    missing_key: bool = False


def claim_business_event(
    connection: Connection,
    *,
    company_id: UUID,
    event_type: str,
    source_type: str,
    payload: dict,
) -> BusinessEventClaim:
    raw_key = request.headers.get("Idempotency-Key", "")
    try:
        key = UUID(raw_key)
    except (ValueError, TypeError, AttributeError):
        return BusinessEventClaim(None, False, False, missing_key=True)
    idempotency_key = f"mobile:{company_id}:{key}"
    source_id = key
    request_payload = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    inserted = connection.execute(
        text("""
            INSERT INTO public.business_event
              (event_id, company_id, event_type, source_type, source_id,
               occurred_at, correlation_id, idempotency_key, payload)
            VALUES (:event_id, :company_id, :event_type, :source_type, :source_id,
                    now(), :correlation_id, :key, CAST(:payload AS JSONB))
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING event_id
        """),
        {
            "event_id": uuid4(),
            "company_id": company_id,
            "event_type": event_type,
            "source_type": source_type,
            "source_id": source_id,
            "correlation_id": uuid4(),
            "key": idempotency_key,
            "payload": request_payload,
        },
    ).scalar_one_or_none()
    if inserted is not None:
        return BusinessEventClaim(source_id, replay=False, conflict=False)
    existing = (
        connection.execute(
            text("""
            SELECT source_id, event_type, source_type, payload
            FROM public.business_event WHERE idempotency_key=:key
        """),
            {"key": idempotency_key},
        )
        .mappings()
        .one_or_none()
    )
    if existing is None:
        return BusinessEventClaim(None, replay=False, conflict=True)
    stored_payload = existing["payload"]
    if isinstance(stored_payload, str):
        stored_payload = json.loads(stored_payload)
    if (
        existing["event_type"] != event_type
        or existing["source_type"] != source_type
        or stored_payload != json.loads(request_payload)
    ):
        return BusinessEventClaim(None, replay=False, conflict=True)
    return BusinessEventClaim(existing["source_id"], replay=True, conflict=False)
