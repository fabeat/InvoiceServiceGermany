"""Transactional invoice numbering, scoped to an issuer and calendar year."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from invoices.persistence.billing import Counter


def format_number(prefix: str, year: int, value: int) -> str:
    """Format the number using the issuer's configured prefix."""
    return f"{prefix}-{year:04d}-{value:06d}"


def candidate_number(session: Session, issuer_id: UUID, year: int, prefix: str) -> str:
    """Read the next number without reserving it or flushing pending changes."""
    with session.no_autoflush:
        value = session.scalar(
            select(Counter.value).where(Counter.issuer_id == issuer_id, Counter.year == year)
        )
    return format_number(prefix, year, (value or 0) + 1)


def claim_number(session: Session, issuer_id: UUID, year: int, number: str, prefix: str) -> bool:
    """Claim a candidate after the caller has locked the issuer and verified its prefix.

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
    if number != format_number(prefix, year, next_value):
        return False
    if counter is None:
        counter = Counter(issuer_id=issuer_id, year=year, value=next_value)
        session.add(counter)
    else:
        counter.value = next_value
    session.flush([counter])
    return True
