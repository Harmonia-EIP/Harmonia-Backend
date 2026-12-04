"""Notifications (F34) : la cloche du site.

`notify()` est appelé par les autres services (commentaires, amis, partages,
notes). Il ne commit pas : la notification part dans la même transaction que
l'action qui la déclenche. Jamais de notification pour soi-même, ni pour un
type désactivé dans les préférences.
"""

from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from exceptions.custom_exceptions import NotificationNotFoundException
from models.social import NOTIFICATION_TYPES, Notification, NotificationPreference
from models.user import User
from schemas.social import (
    NotificationPreferencesSchema,
    NotificationPreferencesUpdateSchema,
    NotificationPresetSchema,
    NotificationSchema,
)

# On garde les N plus récentes par utilisateur
MAX_NOTIFICATIONS_PER_USER = 200


class NotificationService:
    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------
    # Création (appelée par les autres services)
    # ------------------------------------------------------------------
    def notify(
        self,
        user_id: int,
        type_: str,
        actor_id: int | None = None,
        preset_id: int | None = None,
        comment_id: int | None = None,
    ) -> Notification | None:
        if type_ not in NOTIFICATION_TYPES:
            raise ValueError(f"Unknown notification type: {type_}")
        if actor_id is not None and actor_id == user_id:
            return None
        if not self.is_enabled(user_id, type_):
            return None

        notification = Notification(
            user_id=user_id,
            type=type_,
            actor_id=actor_id,
            preset_id=preset_id,
            comment_id=comment_id,
            created_at=datetime.now(timezone.utc),
        )
        self.db.add(notification)
        self.db.flush()
        self._purge(user_id)
        return notification

    def is_enabled(self, user_id: int, type_: str) -> bool:
        prefs = self.db.get(NotificationPreference, user_id)
        return True if prefs is None else bool(getattr(prefs, type_))

    def _purge(self, user_id: int) -> None:
        old_ids = [
            row[0]
            for row in self.db.query(Notification.id)
            .filter(Notification.user_id == user_id)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset(MAX_NOTIFICATIONS_PER_USER)
            .all()
        ]
        if old_ids:
            self.db.query(Notification).filter(Notification.id.in_(old_ids)).delete(
                synchronize_session=False
            )

    # ------------------------------------------------------------------
    # Lecture
    # ------------------------------------------------------------------
    def list_for_user(
        self, user: User, page: int, page_size: int, unread_only: bool = False
    ) -> tuple[list[Notification], int]:
        query = self.db.query(Notification).filter(Notification.user_id == user.id)
        if unread_only:
            query = query.filter(Notification.read_at.is_(None))
        total = query.count()
        items = (
            query.options(
                selectinload(Notification.actor), selectinload(Notification.preset)
            )
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return items, total

    def unread_count(self, user: User) -> int:
        return (
            self.db.query(func.count(Notification.id))
            .filter(Notification.user_id == user.id, Notification.read_at.is_(None))
            .scalar()
            or 0
        )

    def mark_read(self, user: User, notification_id: int) -> Notification:
        notification = (
            self.db.query(Notification)
            .filter(Notification.id == notification_id, Notification.user_id == user.id)
            .first()
        )
        if notification is None:
            raise NotificationNotFoundException()
        if notification.read_at is None:
            notification.read_at = datetime.now(timezone.utc)
            self.db.commit()
        return notification

    def mark_all_read(self, user: User) -> int:
        count = (
            self.db.query(Notification)
            .filter(Notification.user_id == user.id, Notification.read_at.is_(None))
            .update(
                {Notification.read_at: datetime.now(timezone.utc)},
                synchronize_session=False,
            )
        )
        self.db.commit()
        return count

    # ------------------------------------------------------------------
    # Préférences
    # ------------------------------------------------------------------
    def get_preferences(self, user: User) -> NotificationPreferencesSchema:
        prefs = self.db.get(NotificationPreference, user.id)
        if prefs is None:
            return NotificationPreferencesSchema()
        return NotificationPreferencesSchema(
            **{t: bool(getattr(prefs, t)) for t in NOTIFICATION_TYPES}
        )

    def update_preferences(
        self, user: User, data: NotificationPreferencesUpdateSchema
    ) -> NotificationPreferencesSchema:
        prefs = self.db.get(NotificationPreference, user.id)
        if prefs is None:
            prefs = NotificationPreference(
                user_id=user.id, **{t: True for t in NOTIFICATION_TYPES}
            )
            self.db.add(prefs)
        for name, value in data.model_dump(exclude_none=True).items():
            setattr(prefs, name, value)
        self.db.commit()
        return self.get_preferences(user)

    # ------------------------------------------------------------------
    @staticmethod
    def to_schema(notification: Notification) -> NotificationSchema:
        from services.preset_service import PresetService  # évite un import circulaire

        actor = notification.actor
        preset = notification.preset
        return NotificationSchema(
            id=notification.id,
            type=notification.type,
            actor=PresetService.author_of(actor) if actor is not None else None,
            preset=(
                NotificationPresetSchema(id=preset.id, name=preset.name)
                if preset is not None
                else None
            ),
            comment_id=notification.comment_id,
            is_read=notification.read_at is not None,
            created_at=notification.created_at,
        )
