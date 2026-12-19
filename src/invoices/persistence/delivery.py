"""Transactional, issuer-scoped delivery worker operations."""

import re
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import case, insert, select, update
from sqlalchemy.engine import Connection, CursorResult, Engine

from invoices.persistence.billing import Invoice
from invoices.persistence.mail import Delivery, DeliveryEvent

Outcome = Literal["sent", "temporary", "permanent", "unknown"]
_ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,31}")
_LEASE_SECONDS = 300
_RETRY_SECONDS = (60, 300, 1800, 7200)


def _check_outcome(outcome: object) -> None:
    if outcome not in ("sent", "temporary", "permanent", "unknown"):
        raise ValueError("Invalid delivery outcome")


def _issued():
    # Both identifiers are required because invoice IDs are unique only within an issuer.
    return (
        select(Invoice.id)
        .where(
            Invoice.issuer_id == Delivery.issuer_id,
            Invoice.id == Delivery.invoice_id,
            Invoice.status == "issued",
        )
        .exists()
    )


def _changed(connection: Connection, statement: Any) -> bool:
    result = cast(CursorResult[Any], connection.execute(statement))
    return result.rowcount == 1


def _event(
    connection: Connection, delivery_id: UUID, now: int, status: str, error: str | None
) -> None:
    connection.execute(
        insert(DeliveryEvent).values(delivery_id=delivery_id, at=now, status=status, error=error)
    )


def due(db: Engine, now: int) -> list[tuple[UUID, UUID]]:
    """List at most ten due deliveries, including abandoned sending leases."""
    eligible = ((Delivery.status.in_(("queued", "retry"))) & _issued()) | (
        Delivery.status == "sending"
    )
    with db.connect() as connection:
        rows = connection.execute(
            select(Delivery.issuer_id, Delivery.id)
            .where(Delivery.available_at <= now, eligible)
            .order_by(Delivery.available_at, Delivery.id)
            .limit(10)
        )
        return [(issuer_id, delivery_id) for issuer_id, delivery_id in rows]


def claim(db: Engine, issuer_id: UUID, delivery_id: UUID, now: int) -> UUID | None:
    """Claim an issued invoice once, or mark an expired send as uncertain."""
    token = uuid4()
    scope = (Delivery.issuer_id == issuer_id, Delivery.id == delivery_id)
    with db.begin() as connection:
        # A previous sender may have reached SMTP before it lost its lease.
        if _changed(
            connection,
            update(Delivery)
            .where(*scope, Delivery.status == "sending", Delivery.available_at <= now)
            .values(status="unknown", error="acceptance_unclear", lease=None, available_at=0),
        ):
            _event(connection, delivery_id, now, "unknown", "acceptance_unclear")
            return None
        if not _changed(
            connection,
            update(Delivery)
            .where(
                *scope,
                Delivery.status.in_(("queued", "retry")),
                Delivery.available_at <= now,
                _issued(),
            )
            .values(
                status="sending",
                attempts=Delivery.attempts + 1,
                available_at=now + _LEASE_SECONDS,
                lease=token,
                error=None,
            ),
        ):
            return None
        _event(connection, delivery_id, now, "sending", None)
        return token


def renew(db: Engine, issuer_id: UUID, delivery_id: UUID, token: UUID, now: int) -> bool:
    """Extend a live lease only while it still belongs to this sender."""
    with db.begin() as connection:
        # Matched-row counts also cover a renewal within the same second.
        return _changed(
            connection,
            update(Delivery)
            .where(
                Delivery.issuer_id == issuer_id,
                Delivery.id == delivery_id,
                Delivery.status == "sending",
                Delivery.lease == token,
                Delivery.available_at > now,
            )
            .values(available_at=now + _LEASE_SECONDS),
        )


def finish(
    db: Engine,
    issuer_id: UUID,
    delivery_id: UUID,
    token: UUID,
    outcome: Outcome,
    error: str | None,
    now: int,
) -> bool:
    """Finish only the current lease, recording its transition in the same transaction."""
    _check_outcome(outcome)
    if error is not None and _ERROR_CODE.fullmatch(error) is None:
        raise ValueError("Invalid delivery error code")
    if outcome == "temporary":
        status = case((Delivery.attempts < 5, "retry"), else_="failed")
        available_at = case(
            *(
                (Delivery.attempts == attempt, now + delay)
                for attempt, delay in enumerate(_RETRY_SECONDS, start=1)
            ),
            else_=0,
        )
    else:
        status = {"sent": "sent", "permanent": "failed", "unknown": "unknown"}[outcome]
        available_at = 0
    stored_error = None if outcome == "sent" else error
    scope = (Delivery.issuer_id == issuer_id, Delivery.id == delivery_id)
    with db.begin() as connection:
        if not _changed(
            connection,
            update(Delivery)
            .where(*scope, Delivery.status == "sending", Delivery.lease == token)
            .values(status=status, available_at=available_at, error=stored_error, lease=None),
        ):
            return False
        current_status = connection.execute(select(Delivery.status).where(*scope)).scalar_one()
        _event(connection, delivery_id, now, current_status, stored_error)
        return True
