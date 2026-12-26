from uuid import UUID

import pytest

from app.security.authentication import parse_authenticated_user


def test_authenticated_identity_accepts_uuid_and_principal_type():
    identity = parse_authenticated_user(
        "b400a936-9b67-4461-a16a-f60c6384f916",
        principal_type="internal",
    )

    assert identity is not None
    assert identity.user_id == UUID("b400a936-9b67-4461-a16a-f60c6384f916")
    assert identity.principal_type == "internal"


def test_missing_authenticated_identity_is_distinct_from_invalid():
    assert parse_authenticated_user(None, principal_type="customer") is None


@pytest.mark.parametrize("value", ["not-a-uuid", "", 123])
def test_invalid_authenticated_identity_is_rejected(value):
    with pytest.raises(ValueError, match="authenticated identity"):
        parse_authenticated_user(value, principal_type="internal")


@pytest.mark.parametrize("principal_type", ["anonymous", "admin", ""])
def test_unknown_principal_type_is_rejected(principal_type):
    with pytest.raises(ValueError, match="principal type"):
        parse_authenticated_user(
            "b400a936-9b67-4461-a16a-f60c6384f916",
            principal_type=principal_type,
        )
