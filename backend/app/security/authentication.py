from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class AuthenticatedIdentity:
    user_id: UUID
    principal_type: str


class RequestAuthenticator(Protocol):
    def __call__(self) -> object | None: ...


InternalRequestAuthenticator = Callable[[], object | None]
CustomerRequestAuthenticator = Callable[[], object | None]


def parse_authenticated_user(
    value: object | None,
    *,
    principal_type: str,
) -> AuthenticatedIdentity | None:
    if value is None:
        return None
    try:
        user_id = value if isinstance(value, UUID) else UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("The authenticated identity is invalid.") from None
    if principal_type not in {"internal", "customer"}:
        raise ValueError("The authentication principal type is invalid.")
    return AuthenticatedIdentity(user_id=user_id, principal_type=principal_type)
