"""Versioned issuer data and scoped credentials."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "issuers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.CheckConstraint("current_version >= 1", name="ck_issuers_version"),
        mysql_engine="InnoDB",
        mariadb_engine="InnoDB",
    )
    op.create_table(
        "issuer_versions",
        sa.Column("issuer_id", sa.Uuid(), sa.ForeignKey("issuers.id"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("profile", sa.Text(), nullable=False),
        sa.Column("logo", sa.LargeBinary(61440)),
        sa.CheckConstraint("version >= 1", name="ck_issuer_versions_version"),
        sa.CheckConstraint(
            "logo IS NULL OR length(logo) <= 61440", name="ck_issuer_versions_logo_size"
        ),
        mysql_engine="InnoDB",
        mariadb_engine="InnoDB",
    )
    op.create_table(
        "api_keys",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("issuer_id", sa.Uuid(), sa.ForeignKey("issuers.id"), nullable=False),
        sa.Column("scopes", sa.String(128), nullable=False),
        mysql_engine="InnoDB",
        mariadb_engine="InnoDB",
    )
    op.create_index("ix_api_keys_issuer_id", "api_keys", ["issuer_id"])


def downgrade() -> None:
    op.drop_table("api_keys")
    op.drop_table("issuer_versions")
    op.drop_table("issuers")
