import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from invoices.contracts import MAX_ATTACHMENT_BYTES, MAX_BODY_BYTES, InvoiceRequest
from invoices.uploads import MAX_UPLOAD_BYTES

from .test_attachments import _pdf
from .ui_client import post_headers, proxy

type UI = tuple[TestClient, dict[str, str]]
PREVIEW = "/v1/invoices/preview"
ITEM = {"id": "a1", "filename": "Büro.pdf"}
FILE = ("a1", ("Büro.pdf", b"private", "application/pdf"))


@pytest.mark.parametrize(
    "files",
    [
        [FILE],
        [FILE, FILE],
        [("extra", (None, "text"))],
        [("a1", ("Büro.pdf", b"private", "text/plain"))],
        [("a1", ("Büro.pdf", b"", "application/pdf"))],
        [("a1", ("other.pdf", b"private", "application/pdf"))],
        [("missing", FILE[1])],
    ],
)
def test_bad_files(ui: UI, invoice: dict[str, Any], files: list[Any]) -> None:
    client, keys = ui
    body = json.dumps(invoice | {"attachments": [ITEM]})
    response = client.post(
        PREVIEW, data={"invoice": body}, files=files, headers={"X-API-Key": keys["first"]}
    )
    assert response.status_code == 422
    assert "private" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_invalid_transport(ui: UI, invoice: dict[str, Any]) -> None:
    client, keys = ui
    headers = {"X-API-Key": keys["first"]}
    payload = invoice | {"attachments": [ITEM]}
    assert client.post(PREVIEW, json=payload, headers=headers).status_code == 422
    assert client.post(PREVIEW, files=[FILE], headers=headers).status_code == 422
    assert (
        client.post(
            PREVIEW, files={"invoice": (None, json.dumps(invoice))}, headers=headers
        ).status_code
        == 422
    )
    assert (
        client.post(
            PREVIEW, files=[FILE], data={"invoice": json.dumps(invoice)}, headers=headers
        ).status_code
        == 422
    )
    for data in (b"", b"--abc\r\n"):
        response = client.post(
            PREVIEW, content=data, headers={"Content-Type": "multipart/form-data; boundary=abc"}
        )
        assert response.status_code == 422
    bad = [("Content-Type", "multipart/form-data"), ("Content-Type", "application/json")]
    assert client.post(PREVIEW, content=b"{}", headers=bad).status_code == 422
    assert client.post(PREVIEW, content=b"{}", headers=dict(bad[:1])).status_code == 422


def test_bytes_limits(ui: UI) -> None:
    client, _ = ui
    compact_id = "ABCD1234" * 4
    for path, size in [
        (PREVIEW, MAX_UPLOAD_BYTES),
        (f"/v1/drafts/{compact_id}", MAX_UPLOAD_BYTES),
        (f"/ui/c/{compact_id}/drafts/{compact_id}", MAX_UPLOAD_BYTES),
        ("/v1/issuer/logo", MAX_BODY_BYTES),
        (f"/v1/drafts/{compact_id}/delete", MAX_BODY_BYTES),
        (f"/v1/drafts/{compact_id[:-1]}", MAX_BODY_BYTES),
        (f"/ui/c/{compact_id}/issuer", MAX_BODY_BYTES),
    ]:
        response = client.post(
            path, content=b"X" * (size + 1), headers={"Content-Type": "multipart/form-data"}
        )
        assert response.status_code == 413
    for size, data in [(MAX_ATTACHMENT_BYTES + 1, b"{}"), (1, b"x" * (MAX_BODY_BYTES + 1))]:
        response = client.post(
            PREVIEW,
            files={
                "invoice": ("i.json", data, "application/json"),
                "a1": ("a.pdf", b"x" * size, "application/pdf"),
            },
        )
        assert response.status_code == 413


@pytest.mark.parametrize(
    "items",
    [
        [ITEM, ITEM | {"id": "a2", "filename": "BÜRO.PDF"}],
        [ITEM, ITEM | {"filename": "a.pdf"}],
        [ITEM | {"id": "invoice"}],
        [ITEM | {"strip_metadata": True}],
        [ITEM | {"filename": "Büro.webp"}],
        [ITEM | {"filename": "../secret.pdf"}],
        [ITEM | {"id": "x/y"}],
        [ITEM | {"filename": "bad.pdf\r\nname.pdf"}],
        [{"id": str(i), "filename": f"{i}.pdf"} for i in range(6)],
    ],
)
def test_invalid_metadata(invoice: dict[str, Any], items: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError):
        InvoiceRequest.model_validate(invoice | {"attachments": items})


def test_upload_auth_and_order(ui: UI, invoice: dict[str, Any]) -> None:
    client, keys = ui
    one, two = _pdf("blue"), _pdf("red")
    payload = invoice | {
        "attachments": [
            ITEM | {"description": "Büro"},
            {"id": "a2", "filename": "Zug.pdf", "description": "Zugfahrt"},
        ]
    }
    files = {
        "invoice": ("data.json", json.dumps(payload), "application/json"),
        "a2": ("Zug.pdf", two, "application/pdf"),
        "a1": ("Büro.pdf", one, "application/pdf"),
    }
    assert client.post(PREVIEW, files=files).status_code == 401
    assert client.post("/ui/preview", files=files, headers=proxy()).status_code == 403
    response = client.post("/ui/preview", files=files, headers=post_headers(client))
    assert response.status_code == 200
    headers = {
        "X-API-Key": keys["first"],
        "Idempotency-Key": "two",
        "X-Preview-Fingerprint": response.headers["X-Preview-Fingerprint"],
    }
    result = client.post("/v1/invoices", files=files, headers=headers)
    assert result.status_code == 200, result.text
    path = "/ui/invoices/" + result.json()["id"] + "/attachments/"
    assert client.get(path + "a1", headers=proxy("other-123")).status_code == 404
    original = client.get(path + "a1", headers=proxy("viewer-123"))
    assert original.content == one and "B%C3%BCro.pdf" in original.headers["content-disposition"]
    assert client.get(path + "a2", headers=proxy()).content == two
