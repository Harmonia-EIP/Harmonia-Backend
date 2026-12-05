"""Amis (F25).

- Demande par pseudo (insensible à la casse).
- Si l'autre m'a déjà envoyé une demande, en envoyer une l'accepte.
- Retirer un ami supprime les partages entre les deux (dans les deux sens).
"""

from datetime import datetime, timezone

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from exceptions.custom_exceptions import (
    AlreadyFriendsException,
    CannotFriendSelfException,
    FriendRequestExistsException,
    FriendRequestNotFoundException,
    NotFriendsException,
    UserNotFoundException,
)
from models.preset import Preset, PresetShare
from models.social import FriendRequest, Friendship
from models.user import User
from models.user_info import UserInfo
from schemas.social import FriendRequestSchema, FriendSchema
from services.notification_service import NotificationService
from services.preset_service import PresetService


def _pair(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


class FriendService:
    def __init__(self, db: Session):
        self.db = db
        self.notifications = NotificationService(db)

    # ------------------------------------------------------------------
    def are_friends(self, a: int, b: int) -> bool:
        low, high = _pair(a, b)
        return self.db.get(Friendship, (low, high)) is not None

    def list_friends(self, user: User) -> list[tuple[User, datetime]]:
        rows = (
            self.db.query(Friendship)
            .filter(
                or_(Friendship.user_a_id == user.id, Friendship.user_b_id == user.id)
            )
            .all()
        )
        since = {
            (r.user_b_id if r.user_a_id == user.id else r.user_a_id): r.created_at
            for r in rows
        }
        if not since:
            return []
        friends = self.db.query(User).filter(User.id.in_(since)).all()
        result = [(f, since[f.id]) for f in friends]
        result.sort(key=lambda fs: (fs[0].info.username if fs[0].info else "").lower())
        return result

    def list_requests(
        self, user: User
    ) -> tuple[list[FriendRequest], list[FriendRequest]]:
        incoming = (
            self.db.query(FriendRequest)
            .filter(FriendRequest.to_user_id == user.id)
            .order_by(FriendRequest.created_at.desc())
            .all()
        )
        outgoing = (
            self.db.query(FriendRequest)
            .filter(FriendRequest.from_user_id == user.id)
            .order_by(FriendRequest.created_at.desc())
            .all()
        )
        return incoming, outgoing

    # ------------------------------------------------------------------
    def send_request(
        self, user: User, username: str
    ) -> tuple[FriendRequest | None, User]:
        """Renvoie (demande créée, None si acceptation directe ; destinataire)."""
        target = (
            self.db.query(User)
            .join(UserInfo)
            .filter(func.lower(UserInfo.username) == username.strip().lower())
            .first()
        )
        if target is None or not target.is_active:
            raise UserNotFoundException("No user with this username.")
        if target.id == user.id:
            raise CannotFriendSelfException()
        if self.are_friends(user.id, target.id):
            raise AlreadyFriendsException()

        existing = self._find_request(user.id, target.id)
        if existing is not None:
            raise FriendRequestExistsException()

        reverse = self._find_request(target.id, user.id)
        if reverse is not None:
            # Il m'avait déjà invité : on devient amis directement
            self._make_friends(reverse)
            self.db.commit()
            return None, target

        request = FriendRequest(
            from_user_id=user.id,
            to_user_id=target.id,
            created_at=datetime.now(timezone.utc),
        )
        self.db.add(request)
        self.db.flush()
        self.notifications.notify(target.id, "friend_request", actor_id=user.id)
        self.db.commit()
        self.db.refresh(request)
        return request, target

    def accept(self, user: User, request_id: int) -> User:
        request = self._get_request(request_id)
        if request.to_user_id != user.id:
            raise FriendRequestNotFoundException()
        sender = request.from_user
        self._make_friends(request)
        self.db.commit()
        return sender

    def decline(self, user: User, request_id: int) -> None:
        request = self._get_request(request_id)
        if request.to_user_id != user.id:
            raise FriendRequestNotFoundException()
        self.db.delete(request)
        self.db.commit()

    def cancel(self, user: User, request_id: int) -> None:
        request = self._get_request(request_id)
        if request.from_user_id != user.id:
            raise FriendRequestNotFoundException()
        self.db.delete(request)
        self.db.commit()

    def remove_friend(self, user: User, friend_id: int) -> None:
        low, high = _pair(user.id, friend_id)
        friendship = self.db.get(Friendship, (low, high))
        if friendship is None:
            raise NotFriendsException("This user is not your friend.")
        self.db.delete(friendship)
        self.db.flush()
        self._drop_shares_between(user.id, friend_id)
        self.db.commit()

    # ------------------------------------------------------------------
    def _find_request(self, from_id: int, to_id: int) -> FriendRequest | None:
        return (
            self.db.query(FriendRequest)
            .filter(
                FriendRequest.from_user_id == from_id,
                FriendRequest.to_user_id == to_id,
            )
            .first()
        )

    def _get_request(self, request_id: int) -> FriendRequest:
        request = self.db.get(FriendRequest, request_id)
        if request is None:
            raise FriendRequestNotFoundException()
        return request

    def _make_friends(self, request: FriendRequest) -> None:
        low, high = _pair(request.from_user_id, request.to_user_id)
        if self.db.get(Friendship, (low, high)) is None:
            self.db.add(
                Friendship(
                    user_a_id=low, user_b_id=high, created_at=datetime.now(timezone.utc)
                )
            )
        sender_id, accepter_id = request.from_user_id, request.to_user_id
        self.db.delete(request)
        self.db.flush()
        self.notifications.notify(sender_id, "friend_accepted", actor_id=accepter_id)

    def _drop_shares_between(self, a: int, b: int) -> None:
        """Supprime les partages entre a et b, puis applique les règles de
        statut / liste aux presets concernés."""
        presets = (
            self.db.query(Preset)
            .join(PresetShare, PresetShare.preset_id == Preset.id)
            .filter(
                or_(
                    (Preset.owner_id == a) & (PresetShare.user_id == b),
                    (Preset.owner_id == b) & (PresetShare.user_id == a),
                )
            )
            .order_by(Preset.id)  # ordre fixe : pas d'interblocage
            .with_for_update(of=Preset)
            .populate_existing()
            .all()
        )
        presets_service = PresetService(self.db)
        for preset in presets:
            other = b if preset.owner_id == a else a
            presets_service.remove_share(preset, other)

    # ------------------------------------------------------------------
    @staticmethod
    def to_friend(user: User, since: datetime) -> FriendSchema:
        author = PresetService.author_of(user)
        return FriendSchema(**author.model_dump(), since=since)

    @staticmethod
    def to_request(request: FriendRequest, viewer: User) -> FriendRequestSchema:
        other = (
            request.to_user if request.from_user_id == viewer.id else request.from_user
        )
        return FriendRequestSchema(
            id=request.id,
            user=PresetService.author_of(other),
            created_at=request.created_at,
        )
