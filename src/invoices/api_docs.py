"""OpenAPI metadata and optional local documentation viewers."""

import os
import secrets
from enum import Enum
from pathlib import Path
from typing import Any, TypedDict

import fastapi_offline
from fastapi import FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from invoices.contracts import Scope
from invoices.errors import Error
from invoices.uploads import MULTIPART

INTRO = """Deutsche Ausgangsrechnungen als ZUGFeRD-PDF erstellen, prüfen und abrufen.

Jeder Aufruf unter `/v1` benötigt einen `X-API-Key`. Der Schlüssel bestimmt das
Unternehmen und die erlaubten Aktionen. API-Schlüssel nur über eine geschützte
Verbindung übertragen. Die Browseranmeldung ersetzt den Schlüssel nicht.

1. Mit `POST /v1/invoices/preview` einen Entwurf prüfen und `X-Preview-Fingerprint` aufheben.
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
Bis zu fünf Dateien, zusammen 5 MiB und 20 Seiten, sind möglich.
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
    404: "Der Beleg oder die Anlage ist für dieses Unternehmen nicht vorhanden.",
    409: "Auftrag, Freigabe, Version oder Belegstatus stehen im Konflikt mit dem aktuellen Stand.",
    413: "Die Anfrage überschreitet die zulässige Größe.",
    422: "Ungültige Eingabe oder fehlgeschlagene fachliche Prüfung.",
    500: "Das Dokument konnte nicht gerendert werden.",
    503: "Datenbank, Dokumentprüfung, Archiv oder Konfiguration derzeit nicht verfügbar.",
}


class Operation(TypedDict):
    summary: str
    response_description: str
    description: str
    tags: list[str | Enum]
    openapi_extra: dict[str, Any]


def operation(
    scope: Scope,
    group: str,
    summary: str,
    description: str,
    *,
    example: dict[str, Any] | None = None,
    multipart: bool = False,
) -> Operation:
    extra: dict[str, Any] = {"x-required-scope": scope}
    if example is not None:
        content = {"application/json": {"example": example}}
        if multipart:
            content.update(MULTIPART["requestBody"]["content"])
        extra["requestBody"] = {"content": content}
    return Operation(
        summary=summary,
        response_description="Erfolgreich verarbeitet.",
        description=f"Erforderliches Recht: `{scope}`.\n\n{description}",
        tags=[group],
        openapi_extra=extra,
    )


def errors(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {code: {"model": Error, "description": ERRORS[code]} for code in codes}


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
        html = bytes(response.body).decode().replace("<script>", f'<script nonce="{nonce}">')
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
        response.headers.update(headers)
        return response
