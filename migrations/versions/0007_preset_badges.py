"""Presets : badges cumulables (ai_generated, ai_refined, manual) au lieu
d'une origine unique.

Conversion des données existantes :
- ai_raw    -> ai_generated
- ai_edited -> ai_generated + manual
- manual    -> manual

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

BADGE_COLUMNS = ("badge_ai_generated", "badge_ai_refined", "badge_manual")


def upgrade():
    with op.batch_alter_table("presets") as batch:
        for name in BADGE_COLUMNS:
            batch.add_column(
                sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false())
            )

    op.execute(
        "UPDATE presets SET "
        "badge_ai_generated = (origin IN ('ai_raw', 'ai_edited')), "
        "badge_manual = (origin IN ('ai_edited', 'manual'))"
    )

    with op.batch_alter_table("presets") as batch:
        batch.drop_constraint("ck_presets_origin", type_="check")
        batch.drop_column("origin")
        batch.create_check_constraint(
            "ck_presets_badges",
            "badge_ai_generated OR badge_ai_refined OR badge_manual",
        )

    # Propositions jointes aux commentaires : badges en CSV
    with op.batch_alter_table("comments") as batch:
        batch.add_column(sa.Column("proposed_badges", sa.String(40), nullable=True))

    op.execute(
        "UPDATE comments SET proposed_badges = CASE proposed_origin "
        "WHEN 'ai_raw' THEN 'ai_generated' "
        "WHEN 'ai_edited' THEN 'ai_generated,manual' "
        "WHEN 'manual' THEN 'manual' END "
        "WHERE proposed_origin IS NOT NULL"
    )

    with op.batch_alter_table("comments") as batch:
        batch.drop_column("proposed_origin")


def downgrade():
    # Perte d'information : « affiné par l'IA » n'existait pas avant.
    with op.batch_alter_table("comments") as batch:
        batch.add_column(sa.Column("proposed_origin", sa.String(10), nullable=True))

    op.execute(
        "UPDATE comments SET proposed_origin = CASE "
        "WHEN proposed_badges LIKE '%manual%' AND proposed_badges LIKE '%ai_%' "
        "THEN 'ai_edited' "
        "WHEN proposed_badges LIKE '%ai_%' THEN 'ai_raw' "
        "ELSE 'manual' END "
        "WHERE proposed_badges IS NOT NULL"
    )

    with op.batch_alter_table("comments") as batch:
        batch.drop_column("proposed_badges")

    with op.batch_alter_table("presets") as batch:
        batch.add_column(
            sa.Column("origin", sa.String(10), nullable=False, server_default="manual")
        )

    op.execute(
        "UPDATE presets SET origin = CASE "
        "WHEN (badge_ai_generated OR badge_ai_refined) AND badge_manual "
        "THEN 'ai_edited' "
        "WHEN badge_ai_generated OR badge_ai_refined THEN 'ai_raw' "
        "ELSE 'manual' END"
    )

    with op.batch_alter_table("presets") as batch:
        batch.drop_constraint("ck_presets_badges", type_="check")
        for name in BADGE_COLUMNS:
            batch.drop_column(name)
        batch.alter_column("origin", server_default=None)
        batch.create_check_constraint(
            "ck_presets_origin", "origin IN ('ai_raw', 'ai_edited', 'manual')"
        )
