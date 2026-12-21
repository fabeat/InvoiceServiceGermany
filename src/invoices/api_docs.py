"""OpenAPI metadata and optional local documentation viewers."""

import json
import os
import secrets
from enum import Enum
from pathlib import Path
from typing import Any, TypedDict

import fastapi_offline
from fastapi import FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from invoices.contracts import InvoiceRequest, IssueRequest
from invoices.draft_contracts import DraftInput
from invoices.errors import Error
from invoices.platform_contracts import PlatformScope
from invoices.uploads import multipart_content

INTRO = """Deutsche Ausgangsrechnungen als ZUGFeRD-PDF erstellen, prüfen und abrufen.

Jeder Aufruf unter `/v1` benötigt einen `X-API-Key`. Ein Unternehmensschlüssel gilt für
ein Unternehmen. Plattformschlüssel gelten nur unter `/v1/issuers`. Dort bezeichnet
`{external_id}` ein Unternehmen der eigenen Plattform. Das je Aufruf angegebene
Recht ist zusätzlich erforderlich. API-Schlüssel nur über eine geschützte
Verbindung übertragen. Die Browseranmeldung ersetzt den Schlüssel nicht.

1. Mit `POST /v1/invoices/preview` eine Vorschau ohne Speicherung erzeugen und `X-Preview-Fingerprint` aufheben.
   Nur `?persist=true` legt zusätzlich einen neuen Entwurf mit Anlagen an. Das erfordert `draft:manage`.
   Zum Auflisten `GET /v1/drafts` nutzen.
2. Dieselben Daten an `POST /v1/invoices` senden. Den Fingerabdruck zur Bestätigung
   und einen neuen `Idempotency-Key` für den verbindlichen Auftrag mitsenden.
3. Bei HTTP 202 nach `Retry-After` Sekunden die Adresse aus `Location` abfragen.
   Sobald `status` den Wert `issued` hat, PDF und XML abrufen.

Bei einem Verbindungsabbruch denselben Auftrag mit unveränderten Daten, Dateien
und Schlüsseln wiederholen. Einen neuen Schlüssel nur für einen neuen Auftrag wählen.
Beträge sind ganze Eurocent, Mengen Dezimalzeichenfolgen mit Punkt. Das
Rechnungsdatum bestimmt der Dienst nach der Zeitzone Europe/Berlin.

JSON ist auf 256 KiB begrenzt. Für Anlagen `multipart/form-data` verwenden.
Das Feld `invoice` enthält den JSON-Auftrag mit `attachments`. Zu jeder Anlagen-ID
gehört ein gleichnamiges Dateifeld mit passendem Dateinamen und Medientyp.
Bis zu fünf Dateien und 20 Seiten sind möglich. Insgesamt gelten standardmäßig 10 MiB vor und nach der Konvertierung. Die Installation kann mit MAX_ATTACHMENT_MIB eine Grenze von 5 bis 20 MiB setzen.
PDF, JPEG, PNG, HEIC und HEIF werden unterstützt. HEIC und HEIF werden zu JPEG.

Fehler liefern `code`, `message`, gegebenenfalls `field` und eine `request_id`
für Rückfragen. Bei HTTP 409 den aktuellen Stand prüfen und bei geänderten
Vorschaudaten erneut eine Vorschau anfordern. Bei HTTP 503 einen vorhandenen
`Retry-After`-Hinweis beachten.

**Achtung:** Interaktive Aufrufe führen echte Aktionen im verbundenen Dienst aus.
Zum Ausprobieren ein separates Testunternehmen verwenden."""

INVOICE_EXAMPLE = {
    "schema_version": "1",
    "external_reference": "projekt-2026-11",
    "customer": {
        "name": "Musterfirma GmbH",
        "street": "Beispielweg 5",
        "postal_code": "10115",
        "city": "Berlin",
        "country": "DE",
        "capacity": "business",
    },
    "currency": "EUR",
    "service_period": {"start": "2026-11-01", "end": "2026-11-30"},
    "lines": [
        {
            "description": "Softwareentwicklung",
            "details": "Konzeption und Umsetzung",
            "quantity": "2.5",
            "unit": "HUR",
            "unit_net_cents": 10000,
            "tax_category": "standard",
        }
    ],
}

ERRORS = {
    401: "Der API-Schlüssel fehlt oder ist ungültig.",
    403: "Dem Schlüssel fehlt eine erforderliche Berechtigung.",
    404: "Unternehmen, Beleg oder Anlage im zugelassenen Bereich nicht gefunden.",
    409: "Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand.",
    413: "Die Anfrage überschreitet die zulässige Größe.",
    422: "Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung.",
    500: "Das Dokument konnte nicht gerendert werden.",
    503: "Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar.",
}

RETRY_HEADER = {
    "description": "Falls angegeben, Wartezeit in Sekunden bis zur Wiederholung oder nächsten Abfrage.",
    "required": False,
    "schema": {"type": "integer", "minimum": 1},
}

MULTIPART_EXAMPLE = INVOICE_EXAMPLE | {
    "attachments": [{"id": "beleg", "filename": "Beleg.png", "description": "Beispielanlage"}]
}


def multipart_description(model: type[InvoiceRequest]) -> str:
    """Provide a local, synthetic attachment and the commands that submit it."""
    data = json.dumps(MULTIPART_EXAMPLE, ensure_ascii=False, indent=2)
    preparation = f"""
### Multipart-Beispiel

Das Textfeld `invoice` enthält JSON nach `{model.__name__}`. Die Anlagen-ID
`beleg` benennt das Dateifeld. Der Dateiname `Beleg.png` und der Medientyp
`image/png` müssen zur Datei passen. Nur mit einem Testzugang ausführen.
`INVOICE_URL` bezeichnet die Adresse des Testdienstes. `AUTH` muss auf eine
geschützte curl-Konfigurationsdatei mit dem Header `X-API-Key` verweisen.
Einen absoluten Pfad verwenden. Die Befehle arbeiten in einem neuen privaten
Testordner.

```sh
umask 077
WORKDIR=$(mktemp -d)
cd "$WORKDIR"
python3 - <<'PY'
import base64
from pathlib import Path

image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgaGgAAAGEAQFWjyAjAAAAAElFTkSuQmCC")
Path("Beleg.png").write_bytes(image)
PY
cat > invoice.json <<'JSON'
{data}
JSON
```

Die Vorschau lässt sich so abrufen.

```sh
: "${{INVOICE_URL:?INVOICE_URL setzen}}" "${{AUTH:?AUTH setzen}}"
curl --fail --config "$AUTH" --dump-header preview.headers --output preview.pdf \\
  -F 'invoice=<invoice.json;type=application/json' \\
  -F 'beleg=@Beleg.png;type=image/png' \\
  "$INVOICE_URL/v1/invoices/preview"
```"""
    if model is IssueRequest:
        preparation += """

Die Vorschau prüfen. Die folgende Ausstellung nur nach ausdrücklicher Freigabe
ausführen. `KEY` muss eine vorab gesicherte neue Idempotenzkennung enthalten.
Bei einer Wiederholung denselben Schlüssel und dieselben Daten verwenden.

```sh
: "${KEY:?KEY setzen}"
FINGERPRINT=$(awk 'tolower($1) == "x-preview-fingerprint:" {gsub(/\\r/, "", $2); print $2}' preview.headers)
test -n "$FINGERPRINT" || exit 1
printf 'Nach Prüfung AUSSTELLEN eingeben: '
read -r CONFIRM
test "$CONFIRM" = "AUSSTELLEN" || exit 1
curl --fail --config "$AUTH" \\
  -H "Idempotency-Key: $KEY" \\
  -H "X-Preview-Fingerprint: $FINGERPRINT" \\
  -F 'invoice=<invoice.json;type=application/json' \\
  -F 'beleg=@Beleg.png;type=image/png' \\
  "$INVOICE_URL/v1/invoices"
```"""
    return preparation


class Operation(TypedDict):
    summary: str
    response_description: str
    description: str
    tags: list[str | Enum]
    openapi_extra: dict[str, Any]


def operation(
    scope: PlatformScope,
    group: str,
    summary: str,
    description: str,
    *,
    example: dict[str, Any] | None = None,
    multipart_model: type[InvoiceRequest] | type[DraftInput] | None = None,
    api_prefix: str = "/v1",
) -> Operation:
    extra: dict[str, Any] = {"x-required-scope": scope}
    if example is not None:
        content = {"application/json": {"example": example}}
        if multipart_model is not None and issubclass(multipart_model, DraftInput):
            draft = example | {"invoice": MULTIPART_EXAMPLE}
            content.update(
                multipart_content(multipart_model, json.dumps(draft, ensure_ascii=False))
            )
            description += (
                "\n\nBei Anlagen enthält das Multipart-Textfeld `invoice` den vollständigen "
                f"JSON-Auftrag nach `{multipart_model.__name__}` einschließlich der Hülle "
                "`invoice`. Zu jeder ID in `invoice.attachments` gehört ein Dateifeld. "
                "Die Antwort enthält die Dateien nach Konvertierung und gewählter "
                "Metadatenentfernung als Base64 in `files`."
            )
        elif multipart_model is not None:
            content.update(
                multipart_content(
                    multipart_model, json.dumps(MULTIPART_EXAMPLE, ensure_ascii=False)
                )
            )
            example_prefix = api_prefix.replace("{external_id}", "firm_123")
            description += "\n" + multipart_description(multipart_model).replace(
                "$INVOICE_URL/v1/", f"$INVOICE_URL{example_prefix}/"
            )
        extra["requestBody"] = {"content": content}
    return Operation(
        summary=summary,
        response_description="Erfolgreich verarbeitet.",
        description=f"Erforderliches Recht: `{scope}`.\n\n{description}",
        tags=[group],
        openapi_extra=extra,
    )


def errors(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {
            "model": Error,
            "description": ERRORS[code],
            **({"headers": {"Retry-After": RETRY_HEADER}} if code == 503 else {}),
        }
        for code in codes
    }


def install_viewers(app: FastAPI) -> None:
    enabled = os.environ.get("API_DOCS_ENABLED", "false").strip().lower()
    if enabled == "false":
        return
    if enabled != "true":
        raise ValueError("API_DOCS_ENABLED must be true or false")

    static = Path(fastapi_offline.__file__).parent / "static"
    app.mount("/docs/assets", StaticFiles(directory=static), name="documentation-assets")
    base = "./docs/assets"
    headers = {
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self' data:; font-src 'self' data:; "
            "worker-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        ),
    }

    @app.get("/docs/locale.js", include_in_schema=False)
    def locale() -> FileResponse:
        return FileResponse(
            Path(__file__).parent / "ui" / "docs-locale.js",
            media_type="text/javascript",
            headers=headers,
        )

    def localized(response: HTMLResponse) -> str:
        script = '<script src="./docs/locale.js" defer></script>'
        return (
            bytes(response.body)
            .decode()
            .replace("<html>", '<html lang="de">')
            .replace("</head>", script + "</head>")
        )

    @app.get("/docs", include_in_schema=False)
    def swagger() -> HTMLResponse:
        response = get_swagger_ui_html(
            openapi_url="./openapi.json",
            title=f"{app.title} · Swagger UI",
            swagger_js_url=f"{base}/swagger-ui-bundle.js",
            swagger_css_url=f"{base}/swagger-ui.css",
            swagger_favicon_url=f"{base}/favicon.png",
            swagger_ui_parameters={
                "validatorUrl": None,
                "persistAuthorization": False,
                "queryConfigEnabled": False,
                "filter": True,
                "displayRequestDuration": True,
            },
        )
        # FastAPI emits one inline initialization script alongside the local bundle.
        nonce = secrets.token_urlsafe(24)
        policy = headers["Content-Security-Policy"].replace(
            "script-src 'self'", f"script-src 'self' 'nonce-{nonce}'"
        )
        html = localized(response).replace("<script>", f'<script nonce="{nonce}">')
        return HTMLResponse(html, headers={**headers, "Content-Security-Policy": policy})

    @app.get("/redoc", include_in_schema=False)
    def reference() -> HTMLResponse:
        response = get_redoc_html(
            openapi_url="./openapi.json",
            title=f"{app.title} · ReDoc",
            redoc_js_url=f"{base}/redoc.standalone.js",
            redoc_favicon_url=f"{base}/favicon.png",
            with_google_fonts=False,
        )
        return HTMLResponse(localized(response), headers=headers)
