import json
import os
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.archive import ArchiveError, LocalArchive
from invoices.contracts import Record
from invoices.errors import Problem
from invoices.persistence.archiving import (
    ArchiveChanged,
    ArchiveLocked,
    ArchiveSetting,
    change_setting,
    freeze_setting,
    lock_issuer,
    read_setting,
)
from invoices.s3_config import S3Target, s3_target

type ArchiveMode = Literal["local", "disabled", "s3"]


class ArchiveParameters(Record):
    mode: ArchiveMode = Field(
        description="Archivart des Unternehmenskontos. disabled überlässt die Archivierung dem Client, local nutzt lokalen Speicher und s3 den konfigurierten Objektspeicher.",
        examples=["local"],
    )
    version: int = Field(
        description="Zuletzt gelesene Archivversion für die Prüfung auf gleichzeitige Änderungen.",
        examples=[1],
        ge=1,
    )


class ArchiveChange(ArchiveParameters):
    s3_encrypted: bool | None = Field(
        default=None,
        description="Bei S3 optional die erwartete clientseitige Verschlüsselung bestätigen. true verlangt ein verschlüsseltes Ziel. false erlaubt vor der ersten Speicherung die ausdrückliche Neuauswahl eines vom Betreiber auf Klartext umgestellten Ziels. Ohne Angabe gilt die Betreiberkonfiguration. Eine bestehende Schlüsselbindung bleibt geschützt.",
        examples=[True],
    )


class ArchiveView(ArchiveParameters):
    s3_encrypted: bool = Field(
        default=False,
        exclude_if=lambda value: not value,
        description="Bei true verschlüsselt der Dienst die PDF vor dem S3-Upload. Fehlt das Feld, ist keine clientseitige Verschlüsselung ausgewiesen. Bei s3_plaintext_available kann S3 ausdrücklich ohne clientseitige Verschlüsselung neu gewählt werden.",
        examples=[True],
    )
    locked: bool = Field(
        description="Zeigt an, ob Archivart und Ziel nach der ersten verbindlichen Ausstellung festgeschrieben sind.",
        examples=[False],
    )
    s3_available: bool = Field(
        description="Zeigt an, ob ein S3-Ziel konfiguriert ist und zu einem bereits festgeschriebenen Ziel passt.",
        examples=[False],
    )
    s3_plaintext_available: bool = Field(
        default=False,
        exclude_if=lambda value: not value,
        description="Bei true ist ein Wechsel von verschlüsseltem S3 zu S3 ohne clientseitige Verschlüsselung möglich. Der Wechsel erfordert die ausdrückliche Bestätigung mit s3_encrypted: false.",
        examples=[True],
    )


def local_archive(root: Path | None = None) -> LocalArchive:
    return LocalArchive((root or Path(os.environ.get("ARCHIVE_ROOT", "data/archive"))).absolute())


def _key_checks(setting: ArchiveSetting, target: S3Target, *, writing: bool) -> str | None:
    checks = target.cipher.key_checks(setting.issuer_id) if target.cipher else {}
    if setting.s3_key_checks is not None:
        try:
            previous = json.loads(setting.s3_key_checks)
        except ValueError:
            raise ArchiveError("Invalid archive key binding") from None
        if not checks or not isinstance(previous, dict) or not previous:
            raise ArchiveError("Missing archive key binding")
        for label, digest in previous.items():
            if (writing or label in checks) and checks.get(label) != digest:
                raise ArchiveError("Missing or changed archive key")
    return json.dumps(checks, sort_keys=True) if checks else None


def _view(setting: ArchiveSetting) -> ArchiveView:
    try:
        target = s3_target(setting.issuer_id)
    except ArchiveError:
        target = None
    bound = setting.mode == "s3" and setting.target is not None
    configured = target is not None and target.encryption is not None
    plaintext_available = (
        setting.mode == "s3"
        and setting.target is None
        and setting.s3_key_checks is not None
        and target is not None
        and target.encryption is None
    )
    if target:
        try:
            _key_checks(setting, target, writing=True)
        except ArchiveError:
            target = None
    return ArchiveView.model_validate(
        {
            "mode": setting.mode,
            "version": setting.version,
            "locked": setting.target is not None,
            "s3_encrypted": setting.s3_key_checks is not None or (configured and not bound),
            "s3_available": target is not None and (not bound or setting.target == target.identity),
            "s3_plaintext_available": plaintext_available,
        }
    )


def get_settings(db: Engine, issuer_id: UUID) -> ArchiveView:
    with Session(db) as session:
        return _view(read_setting(session, issuer_id))


def _check_s3(issuer_id: UUID, expected: bool | None) -> S3Target:
    try:
        target = s3_target(issuer_id)
        if target is None:
            raise ArchiveError("Missing S3 target")
        encrypted = target.encryption is not None
        if expected is not None and encrypted != expected:
            raise ArchiveChanged
        with target.open() as storage:
            storage.check_bucket()
        return target
    except ArchiveError:
        raise Problem(
            409,
            "archive_unavailable",
            "Das S3-Archiv ist nicht verfügbar oder die Objektsperre fehlt.",
        ) from None


def update_settings(db: Engine, issuer_id: UUID, changes: ArchiveChange) -> ArchiveView:
    try:
        target = None
        if changes.mode == "s3":
            current = get_settings(db, issuer_id)
            if current.locked:
                raise ArchiveLocked
            if current.version != changes.version:
                raise ArchiveChanged
            target = _check_s3(issuer_id, changes.s3_encrypted)
        elif changes.s3_encrypted is not None:
            raise Problem(422, "invalid_archive", "Die Verschlüsselungsangabe gilt nur für S3.")
        with Session(db) as session, session.begin():
            setting = change_setting(session, issuer_id, changes.mode, changes.version)
            if target is None or changes.s3_encrypted is False:
                # The checked plaintext target explicitly releases the key binding.
                setting.s3_key_checks = None
            else:
                try:
                    setting.s3_key_checks = _key_checks(setting, target, writing=True)
                except ArchiveError:
                    raise ArchiveChanged from None
            return _view(setting)
    except ArchiveLocked:
        raise Problem(
            409, "archive_locked", "Die Archivwahl ist bereits festgeschrieben."
        ) from None
    except ArchiveChanged:
        raise Problem(409, "archive_changed", "Die Archivwahl wurde inzwischen geändert.") from None


type Destination = LocalArchive | S3Target | None


def _resolve(archive: LocalArchive, setting: ArchiveSetting) -> tuple[Destination, str]:
    if setting.mode == "disabled":
        return None, "disabled"
    if setting.mode == "local":
        if ".." in archive.root.parts:
            raise ArchiveError("Invalid archive path")
        return archive, str(archive.root.absolute())
    if setting.mode == "s3":
        target = s3_target(setting.issuer_id)
        if target is not None:
            return target, target.identity
    raise ArchiveError("Unknown archive destination")


def freeze_archive(session: Session, issuer_id: UUID, archive: LocalArchive) -> bool:
    setting = read_setting(session, issuer_id)
    destination, target = _resolve(archive, setting)
    if setting.target is not None and setting.target != target:
        raise ArchiveError("Archive destination changed")
    frozen = freeze_setting(session, issuer_id, target)
    if isinstance(destination, S3Target):
        frozen.s3_key_checks = _key_checks(frozen, destination, writing=True)
    return destination is not None


def destination_for(
    session: Session, issuer_id: UUID, archive: LocalArchive, *, writing: bool = False
) -> Destination:
    if writing:
        # A pending upload may be resumed with a newly rotated key.
        lock_issuer(session, issuer_id)
    setting = read_setting(session, issuer_id)
    destination, target = _resolve(archive, setting)
    if setting.target != target:
        raise ArchiveError("Archive destination not bound")
    if isinstance(destination, S3Target):
        checks = _key_checks(setting, destination, writing=writing)
        if writing:
            setting.s3_key_checks = checks
    return destination
