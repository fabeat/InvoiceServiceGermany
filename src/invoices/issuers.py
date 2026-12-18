from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.contracts import Issuer, IssuerSnapshot, Label, Record, TaxCategory, Template
from invoices.errors import Problem
from invoices.persistence import Conflict, update_issuer
from invoices.service import normalize_logo


class IssuerPatch(Record):
    name: Label | None = None
    street: Label | None = None
    postal_code: str | None = None
    city: Label | None = None
    tax_number: str | None = None
    tax_category: TaxCategory | None = None
    payment_terms_days: int | None = None
    iban: str | None = None
    default_template: Template | None = None


class IssuerView(Record):
    version: int
    profile: Issuer
    has_logo: bool


def view(snapshot: IssuerSnapshot) -> IssuerView:
    return IssuerView(
        version=snapshot.version, profile=snapshot.profile, has_logo=snapshot.logo is not None
    )


def _save(
    db: Engine, current: IssuerSnapshot, version: int, profile: Issuer, logo: bytes | None
) -> IssuerView:
    if version != current.version:
        raise Conflict()
    with Session(db) as session, session.begin():
        updated = update_issuer(session, current.issuer_id, version, profile, logo)
    return view(updated)


def change_profile(
    db: Engine, current: IssuerSnapshot, version: int, changes: IssuerPatch
) -> IssuerView:
    if not changes.model_fields_set:
        raise Problem(422, "empty_patch", "Bitte geben Sie Änderungen an.")
    try:
        profile = Issuer.model_validate(
            current.profile.model_dump() | changes.model_dump(exclude_unset=True)
        )
    except ValidationError as exc:
        field = exc.errors(include_input=False)[0]["loc"][0]
        raise Problem(
            422, "invalid_issuer", "Bitte prüfen Sie die Ausstellerdaten.", f"body.{field}"
        ) from None
    return _save(db, current, version, profile, current.logo)


def change_logo(db: Engine, current: IssuerSnapshot, version: int, logo: bytes) -> IssuerView:
    try:
        clean = normalize_logo(logo)
        return _save(db, current, version, current.profile, clean)
    except ValueError:
        raise Problem(
            422,
            "invalid_logo",
            "PNG mit höchstens 1024 × 1024 Pixeln und 60 KiB nach Verarbeitung erforderlich.",
            "body.logo",
        ) from None
