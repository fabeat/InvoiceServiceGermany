"""Generate stable, versioned client contracts without opening a service database."""

import json
from pathlib import Path

from invoices.api import create_app
from invoices.audit_contracts import AuditReport
from invoices.contracts import Cancellation, InvoiceRequest, Issuer, IssueRequest
from invoices.database import engine_for
from invoices.export_contracts import ExportManifest
from tools.api_reference import render_reference


def main() -> None:
    root = Path(__file__).resolve().parents[1] / "schemas"
    root.mkdir(exist_ok=True)
    contracts = {
        "invoice.v1": InvoiceRequest.model_json_schema(),
        "issue.v1": IssueRequest.model_json_schema(),
        "cancellation.v1": Cancellation.model_json_schema(),
        "issuer.v1": Issuer.model_json_schema(),
        "accounting-manifest.v1": ExportManifest.model_json_schema(),
        "archive-audit.v1": AuditReport.model_json_schema(),
        "openapi.v1": create_app(engine_for("sqlite://")).openapi(),
    }
    reference = render_reference(contracts["openapi.v1"])
    (root.parent / "docs" / "api.md").write_text(reference, encoding="utf-8")
    for name, payload in contracts.items():
        (root / f"{name}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
