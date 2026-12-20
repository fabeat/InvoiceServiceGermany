"""Separate service identities from existing company keys."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    op.create_table(
        "platforms",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        mysql_engine="InnoDB",
        mariadb_engine="InnoDB",
    )
    op.create_table(
        "platform_issuers",
        sa.Column("issuer_id", sa.Uuid(), sa.ForeignKey("issuers.id"), primary_key=True),
        sa.Column("platform_id", sa.Uuid(), sa.ForeignKey("platforms.id"), nullable=False),
        sa.Column("external_id", sa.String(64), nullable=False),
        sa.UniqueConstraint("platform_id", "external_id", name="uq_platform_external"),
        mysql_engine="InnoDB",
        mariadb_engine="InnoDB",
    )
    op.create_table(
        "platform_keys",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("platform_id", sa.Uuid(), sa.ForeignKey("platforms.id"), nullable=False),
        sa.Column("scopes", sa.String(192), nullable=False),
        mysql_engine="InnoDB",
        mariadb_engine="InnoDB",
    )
    op.create_index("ix_platform_keys_platform_id", "platform_keys", ["platform_id"])
    op.create_table(
        "platform_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("platform_id", sa.Uuid(), sa.ForeignKey("platforms.id"), nullable=False),
        sa.Column("issuer_id", sa.Uuid(), sa.ForeignKey("issuers.id")),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("operation", sa.String(80), nullable=False),
        sa.Column("key_digest", sa.String(64)),
        sa.Column("created_at", sa.String(40), nullable=False),
        mysql_engine="InnoDB",
        mariadb_engine="InnoDB",
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM platforms")):
        raise RuntimeError("Cannot discard platform access and history")
    op.drop_table("platform_events")
    op.drop_table("platform_keys")
    op.drop_table("platform_issuers")
    op.drop_table("platforms")
