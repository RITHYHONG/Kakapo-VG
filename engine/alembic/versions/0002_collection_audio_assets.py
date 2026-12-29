"""Add collection_audio_assets join table and unique audio fingerprint algorithm index.

Revision ID: 0002_collection_audio_assets
Revises: 0001_initial_schema
Create Date: 2026-12-29 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_collection_audio_assets"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "collection_audio_assets",
        sa.Column(
            "collection_id",
            sa.Text(),
            sa.ForeignKey("reference_collections.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "audio_asset_id",
            sa.Text(),
            sa.ForeignKey("audio_assets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("added_at", sa.Text(), nullable=False),
    )
    op.create_index(
        "ix_collection_audio_assets_asset_id",
        "collection_audio_assets",
        ["audio_asset_id"],
    )
    op.create_index(
        "ux_audio_fingerprints_asset_algo",
        "audio_fingerprints",
        ["audio_asset_id", "algorithm"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_audio_fingerprints_asset_algo", table_name="audio_fingerprints")
    op.drop_index("ix_collection_audio_assets_asset_id", table_name="collection_audio_assets")
    op.drop_table("collection_audio_assets")
