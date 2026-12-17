"""Use the caller's connection so migration checks always use the selected database."""

from alembic import context

from invoices.database import Base

context.configure(connection=context.config.attributes["connection"], target_metadata=Base.metadata)
with context.begin_transaction():
    context.run_migrations()
