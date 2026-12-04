"""Réglages du compte : mode d'info-bulles, partagé entre le site et le plugin
(tout, paramètres audio seuls, header / interface seuls, aucune).

Les comptes existants gardent toutes les info-bulles.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("user_params") as batch:
        batch.add_column(
            sa.Column(
                "tooltip_mode", sa.String(10), nullable=False, server_default="all"
            )
        )
        batch.create_check_constraint(
            "ck_user_params_tooltip_mode",
            "tooltip_mode IN ('all', 'audio', 'header', 'none')",
        )


def downgrade() -> None:
    with op.batch_alter_table("user_params") as batch:
        batch.drop_constraint("ck_user_params_tooltip_mode", type_="check")
        batch.drop_column("tooltip_mode")
