import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.persistence import create_issuer

from .ui_client import ORIGIN, PROVIDER, SECRET


@pytest.fixture
def ui(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Andere Kanzlei"}))
        keys = {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
        }
    grants: list[dict[str, Any]] = [
        {
            "provider": PROVIDER,
            "sub": subject,
            "issuer_id": str(issuer_id),
            "role": role,
            **permission,
        }
        for subject, issuer_id, role, permission in (
            ("owner-a", first.issuer_id, "editor", {"manage_issuer": True}),
            ("owner-b", second.issuer_id, "editor", {"manage_issuer": True}),
            ("user-123", first.issuer_id, "editor", {}),
            ("editor-456", first.issuer_id, "editor", {}),
            ("other-123", second.issuer_id, "editor", {}),
            ("disabled-a", first.issuer_id, "editor", {"manage_issuer": False}),
            ("viewer-123", first.issuer_id, "viewer", {}),
        )
    ]
    for name, value in {
        "UI_ENABLED": "true",
        "UI_ORIGIN": ORIGIN,
        "UI_PROXY_SECRET": SECRET,
        "UI_PROVIDER": PROVIDER,
        "UI_ACCESS": json.dumps(grants),
    }.items():
        monkeypatch.setenv(name, value)
    # The acceptance environment may lack veraPDF. The renderer and hybrid validation still run.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    with TestClient(create_app(engine, archive_root=tmp_path), base_url=ORIGIN) as client:
        yield client, keys


@pytest.fixture
def invoice(examples: Path) -> dict[str, Any]:
    return json.loads((examples / "invoice.json").read_text())
