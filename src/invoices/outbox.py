from time import time
from uuid import uuid4

from sqlalchemy.orm import Session

from invoices.mail_settings import resolve
from invoices.persistence import Delivery, DeliveryEvent, Invoice


def queue(
    session: Session, row: Invoice, recipient: str, actor: str, operation_key: str
) -> Delivery:
    now = int(time())
    delivery = Delivery(
        id=uuid4(),
        issuer_id=row.issuer_id,
        invoice_id=row.id,
        operation_key=operation_key,
        recipient=recipient,
        actor=actor,
        config_hash=resolve(session, row.issuer_id).fingerprint,
        created_at=now,
        status="queued",
        available_at=now,
    )
    session.add(delivery)
    session.flush([delivery])
    session.add(DeliveryEvent(delivery_id=delivery.id, at=now, status="queued"))
    return delivery
