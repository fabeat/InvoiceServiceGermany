from pydantic import Field

from invoices.contracts import Record


class Error(Record):
    code: str = Field(
        description="Stabile Kennung für die Fehlerbehandlung.", examples=["invalid_lines"]
    )
    message: str = Field(
        description="Verständliche Fehlerbeschreibung auf Deutsch.",
        examples=["Bitte prüfen Sie Steuerkategorie, Steuersatz und Nettobeträge."],
    )
    field: str | None = Field(
        description="Optionaler Pfad zum betroffenen Eingabefeld. Listenindizes beginnen bei null.",
        examples=["body.lines.1.tax_category"],
    )
    request_id: str = Field(
        description="Vorgangs-ID zur Zuordnung einer Fehleranfrage.",
        examples=["00000000000040008000000000000001"],
    )


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str, field: str | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.field = field
