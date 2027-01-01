"""Regression tests for the read-only migration body audit."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_function_bodies import audit_function_bodies  # noqa: E402


def source(body: str) -> str:
    return (
        f"CREATE OR REPLACE FUNCTION public.f(x uuid) RETURNS text AS $\n{body}\n$ LANGUAGE sql"
    )


def live(body: str) -> dict:
    return {"schema": "public", "name": "f", "args": "x uuid", "body": body}


class ManifestFunctionEvidenceTests(unittest.TestCase):
    def test_final_body_match_and_supersession(self):
        report = audit_function_bodies(
            [("old", source("SELECT 'old'")), ("new", source("SELECT 'new'"))],
            [live("\r\nSELECT 'new'\r\n")],
        )
        self.assertEqual(report["old"][0]["evidence"], "superseded-final-body-matches")
        self.assertEqual(report["new"][0]["evidence"], "final-body-matches")

    def test_name_match_does_not_pass_changed_body(self):
        report = audit_function_bodies(
            [("new", source("SELECT 'new'"))], [live("SELECT 'old'")]
        )
        self.assertEqual(report["new"][0]["evidence"], "final-body-mismatch")

    def test_absent_or_ambiguous_signature_fails(self):
        for rows in ([], [live("SELECT 'new'"), live("SELECT 'new'")]):
            report = audit_function_bodies([("new", source("SELECT 'new'"))], rows)
            self.assertEqual(report["new"][0]["evidence"], "missing-or-ambiguous")

    def test_no_function_is_no_evidence(self):
        self.assertEqual(audit_function_bodies([("grant", "GRANT SELECT ON t TO u")], []), {})


if __name__ == "__main__":
    unittest.main()
