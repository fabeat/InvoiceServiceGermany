"""Transactional invoice numbering, scoped to an issuer and calendar year."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from invoices.persistence.billing import Counter


def _format_number(year: int, value: int) -> str:
    return f"RE-{year}-{value:06d}"


def candidate_number(session: Session, issuer_id: UUID, year: int) -> str:
    """Read the next number without reserving it or flushing pending changes."""
    with session.no_autoflush:
        value = session.scalar(
            select(Counter.value).where(Counter.issuer_id == issuer_id, Counter.year == year)
        )
    return _format_number(year, (value or 0) + 1)


def claim_number(session: Session, issuer_id: UUID, year: int, number: str) -> bool:
    """Claim a candidate after the caller has locked the issuer in this transaction.

    A stale candidate leaves the database unchanged. Successful claims are flushed
    into the caller's transaction and remain subject to its commit or rollback.
    """
    with session.no_autoflush:
        counter = session.scalar(
            select(Counter)
            .where(Counter.issuer_id == issuer_id, Counter.year == year)
            .execution_options(populate_existing=True)
        )
    next_value = (counter.value if counter else 0) + 1
    if number != _format_number(year, next_value):
        return False
    if counter is None:
        counter = Counter(issuer_id=issuer_id, year=year, value=next_value)
        session.add(counter)
    else:
        counter.value = next_value
    session.flush([counter])
    return True
