import argparse
import json
import sys
from pathlib import Path
from typing import Never
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from invoices import client, mailing
from invoices.archive import ArchiveError
from invoices.archive_settings import ArchiveChange, get_settings, local_archive, update_settings
from invoices.audit import audit_local
from invoices.audit_contracts import AuditReport
from invoices.contracts import Issuer
from invoices.database import (
    SCOPES,
    ApiKey,
    database_url,
    engine_for,
    issue_key,
    key_digest,
    migrate,
)
from invoices.errors import Problem
from invoices.mail_contracts import SMTPChange
from invoices.persistence import create_issuer, get_issuer


class SafeParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, f"{self.prog}: Ungültige Eingabe. Hilfe mit --help aufrufen.\n")


def main() -> None:
    parser = SafeParser(prog="invoices")
    subs = parser.add_subparsers(dest="action", required=True)
    subs.add_parser("migrate")
    subs.add_parser("check-db")
    audit = subs.add_parser(
        "check-archive", help="Lokales Archiv je Aussteller prüfen", allow_abbrev=False
    )
    audit.add_argument("issuer_id", type=UUID)
    audit.add_argument(
        "--baseline", type=Path, help="Geschützter früherer Prüfbericht desselben Ausstellers"
    )
    subs.add_parser("create-issuer").add_argument("profile", type=Path)
    for action in ("get-archive", "set-archive"):
        command = subs.add_parser(action, allow_abbrev=False)
        command.add_argument("issuer_id", type=UUID)
        if action == "set-archive":
            command.add_argument("mode", choices=("local", "disabled", "s3"))
            command.add_argument("--version", type=int, required=True)
            protection = command.add_mutually_exclusive_group()
            protection.add_argument(
                "--require-encryption",
                dest="s3_encrypted",
                action="store_const",
                const=True,
                help="S3 nur mit clientseitiger Verschlüsselung wählen",
            )
            protection.add_argument(
                "--confirm-unencrypted",
                dest="s3_encrypted",
                action="store_const",
                const=False,
                help="Die Wahl von S3 ohne clientseitige Verschlüsselung ausdrücklich bestätigen",
            )
    for action in ("get-smtp", "set-smtp"):
        subs.add_parser(action).add_argument("issuer_id", type=UUID)
    key = subs.add_parser("create-key")
    key.add_argument("issuer_id", type=UUID)
    key.add_argument("--scope", choices=SCOPES, action="append", required=True)
    subs.add_parser("revoke-key").add_argument("digest")
    for action, description in (
        ("issuer", "Aussteller des API-Schlüssels anzeigen"),
        ("preview", "Vorschau mit Fingerabdruck erstellen"),
        ("issue", "Bestätigte Rechnung ausstellen"),
        ("list-invoices", "Belege auflisten"),
        ("status", "Belegstatus abrufen"),
        ("download", "Original abrufen"),
        ("cancel", "Vollstorno ausstellen"),
        ("send", "Original per E-Mail versenden"),
        ("deliveries", "Versandverlauf abrufen"),
    ):
        command = subs.add_parser(action, help=description, allow_abbrev=False)
        command.set_defaults(workflow=True)
        if action in {"status", "download", "cancel", "send", "deliveries"}:
            command.add_argument("invoice_id", type=UUID)
        if action in {"preview", "issue"}:
            command.add_argument(
                "--attachment",
                action="append",
                default=[],
                metavar="ID=PFAD",
                help="PDF- oder Bildanlage hinzufügen, mehrfach verwendbar",
            )
        if action in {"preview", "issue", "cancel", "send"}:
            command.add_argument("input", help="JSON-Datei oder - für die Standardeingabe")
        if action in {"issue", "cancel", "send"}:
            command.add_argument("--idempotency-key", required=True)
            command.add_argument("--confirm", action="store_true", required=True)
        if action in {"issue", "cancel"}:
            command.add_argument(
                "--confirm-send", action="store_true", help="Versand an email_to bestätigen"
            )
        if action == "issue":
            command.add_argument("--fingerprint", required=True)
        if action in {"preview", "download"}:
            command.add_argument("--output", type=Path, required=True)
        if action == "download":
            command.add_argument("--format", choices=("pdf", "xml"), required=True)
        if action == "list-invoices":
            command.add_argument("--limit", type=int)
            command.add_argument("--cursor", type=int)
    export = subs.add_parser("export", help="Buchhaltungsexport und Verlauf", allow_abbrev=False)
    export.set_defaults(workflow=True)
    formats = export.add_subparsers(dest="export_kind", required=True)
    for kind in ("accounting", "summary", "history"):
        command = formats.add_parser(kind, allow_abbrev=False)
        if kind == "history":
            command.add_argument("--limit", type=int)
            command.add_argument("--cursor", type=int)
        else:
            command.add_argument(
                "--period", required=True, help="JJJJ-MM, JJJJ-Q1 bis JJJJ-Q4 oder JJJJ"
            )
        if kind == "accounting":
            command.add_argument(
                "--include-xml", action="store_true", help="Separate XML-Dateien aufnehmen"
            )
            command.add_argument(
                "--output", type=Path, required=True, help="Neue unverschlüsselte ZIP-Datei"
            )
    args = parser.parse_args()
    if getattr(args, "workflow", False):
        try:
            print(client.execute(args))
        except client.ClientError as error:
            parser.exit(2, f"{error}\n")
        return
    url = database_url()
    if args.action == "check-archive":
        parsed = make_url(url)
        if parsed.get_backend_name() == "sqlite" and not Path(parsed.database or "").is_file():
            parser.exit(2, "Keine lokale Datenbank für die Archivprüfung gefunden.\n")
    engine = engine_for(url)
    try:
        if args.action == "check-archive":
            try:
                baseline = (
                    AuditReport.model_validate_json(args.baseline.read_bytes())
                    if args.baseline
                    else None
                )
                report = audit_local(engine, local_archive(), args.issuer_id, baseline)
            except ValueError, LookupError, OSError, ArchiveError, SQLAlchemyError:
                parser.exit(
                    2,
                    "Lokale Archivprüfung nicht möglich. Konto, Archivpfad und Vergleichsbericht prüfen.\n",
                )
            print(report.model_dump_json())
            if report.findings:
                parser.exit(1)
            return
        if args.action in {"migrate", "check-db"}:
            migrate(engine, check=args.action == "check-db")
            return
        if args.action in {"get-smtp", "set-smtp"}:
            if args.action == "get-smtp":
                mail_settings = mailing.get_settings(engine, args.issuer_id)
            else:
                changes_mail = SMTPChange.model_validate_json(sys.stdin.read())
                mail_settings = mailing.update_settings(engine, args.issuer_id, changes_mail)
            print(mail_settings.model_dump_json())
            return
        if args.action in {"get-archive", "set-archive"}:
            if args.action == "get-archive":
                settings = get_settings(engine, args.issuer_id)
            else:
                changes = ArchiveChange(
                    mode=args.mode, version=args.version, s3_encrypted=args.s3_encrypted
                )
                settings = update_settings(engine, args.issuer_id, changes)
            print(settings.model_dump_json())
            return
        with Session(engine) as session, session.begin():
            if args.action == "create-issuer":
                profile = Issuer.model_validate_json(args.profile.read_bytes())
                issuer = create_issuer(session, profile)
                result = {"issuer_id": str(issuer.issuer_id)}
            elif args.action == "create-key":
                get_issuer(session, args.issuer_id)
                token = issue_key(session, args.issuer_id, tuple(args.scope))

                result = {"key": token, "digest": key_digest(token)}
            else:
                record = session.scalar(select(ApiKey).where(ApiKey.digest == args.digest))
                if record is None:
                    parser.error("Unknown key digest")
                session.delete(record)
                result = {"revoked": record.digest}
        print(json.dumps(result))
    except ArchiveError:
        parser.exit(2, "Die Archivkonfiguration ist ungültig.\n")
    except Problem as exc:
        parser.exit(2, f"{exc.message}\n")
    except OSError, ValidationError, LookupError:
        parser.error("Invalid issuer profile, file or identifier")
    finally:
        engine.dispose()
