"""Partie communautaire : amis (F25), notes (F29), commentaires et
propositions (F30-F33), notifications (F34)."""

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from database.base import Base

COMMENT_MAX_LENGTH = 2000

NOTIFICATION_TYPES = (
    "comment",  # commentaire sur mon preset
    "reply",  # réponse sur mon preset ou à mon commentaire
    "proposal",  # proposition de modification sur mon preset
    "friend_request",  # demande d'ami reçue
    "friend_accepted",  # ma demande a été acceptée
    "share",  # un ami a partagé un preset avec moi
    "rating",  # mon preset a reçu une note
)


class FriendRequest(Base):
    """Demande en attente. Acceptée ou refusée, elle est supprimée."""

    __tablename__ = "friend_requests"

    id = Column(Integer, primary_key=True, autoincrement=True)
    from_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    to_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    from_user = relationship("User", foreign_keys=[from_user_id])
    to_user = relationship("User", foreign_keys=[to_user_id])

    __table_args__ = (
        UniqueConstraint("from_user_id", "to_user_id", name="uq_friend_request"),
        CheckConstraint("from_user_id <> to_user_id", name="ck_friend_request_self"),
        Index("idx_friend_requests_to", "to_user_id"),
    )


class Friendship(Base):
    """Une ligne par paire d'amis, avec user_a_id < user_b_id."""

    __tablename__ = "friendships"

    user_a_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    user_b_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("user_a_id < user_b_id", name="ck_friendship_order"),
        Index("idx_friendships_b", "user_b_id"),
    )


class Rating(Base):
    """Une note de 1 à 5 par compte et par preset publié."""

    __tablename__ = "ratings"

    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    preset_id = Column(
        Integer, ForeignKey("presets.id", ondelete="CASCADE"), primary_key=True
    )
    stars = Column(Integer, nullable=False)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("stars BETWEEN 1 AND 5", name="ck_ratings_stars"),
        Index("idx_ratings_preset", "preset_id"),
    )


class Comment(Base):
    """Commentaire racine (parent_id NULL) ou réponse (un seul niveau).

    Un commentaire racine peut porter une proposition de modification
    (proposed_parameters) : c'est une « version » (onglet Versions).
    Supprimé alors qu'il a des réponses : on garde la ligne vidée
    (deleted_at) pour afficher « Comment deleted ».
    """

    __tablename__ = "comments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    preset_id = Column(
        Integer, ForeignKey("presets.id", ondelete="CASCADE"), nullable=False
    )
    author_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    parent_id = Column(
        Integer, ForeignKey("comments.id", ondelete="CASCADE"), nullable=True
    )
    body = Column(Text, nullable=True)
    # none_as_null : None = vrai NULL SQL (sinon JSON "null", compté comme proposition)
    proposed_parameters = Column(JSON(none_as_null=True), nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    edited_at = Column(DateTime(timezone=True), nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True)

    author = relationship("User")
    preset = relationship("Preset")
    replies = relationship(
        "Comment",
        order_by="Comment.id",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("idx_comments_preset_parent", "preset_id", "parent_id", "created_at"),
        Index("idx_comments_parent", "parent_id"),
    )


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    type = Column(String(20), nullable=False)
    actor_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    preset_id = Column(
        Integer, ForeignKey("presets.id", ondelete="CASCADE"), nullable=True
    )
    comment_id = Column(
        Integer, ForeignKey("comments.id", ondelete="CASCADE"), nullable=True
    )
    read_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    actor = relationship("User", foreign_keys=[actor_id])
    preset = relationship("Preset")

    __table_args__ = (
        Index("idx_notifications_user_created", "user_id", "created_at"),
        Index("idx_notifications_user_unread", "user_id", "read_at"),
    )


class NotificationPreference(Base):
    """Types de notifications activés (tout est activé par défaut)."""

    __tablename__ = "notification_preferences"

    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    comment = Column(Boolean, nullable=False, default=True, server_default="true")
    reply = Column(Boolean, nullable=False, default=True, server_default="true")
    proposal = Column(Boolean, nullable=False, default=True, server_default="true")
    friend_request = Column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    friend_accepted = Column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    share = Column(Boolean, nullable=False, default=True, server_default="true")
    rating = Column(Boolean, nullable=False, default=True, server_default="true")
