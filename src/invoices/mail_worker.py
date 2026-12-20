from time import time
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from invoices import ledger, smtp
from invoices.archive import ArchiveError, LocalArchive
from invoices.errors import Problem
from invoices.mail_settings import resolve
from invoices.originals import original_document
from invoices.persistence import Delivery, delivery


def _attempt(
    db: Engine, archive: LocalArchive, issuer_id: UUID, delivery_id: UUID, token: UUID
) -> tuple[delivery.Outcome, str | None]:
    with Session(db) as session:
        job = session.scalars(
            select(Delivery).where(
                Delivery.issuer_id == issuer_id, Delivery.id == delivery_id, Delivery.lease == token
            )
        ).one()
        invoice_id = job.invoice_id
        recipient = job.recipient
        target = job.config_hash
    info = ledger.detail(db, issuer_id, invoice_id)
    if info.status != "issued" or not info.sha256:
        return "permanent", "original_unavailable"
    try:
        pdf = original_document(db, archive, issuer_id, info).pdf
    except ArchiveError:
        return "temporary", "original_unavailable"

    with Session(db) as session:
        try:
            route = resolve(session, issuer_id)
        except Problem as error:
            if error.code == "smtp_disabled":
                return "permanent", "settings_changed"
            return "temporary", "smtp_unavailable"
        if route.fingerprint != target:
            return "permanent", "settings_changed"
        lease_deadline = session.scalar(
            select(Delivery.available_at).where(
                Delivery.id == delivery_id,
                Delivery.issuer_id == issuer_id,
                Delivery.lease == token,
                Delivery.available_at > int(time()),
            )
        )
        if lease_deadline is None:
            return "unknown", "acceptance_unclear"

    settings_changed = False

    def before_body() -> bool:
        nonlocal settings_changed
        try:
            renewed = delivery.renew(db, issuer_id, delivery_id, token, int(time()))
            if not renewed:
                return False
            with Session(db) as session:
                try:
                    current = resolve(session, issuer_id)
                except Problem as error:
                    if error.code != "smtp_disabled":
                        raise smtp.BeforeBodyUnavailable from error
                    changed = True
                else:
                    changed = current.fingerprint != target
        except OperationalError as error:
            if int(time()) >= lease_deadline:
                return False
            raise smtp.BeforeBodyUnavailable from error
        # A slow check must not release a sender whose original lease expired.
        if int(time()) >= lease_deadline:
            return False
        settings_changed = changed
        return not changed

    try:
        outcome = smtp.send(
            route.server,
            route.password,
            recipient,
            info.number,
            info.original_id is not None,
            pdf,
            delivery_id,
            before_body=before_body,
        )
    except Exception:
        # An unexpected transport error may occur after the server accepted the message.
        return "unknown", "acceptance_unclear"
    if settings_changed:
        return "permanent", "settings_changed"
    if outcome == "check_unavailable":
        return "temporary", "delivery_unavailable"
    return outcome, {
        "sent": None,
        "temporary": "smtp_temporary",
        "permanent": "smtp_permanent",
        "unknown": "acceptance_unclear",
    }[outcome]


def recover(db: Engine, archive: LocalArchive) -> None:
    for issuer_id, delivery_id in delivery.due(db, int(time())):
        token = delivery.claim(db, issuer_id, delivery_id, int(time()))
        if token is None:
            continue
        try:
            outcome, error = _attempt(db, archive, issuer_id, delivery_id, token)
        except SQLAlchemyError:
            raise
        except Exception:
            outcome, error = "unknown", "acceptance_unclear"
        delivery.finish(db, issuer_id, delivery_id, token, outcome, error, int(time()))
