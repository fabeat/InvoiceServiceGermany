from datetime import date
from pathlib import Path
from subprocess import TimeoutExpired
from unittest.mock import Mock, call
from uuid import UUID

import pytest

from invoices.contracts import InvoiceRequest, IssuanceSnapshot, Issuer, IssuerSnapshot
from invoices.documents import DocumentRenderError, UnsupportedGlyph, finalize
from invoices.service import prepare_preview


@pytest.fixture
def snapshot(examples: Path) -> IssuanceSnapshot:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    request = InvoiceRequest.model_validate_json((examples / "invoice.json").read_bytes())
    issuer = IssuerSnapshot(issuer_id=UUID(int=1), version=1, profile=profile)
    preview = prepare_preview(request, issuer, date(2026, 12, 17))
    return IssuanceSnapshot(**dict(preview), number="RE-2026-000001")


def _pipeline(monkeypatch: pytest.MonkeyPatch) -> Mock:
    pipeline = Mock()
    pipeline.render.return_value = b"source"
    pipeline.xml.return_value = b"xml"
    pipeline.assemble.return_value = b"pdf"
    pipeline.check.return_value = None
    monkeypatch.setattr(finalize, "render_invoice", pipeline.render)
    monkeypatch.setattr(finalize, "build_xml", pipeline.xml)
    monkeypatch.setattr(finalize.validation, "assemble", pipeline.assemble)
    monkeypatch.setattr(finalize.validation, "check_pdfa", pipeline.check)
    return pipeline


def test_endprodukt_wird_einmal_erstellt_und_geprueft(
    monkeypatch: pytest.MonkeyPatch, snapshot: IssuanceSnapshot
) -> None:
    pipeline = _pipeline(monkeypatch)
    assert finalize.validated_pdf(snapshot) == b"pdf"
    assert pipeline.mock_calls == [
        call.render(snapshot),
        call.xml(snapshot),
        call.assemble(b"source", b"xml", bank_name=snapshot.issuer.profile.bank_name),
        call.check(b"pdf"),
    ]


@pytest.mark.parametrize("stage", ["render", "xml", "assemble", "check"])
@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (OSError("private data"), finalize.ValidatorUnavailable),
        (TimeoutExpired("private data", 1), finalize.ValidatorUnavailable),
        (DocumentRenderError("private data"), finalize.ValidationFailed),
        (ValueError("private data"), finalize.ValidationFailed),
        (RuntimeError("private data"), finalize.ValidationFailed),
    ],
)
def test_fehler_werden_ohne_belegdaten_weitergegeben(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: IssuanceSnapshot,
    stage: str,
    failure: Exception,
    expected: type[RuntimeError],
) -> None:
    pipeline = _pipeline(monkeypatch)
    getattr(pipeline, stage).side_effect = failure
    with pytest.raises(expected) as caught:
        finalize.validated_pdf(snapshot)
    assert "private data" not in str(caught.value)
    assert caught.value.__suppress_context__
    stages = ["render", "xml", "assemble", "check"]
    assert [entry[0] for entry in pipeline.mock_calls] == stages[: stages.index(stage) + 1]


@pytest.mark.parametrize("stage", ["render", "xml", "assemble", "check"])
def test_nicht_darstellbare_zeichen_bleiben_erkennbar(
    monkeypatch: pytest.MonkeyPatch, snapshot: IssuanceSnapshot, stage: str
) -> None:
    pipeline = _pipeline(monkeypatch)
    failure = UnsupportedGlyph("The document contains unsupported characters")
    getattr(pipeline, stage).side_effect = failure
    with pytest.raises(UnsupportedGlyph) as caught:
        finalize.validated_pdf(snapshot)
    assert caught.value is failure
