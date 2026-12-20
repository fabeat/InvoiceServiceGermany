import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.database import engine_for, issue_key, migrate
from invoices.documents.validation import embedded_xml
from invoices.persistence import create_issuer

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def run(
    directory: Path, small: bool, design: str, *, multipage: bool = False, mixed: bool = False
) -> None:
    engine = engine_for(f"sqlite:///{directory / 'demo.db'}")
    migrate(engine)
    profile = json.loads((EXAMPLES / "issuer.json").read_text())
    source = "invoice-mixed.json" if mixed else "invoice.json"
    payload = json.loads((EXAMPLES / source).read_text())
    if mixed:
        profile["default_tax_rate"] = "7.8"
    payload["template"]["id"] = design
    if small:
        profile["tax_category"] = "small_business"
        payload["lines"][0]["tax_category"] = "small_business"
    if multipage:
        payload["lines"] = [
            payload["lines"][0]
            | {
                "description": f"Arbeitspaket {index:02d}",
                "quantity": "2",
                "details": f"Umsetzung und Test von Modul {index:02d}\nDokumentation der Ergebnisse",
            }
            for index in range(1, 33)
        ]
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, Issuer.model_validate(profile))
        key = issue_key(
            session, issuer.issuer_id, ("invoice:issue", "invoice:cancel", "invoice:read")
        )
    with TestClient(create_app(engine, archive_root=directory / "archive")) as client:
        client.headers.update({"X-API-Key": key})
        path = "/v1/invoices"
        for name in ("rechnung", "storno"):
            result = client.post(path, json=payload, headers={"Idempotency-Key": name})
            result.raise_for_status()
            info = result.json()
            if info["status"] != "issued":
                raise ValueError(f"Unexpected issuance status {info['status']} ({info['error']})")
            detail = result.headers["location"]
            pdf = client.get(detail + "/pdf")
            pdf.raise_for_status()
            xml = client.get(detail + "/xml")
            xml.raise_for_status()
            if (
                sha256(pdf.content).hexdigest() != info["sha256"]
                or embedded_xml(pdf.content) != xml.content
            ):
                raise ValueError("Invalid archive response")
            folder = ROOT / "data/demo" / profile["tax_category"]
            if mixed:
                folder /= "gemischt"
                expected = 182800 if name == "rechnung" else -182800
                if info["gross_cents"] != expected:
                    raise ValueError("Unexpected mixed-rate total")
            if design != "classic":
                folder /= design
            if multipage:
                folder /= "mehrseitig"
            output = folder / (name + ".pdf")
            output.parent.mkdir(exist_ok=True, parents=True)
            output.write_bytes(pdf.content)
            print("PASS", output.relative_to(ROOT), info["gross_cents"], "ct")
            path = detail + "/cancellations"
            payload = json.loads((EXAMPLES / "cancellation.json").read_text())
    engine.dispose()


if __name__ == "__main__":
    for small_business in (False, True):
        for template in ("classic", "modern", "minimal", "plain"):
            with TemporaryDirectory() as work:
                run(Path(work).resolve(), small_business, template)
    for template in ("classic", "modern", "minimal", "plain"):
        with TemporaryDirectory() as work:
            run(Path(work).resolve(), False, template, mixed=True)
    with TemporaryDirectory() as work:
        run(Path(work).resolve(), False, "plain", multipage=True)
