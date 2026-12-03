"""Communauté : amis, notes, commentaires / propositions, notifications.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _created_at():
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )


def _user_fk(name, **kw):
    return sa.Column(
        name, sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), **kw
    )


def upgrade() -> None:
    op.create_table(
        "friend_requests",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _user_fk("from_user_id", nullable=False),
        _user_fk("to_user_id", nullable=False),
        _created_at(),
        sa.UniqueConstraint("from_user_id", "to_user_id", name="uq_friend_request"),
        sa.CheckConstraint("from_user_id <> to_user_id", name="ck_friend_request_self"),
    )
    op.create_index("idx_friend_requests_to", "friend_requests", ["to_user_id"])

    op.create_table(
        "friendships",
        _user_fk("user_a_id", primary_key=True),
        _user_fk("user_b_id", primary_key=True),
        _created_at(),
        sa.CheckConstraint("user_a_id < user_b_id", name="ck_friendship_order"),
    )
    op.create_index("idx_friendships_b", "friendships", ["user_b_id"])

    op.create_table(
        "ratings",
        _user_fk("user_id", primary_key=True),
        sa.Column(
            "preset_id",
            sa.Integer(),
            sa.ForeignKey("presets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("stars", sa.Integer(), nullable=False),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("stars BETWEEN 1 AND 5", name="ck_ratings_stars"),
    )
    op.create_index("idx_ratings_preset", "ratings", ["preset_id"])

    op.create_table(
        "comments",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "preset_id",
            sa.Integer(),
            sa.ForeignKey("presets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        _user_fk("author_id", nullable=False),
        sa.Column(
            "parent_id",
            sa.Integer(),
            sa.ForeignKey("comments.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("proposed_parameters", sa.JSON(), nullable=True),
        sa.Column("proposed_origin", sa.String(10), nullable=True),
        _created_at(),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "idx_comments_preset_parent",
        "comments",
        ["preset_id", "parent_id", "created_at"],
    )
    op.create_index("idx_comments_parent", "comments", ["parent_id"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _user_fk("user_id", nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column(
            "actor_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "preset_id",
            sa.Integer(),
            sa.ForeignKey("presets.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "comment_id",
            sa.Integer(),
            sa.ForeignKey("comments.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
    )
    op.create_index(
        "idx_notifications_user_created", "notifications", ["user_id", "created_at"]
    )
    op.create_index(
        "idx_notifications_user_unread", "notifications", ["user_id", "read_at"]
    )

    op.create_table(
        "notification_preferences",
        _user_fk("user_id", primary_key=True),
        *[
            sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.true())
            for name in (
                "comment",
                "reply",
                "proposal",
                "friend_request",
                "friend_accepted",
                "share",
                "rating",
            )
        ],
    )


def downgrade() -> None:
    op.drop_table("notification_preferences")
    op.drop_table("notifications")
    op.drop_table("comments")
    op.drop_table("ratings")
    op.drop_table("friendships")
    op.drop_table("friend_requests")
