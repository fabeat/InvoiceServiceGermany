from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from invoices import ledger
from invoices.mail_contracts import AttemptView, DeliveryView, SendRequest
from invoices.mail_settings import get_settings, update_settings
from invoices.outbox import queue
from invoices.persistence import Delivery, DeliveryEvent
from invoices.persistence.archiving import lock_issuer

__all__ = ["get_settings", "update_settings", "enqueue", "deliveries"]


def _view(row: Delivery, events: list[DeliveryEvent]) -> DeliveryView:
    return DeliveryView.model_validate(
        dict(
            id=row.id,
            recipient=row.recipient,
            status=row.status,
            attempts=row.attempts,
            error=row.error,
            created_at=row.created_at,
            next_attempt_at=row.available_at if row.status == "retry" else None,
            history=[AttemptView.model_validate(event, from_attributes=True) for event in events],
        )
    )


def enqueue(
    db: Engine, issuer_id: UUID, invoice_id: UUID, actor: str, key: str, payload: SendRequest
) -> DeliveryView:
    digest = ledger.operation_digest("manual:" + key)
    with Session(db) as session, session.begin():
        lock_issuer(session, issuer_id)
        row = ledger.find(session, issuer_id, invoice_id)
        if row.status != "issued":
            raise ledger.BillingConflict("Invoice is not issued")
        previous = session.scalar(
            select(Delivery).where(
                Delivery.issuer_id == issuer_id, Delivery.operation_key == digest
            )
        )
        if previous is not None:
            if previous.invoice_id != invoice_id or previous.recipient != payload.recipient:
                raise ledger.BillingConflict("Delivery key already used")
        else:
            previous = queue(session, row, payload.recipient, actor, digest)
        return _views(session, [previous])[0]


def _views(session: Session, rows: list[Delivery]) -> list[DeliveryView]:
    histories: dict[UUID, list[DeliveryEvent]] = {row.id: [] for row in rows}
    if histories:
        for event in session.scalars(
            select(DeliveryEvent)
            .where(DeliveryEvent.delivery_id.in_(list(histories)))
            .order_by(DeliveryEvent.id)
        ):
            histories[event.delivery_id].append(event)
    return [_view(row, histories[row.id]) for row in rows]


def deliveries(db: Engine, issuer_id: UUID, invoice_id: UUID) -> list[DeliveryView]:
    with Session(db) as session:
        ledger.find(session, issuer_id, invoice_id)
        rows = session.scalars(
            select(Delivery)
            .join(DeliveryEvent)
            .where(
                Delivery.issuer_id == issuer_id,
                Delivery.invoice_id == invoice_id,
                DeliveryEvent.status == "queued",
            )
            .order_by(DeliveryEvent.id.desc())
            .limit(50)
        )
        return _views(session, list(rows))
