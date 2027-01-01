"""Record verified CA approval details into public.accounting_policy_config.

NEVER invents approver name, date, reference number, or approval scope.
Requires all fields explicitly supplied by the operator.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _driver_url(raw: str):
    url = make_url(raw)
    if url.drivername.lower() in {"postgres", "postgresql"}:
        return url.set(drivername="postgresql+psycopg")
    return url


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Record explicit CA approval for company accounting policy"
    )
    p.add_argument("--company-code", required=True, choices=("SOLO", "MEGHAJI"))
    p.add_argument("--approver-name", required=True, help="CA full name (never fabricated)")
    p.add_argument("--approval-ref", required=True, help="Written approval reference / letter ID")
    p.add_argument("--approval-date", required=True, help="ISO date YYYY-MM-DD")
    p.add_argument("--policy-version", default="v1.0")
    p.add_argument("--notes", default="")
    p.add_argument("--approver-user-id", required=True, help="app_user UUID recording approval")
    p.add_argument("--dry-run", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv(BACKEND_ROOT / ".env", override=False)
    args = build_parser().parse_args(argv)
    approved_dt = date.fromisoformat(args.approval_date)

    note_payload = json.dumps(
        {
            "policy_version": args.policy_version,
            "ca_name": args.approver_name.strip(),
            "approval_reference": args.approval_ref.strip(),
            "approval_date": approved_dt.isoformat(),
            "operator_notes": args.notes.strip(),
        }
    )

    if args.dry_run:
        print(
            json.dumps(
                {
                    "ok": True,
                    "dry_run": True,
                    "company_code": args.company_code,
                    "approval_record": json.loads(note_payload),
                },
                indent=2,
            )
        )
        return 0

    raw_url = os.getenv("LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL", "").strip()
    if not raw_url:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "LOOMSTACK_VALIDATION_PROVISION_DATABASE_URL required.",
                }
            )
        )
        return 2

    engine = create_engine(_driver_url(raw_url), pool_pre_ping=True)
    try:
        with engine.begin() as conn:
            company_id = conn.execute(
                text("SELECT company_id FROM public.company WHERE company_code = :cc"),
                {"cc": args.company_code},
            ).scalar_one_or_none()
            if company_id is None:
                raise RuntimeError(f"Company {args.company_code} not found.")
            conn.execute(
                text(
                    """
                    UPDATE public.accounting_policy_config
                    SET approval_status = 'CA_APPROVED',
                        ca_approved = TRUE,
                        ca_approved_by = :uid,
                        ca_approved_at = :dt,
                        notes = :notes,
                        updated_by = :uid,
                        updated_at = now()
                    WHERE company_id = :cid
                    """
                ),
                {
                    "cid": company_id,
                    "uid": args.approver_user_id,
                    "dt": approved_dt.isoformat() + "T00:00:00+00:00",
                    "notes": note_payload,
                },
            )
        print(json.dumps({"ok": True, "company_code": args.company_code, "status": "CA_APPROVED"}))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
