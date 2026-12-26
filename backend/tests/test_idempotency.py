from uuid import UUID

from flask import Flask

from app.security.idempotency import claim_business_event

COMPANY_ID = UUID("7de41900-5a03-49b2-a93d-7d4d8f8e2ee2")


class Result:
    def __init__(self, row=None):
        self.row = row

    def scalar_one_or_none(self):
        return self.row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row


class FakeConnection:
    def __init__(self, inserted=True, existing=None):
        self.inserted = inserted
        self.existing = existing
        self.parameters = None

    def execute(self, statement, parameters):
        self.parameters = parameters
        if "INSERT INTO public.business_event" in str(statement):
            return Result(parameters["event_id"] if self.inserted else None)
        return Result(self.existing)


def test_idempotency_requires_a_valid_uuid_header():
    app = Flask(__name__)
    with app.test_request_context("/", headers={"Idempotency-Key": "bad"}):
        claim = claim_business_event(
            FakeConnection(),
            company_id=COMPANY_ID,
            event_type="ORDER",
            source_type="SALES_ORDER",
            payload={},
        )
    assert claim.missing_key


def test_idempotency_scopes_key_to_company_and_payload():
    key = "943324df-8904-44d1-935d-d160506242b6"
    connection = FakeConnection()
    with Flask(__name__).test_request_context("/", headers={"Idempotency-Key": key}):
        claim = claim_business_event(
            connection,
            company_id=COMPANY_ID,
            event_type="ORDER",
            source_type="SALES_ORDER",
            payload={"quantity": 2},
        )
    assert not claim.replay
    assert connection.parameters["key"] == f"mobile:{COMPANY_ID}:{key}"
    assert claim.source_id == UUID(key)


def test_idempotency_replays_same_payload_and_rejects_changed_payload():
    key = "943324df-8904-44d1-935d-d160506242b6"
    existing = {
        "source_id": UUID(key),
        "event_type": "ORDER",
        "source_type": "SALES_ORDER",
        "payload": {"quantity": 2},
    }
    app = Flask(__name__)
    with app.test_request_context("/", headers={"Idempotency-Key": key}):
        replay = claim_business_event(
            FakeConnection(inserted=False, existing=existing),
            company_id=COMPANY_ID,
            event_type="ORDER",
            source_type="SALES_ORDER",
            payload={"quantity": 2},
        )
        conflict = claim_business_event(
            FakeConnection(inserted=False, existing=existing),
            company_id=COMPANY_ID,
            event_type="ORDER",
            source_type="SALES_ORDER",
            payload={"quantity": 3},
        )
    assert replay.replay
    assert conflict.conflict
