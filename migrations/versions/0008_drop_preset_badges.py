"""Presets : plus de badges (IA générée / affinée / manuel). Un preset est
simplement un preset Harmonia.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

BADGE_COLUMNS = ("badge_ai_generated", "badge_ai_refined", "badge_manual")


def upgrade():
    with op.batch_alter_table("presets") as batch:
        batch.drop_constraint("ck_presets_badges", type_="check")
        for name in BADGE_COLUMNS:
            batch.drop_column(name)

    with op.batch_alter_table("comments") as batch:
        batch.drop_column("proposed_badges")


def downgrade():
    # L'information est perdue : on remet « manual » partout.
    with op.batch_alter_table("comments") as batch:
        batch.add_column(sa.Column("proposed_badges", sa.String(40), nullable=True))
    op.execute(
        "UPDATE comments SET proposed_badges = 'manual' "
        "WHERE proposed_parameters IS NOT NULL"
    )

    with op.batch_alter_table("presets") as batch:
        for name in BADGE_COLUMNS:
            batch.add_column(
                sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false())
            )
    op.execute("UPDATE presets SET badge_manual = true")
    with op.batch_alter_table("presets") as batch:
        batch.create_check_constraint(
            "ck_presets_badges",
            "badge_ai_generated OR badge_ai_refined OR badge_manual",
        )
