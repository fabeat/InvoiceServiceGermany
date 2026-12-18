import argparse
import json
import sys
from pathlib import Path
from typing import Never
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from invoices import mailing
from invoices.archive import ArchiveError
from invoices.archive_settings import ArchiveChange, get_settings, update_settings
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
    subs.add_parser("create-issuer").add_argument("profile", type=Path)
    for action in ("get-archive", "set-archive"):
        command = subs.add_parser(action)
        command.add_argument("issuer_id", type=UUID)
        if action == "set-archive":
            command.add_argument("mode", choices=("local", "disabled", "s3"))
            command.add_argument("--version", type=int, required=True)
    for action in ("get-smtp", "set-smtp"):
        subs.add_parser(action).add_argument("issuer_id", type=UUID)
    key = subs.add_parser("create-key")
    key.add_argument("issuer_id", type=UUID)
    key.add_argument("--scope", choices=SCOPES, action="append", required=True)
    subs.add_parser("revoke-key").add_argument("digest")
    args = parser.parse_args()
    engine = engine_for(database_url())
    try:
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
                changes = ArchiveChange(mode=args.mode, version=args.version)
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
