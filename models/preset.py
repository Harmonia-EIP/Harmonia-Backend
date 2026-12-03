"""Presets communautaires (F21-F24, F28).

- Les paramètres sont figés à la sauvegarde : on ne modifie ensuite que le
  nom, la description, les tags et le statut.
- Un remix garde un lien vers l'original ; si l'original est supprimé, le
  lien passe à NULL mais `is_remix` reste vrai (« preset supprimé »).
"""

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from database.base import Base

STATUSES = ("private", "shared", "published")

PRESET_NAME_MAX = 100
PRESET_DESCRIPTION_MAX = 500
MAX_TAGS_PER_PRESET = 5
LIBRARY_MAX_ITEMS = 100


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Preset(Base):
    __tablename__ = "presets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name = Column(String(PRESET_NAME_MAX), nullable=False)
    description = Column(String(PRESET_DESCRIPTION_MAX), nullable=True)
    parameters = Column(JSON, nullable=False)
    status = Column(String(10), nullable=False, default="private")

    remixed_from_id = Column(
        Integer, ForeignKey("presets.id", ondelete="SET NULL"), nullable=True
    )
    is_remix = Column(Boolean, nullable=False, default=False, server_default="false")

    # Modèle IA qui a généré le son, comme dans l'historique (None : inconnu,
    # preset fait à la main ou enregistré avant ce champ)
    model_id = Column(String(100), nullable=True)
    model_name = Column(String(200), nullable=True)

    # Popularité (F27) : nombre d'utilisateurs, hors auteur, qui l'ont dans leur liste
    saves_count = Column(Integer, nullable=False, default=0, server_default="0")

    # Notes (F29), mises à jour à chaque note : moyenne None si aucune note
    rating_avg = Column(Float, nullable=True)
    rating_count = Column(Integer, nullable=False, default=0, server_default="0")

    published_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    owner = relationship("User")
    remixed_from = relationship("Preset", remote_side=[id])
    tags = relationship("Tag", secondary="preset_tags", order_by="Tag.slug")

    __table_args__ = (
        CheckConstraint(_in("status", STATUSES), name="ck_presets_status"),
        Index("idx_presets_owner", "owner_id"),
        Index("idx_presets_status_published", "status", "published_at"),
    )


class Tag(Base):
    """Liste fixe de filtres (bass, lead, pad...), remplie par migration."""

    __tablename__ = "tags"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slug = Column(String(30), nullable=False, unique=True)
    label = Column(String(50), nullable=False)


class PresetTag(Base):
    __tablename__ = "preset_tags"

    preset_id = Column(
        Integer, ForeignKey("presets.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id = Column(
        Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )


class PresetShare(Base):
    """Amis avec qui un preset est partagé (statut Shared, F26)."""

    __tablename__ = "preset_shares"

    preset_id = Column(
        Integer, ForeignKey("presets.id", ondelete="CASCADE"), primary_key=True
    )
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class LibraryItem(Base):
    """Liste commune web / plugin (F28), LIBRARY_MAX_ITEMS par utilisateur."""

    __tablename__ = "library_items"

    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    preset_id = Column(
        Integer, ForeignKey("presets.id", ondelete="CASCADE"), primary_key=True
    )
    added_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    preset = relationship("Preset")

    __table_args__ = (Index("idx_library_user_added", "user_id", "added_at"),)
