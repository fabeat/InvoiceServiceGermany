"""Machine-readable report for a single issuer's local archive."""

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from invoices.contracts import INVOICE_NUMBER_PATTERN, Record

type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Evidence(Record):
    sha256: Digest
    event_checksum: Digest
    number: str = Field(pattern=re.compile(rf"^{INVOICE_NUMBER_PATTERN}(?![\s\S])"))


class Finding(Record):
    invoice_id: UUID | None
    code: Literal[
        "numbering",
        "pending",
        "invalid_data",
        "invalid_events",
        "database_copy",
        "invalid_original",
        "unexpected_file",
        "changed_evidence",
        "missing_evidence",
    ]


class AuditReport(Record):
    version: Literal[1]
    issuer_id: UUID
    started_at: AwareDatetime
    finished_at: AwareDatetime
    checked: int = Field(ge=0)
    unexpected_files: int = Field(ge=0)
    evidence: dict[UUID, Evidence]
    findings: list[Finding]
