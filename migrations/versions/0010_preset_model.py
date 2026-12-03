"""Presets : modèle IA qui a généré le son (id et nom), comme l'historique.

Les presets existants restent à NULL (modèle inconnu).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("presets", sa.Column("model_id", sa.String(100), nullable=True))
    op.add_column("presets", sa.Column("model_name", sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column("presets", "model_name")
    op.drop_column("presets", "model_id")
