"""Presets communautaires : presets, tags, partages, liste commune.

Remplit aussi la liste fixe de tags.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TAGS = [
    ("bass", "Bass"),
    ("lead", "Lead"),
    ("pad", "Pad"),
    ("pluck", "Pluck"),
    ("keys", "Keys"),
    ("arp", "Arp"),
    ("fx", "FX"),
    ("drum", "Drum"),
    ("ambient", "Ambient"),
    ("dark", "Dark"),
    ("bright", "Bright"),
    ("warm", "Warm"),
    ("aggressive", "Aggressive"),
]


def upgrade() -> None:
    op.create_table(
        "presets",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "owner_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("origin", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column(
            "remixed_from_id",
            sa.Integer(),
            sa.ForeignKey("presets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("is_remix", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("saves_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rating_avg", sa.Float(), nullable=True),
        sa.Column("rating_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "origin IN ('ai_raw', 'ai_edited', 'manual')", name="ck_presets_origin"
        ),
        sa.CheckConstraint(
            "status IN ('private', 'shared', 'published')", name="ck_presets_status"
        ),
    )
    op.create_index("idx_presets_owner", "presets", ["owner_id"])
    op.create_index(
        "idx_presets_status_published", "presets", ["status", "published_at"]
    )

    tags = op.create_table(
        "tags",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("slug", sa.String(30), nullable=False, unique=True),
        sa.Column("label", sa.String(50), nullable=False),
    )
    op.bulk_insert(tags, [{"slug": s, "label": label} for s, label in TAGS])

    op.create_table(
        "preset_tags",
        sa.Column(
            "preset_id",
            sa.Integer(),
            sa.ForeignKey("presets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "tag_id",
            sa.Integer(),
            sa.ForeignKey("tags.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )

    op.create_table(
        "preset_shares",
        sa.Column(
            "preset_id",
            sa.Integer(),
            sa.ForeignKey("presets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "library_items",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "preset_id",
            sa.Integer(),
            sa.ForeignKey("presets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("idx_library_user_added", "library_items", ["user_id", "added_at"])


def downgrade() -> None:
    op.drop_table("library_items")
    op.drop_table("preset_shares")
    op.drop_table("preset_tags")
    op.drop_table("tags")
    op.drop_table("presets")
