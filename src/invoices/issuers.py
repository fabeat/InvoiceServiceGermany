from typing import Any

from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.contracts import (
    BIC,
    BankName,
    Contact,
    InvoicePrefix,
    Issuer,
    IssuerSnapshot,
    Label,
    NewIssuer,
    Record,
    TaxCategory,
    TaxRate,
    Template,
)
from invoices.errors import Problem
from invoices.persistence import Conflict, get_issuer, update_issuer
from invoices.persistence.issuers import InvoicePrefixLocked, TaxIdentifierRequired, profile_state
from invoices.schema_patterns import label_pattern, trimmed_pattern
from invoices.service import normalize_logo


def _patch_schema(schema: dict[str, Any]) -> None:
    # Keep patch validation at the profile boundary while documenting its constraints.
    profile_schema = Issuer.model_json_schema()
    profile_fields = profile_schema["properties"]
    label = profile_schema["$defs"]["Label"]
    schema["minProperties"] = 1
    for name, field in schema["properties"].items():
        field.pop("default", None)
        branches = field["anyOf"]
        source = profile_fields[name]
        source = source.get("anyOf", [source])[0]
        branches[0].update(
            {
                key: source[key]
                for key in ("pattern", "minLength", "maxLength", "minimum", "maximum")
                if key in source
            }
        )
        if name in {"name", "street", "city"}:
            # The profile's length limit applies after stripping, so it cannot
            # be represented by the raw input's maxLength.
            branches[0].pop("$ref", None)
            branches[0].update(
                type="string", minLength=label["minLength"], pattern=label_pattern(label)
            )
            field["description"] += (
                f" Nach Entfernen von Leerraum an den Rändern sind {label['minLength']} bis "
                f"{label['maxLength']} Zeichen erlaubt."
            )
        elif name in {"postal_code", "tax_number", "vat_id", "iban"}:
            pattern = source["pattern"]
            branches[0]["pattern"] = trimmed_pattern(pattern[1:-1])
        if name not in {
            "contact",
            "tax_number",
            "vat_id",
            "iban",
            "bic",
            "bank_name",
            "default_template",
            "default_tax_rate",
        }:
            field.pop("anyOf")
            field.update(branches[0])


class IssuerPatch(Record):
    model_config = ConfigDict(json_schema_extra=_patch_schema)

    contact: Contact | None = Field(
        default=None, description="Profilkontakt vollständig ersetzen oder mit null entfernen."
    )
    invoice_prefix: InvoicePrefix | None = Field(
        default=None,
        description="Neues Rechnungspräfix vor der ersten Nummernvergabe. Eine spätere Änderung ergibt HTTP 409.",
        examples=["FG-RE"],
    )
    name: Label | None = Field(
        default=None,
        description="Neuer Name oder neue Firma des Ausstellers.",
        examples=["Beispielstudio GmbH"],
    )
    street: Label | None = Field(
        default=None,
        description="Neue Straße und Hausnummer des Ausstellers.",
        examples=["Musterweg 1"],
    )
    postal_code: str | None = Field(
        default=None,
        description="Neue fünfstellige deutsche Postleitzahl des Ausstellers.",
        examples=["20095"],
    )
    city: Label | None = Field(
        default=None, description="Neuer Ort des Ausstellers.", examples=["Hamburg"]
    )
    tax_number: str | None = Field(
        default=None,
        description="Neue Steuernummer im Landesformat oder mit 10 bzw. 13 Ziffern. Ab der ersten Rechnung muss eine der beiden Steuerkennungen erhalten bleiben.",
        examples=["22/123/45678"],
    )
    vat_id: str | None = Field(
        default=None,
        description="Neue deutsche USt-IdNr. oder null zum Entfernen.",
        examples=["DE123456788"],
    )
    tax_category: TaxCategory | None = Field(
        default=None,
        description="Neue steuerliche Einordnung des Ausstellers.",
        examples=["standard"],
    )
    default_tax_rate: TaxRate | None = Field(
        default=None,
        description="Vorgabe für neue Positionen bei Regelbesteuerung. standard, reduced oder fester Prozentsatz als Dezimaltext. null entfernt die Vorgabe.",
        examples=["7.8"],
    )
    payment_terms_days: int | None = Field(
        default=None,
        description="Neues Standardzahlungsziel in Kalendertagen ab Rechnungsdatum.",
        examples=[14],
    )
    iban: str | None = Field(
        default=None,
        description="Neue deutsche IBAN ohne Leerzeichen oder null zum Entfernen. Die Prüfziffer wird geprüft.",
    )
    bic: BIC | None = Field(
        default=None,
        description="BIC zur IBAN mit 8 oder 11 Zeichen. null entfernt die BIC.",
        examples=["TESTDEFFXXX"],
    )
    bank_name: BankName | None = Field(
        default=None,
        description="Bankname zur IBAN im PDF mit 1 bis 160 Zeichen nach Entfernen von Leerraum an den Rändern. null entfernt den Namen.",
        examples=["Beispielbank"],
    )
    default_template: Template | None = Field(
        default=None,
        description="Neue vollständige Gestaltungsvorgabe für Belege. null setzt die Vorgabe auf Klassisch mit Vorlagenfarben zurück.",
    )


class IssuerView(Record):
    founding_mode: bool = Field(
        default=False,
        exclude_if=lambda value: not value,
        description="Bei true fehlen beide Steuerkennungen. Die Ausstellung ist gesperrt.",
        examples=[True],
    )
    version: int = Field(
        description="Aktuelle Profilversion. Für Änderungen als X-Issuer-Version mitsenden.",
        examples=[1],
    )
    profile: Issuer = Field(description="Stammdaten der aktuellen Ausstellerfassung.")
    invoice_prefix_locked: bool = Field(
        description="Sobald eine Nummer vergeben wurde, bleibt das Präfix auch über den Jahreswechsel gesperrt.",
        examples=[False],
    )
    has_logo: bool = Field(
        description="Zeigt an, ob für diese Profilfassung ein geprüfter Logo-Upload vorliegt.",
        examples=[False],
    )


def view(session: Session, snapshot: IssuerSnapshot) -> IssuerView:
    version, locked = profile_state(session, snapshot.issuer_id)
    if version != snapshot.version:
        snapshot = get_issuer(session, snapshot.issuer_id, version)
    return IssuerView(
        founding_mode=snapshot.profile.founding_mode,
        version=snapshot.version,
        profile=snapshot.profile,
        has_logo=snapshot.logo is not None,
        invoice_prefix_locked=locked,
    )


def _save(
    db: Engine, current: IssuerSnapshot, version: int, profile: Issuer, logo: bytes | None
) -> IssuerView:
    if version != current.version:
        raise Conflict()
    try:
        with Session(db) as session, session.begin():
            updated = update_issuer(session, current.issuer_id, version, profile, logo)
            return view(session, updated)
    except TaxIdentifierRequired:
        raise Problem(
            409,
            "tax_identifier_required",
            "Nach der ersten Rechnung muss eine Steuernummer oder USt-IdNr. hinterlegt bleiben. Sie können beide Angaben ändern.",
            "body.tax_number",
        ) from None
    except InvoicePrefixLocked:
        raise Problem(
            409,
            "invoice_prefix_locked",
            "Das Rechnungspräfix kann nach Vergabe der ersten Rechnungsnummer nicht mehr geändert werden.",
            "body.invoice_prefix",
        ) from None


def change_profile(
    db: Engine, current: IssuerSnapshot, version: int, changes: IssuerPatch
) -> IssuerView:
    if not changes.model_fields_set:
        raise Problem(422, "empty_patch", "Bitte geben Sie Änderungen an.")
    values = current.profile.model_dump() | changes.model_dump(exclude_unset=True)
    try:
        changed = (
            "tax_number" in changes.model_fields_set
            and changes.tax_number != current.profile.tax_number
        )
        model = NewIssuer if changed else Issuer
        profile = model.model_validate(values)
    except ValidationError as exc:
        field = exc.errors(include_input=False)[0]["loc"][0]
        if field in {"bic", "bank_name"} and not values.get("iban"):
            raise Problem(
                422,
                "invalid_issuer",
                "Bitte geben Sie eine IBAN an oder entfernen Sie BIC und Bankname.",
                "body.iban",
            ) from None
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
