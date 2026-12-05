"""Presets communautaires et liste commune web / plugin (F21-F24, F28).

Règles d'accès :
- private   : le propriétaire seul ;
- shared    : le propriétaire et les amis avec qui il est partagé ;
- published : tout le monde, y compris sans compte (lecture).
Un preset inaccessible est traité comme inexistant (404, aucune donnée).
"""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from exceptions.custom_exceptions import (
    CannotRateOwnException,
    NotFriendsException,
    PresetNotPublishedException,
    ShareNotFoundException,
    AlreadyInLibraryException,
    InvalidTagException,
    LibraryFullException,
    NoPermissionException,
    NotInLibraryException,
    PresetNotFoundException,
)
from models.preset import (
    LIBRARY_MAX_ITEMS,
    LibraryItem,
    Preset,
    PresetShare,
    PresetTag,
    Tag,
)
from models.role import ROLE_ADMIN_ID, ROLE_STAFF_ID
from models.social import Friendship, Rating
from models.user import User
from schemas.preset import (
    AuthorSchema,
    PresetCreateSchema,
    PresetDetailSchema,
    PresetSummarySchema,
    PresetUpdateSchema,
    RemixRefSchema,
)

MODERATOR_ROLE_IDS = (ROLE_ADMIN_ID, ROLE_STAFF_ID)
GALLERY_SORTS = ("recent", "rating", "popular")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def is_moderator(user: User | None) -> bool:
    return user is not None and user.role_id in MODERATOR_ROLE_IDS


class PresetService:
    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------
    # Accès
    # ------------------------------------------------------------------
    def can_view(self, user: User | None, preset: Preset) -> bool:
        if preset.status == "published":
            return True
        if user is None:
            return False
        if preset.owner_id == user.id:
            return True
        if preset.status == "shared":
            return (
                self.db.query(PresetShare)
                .filter(
                    PresetShare.preset_id == preset.id,
                    PresetShare.user_id == user.id,
                )
                .first()
                is not None
            )
        return False

    # Concurrence (plugin et site en même temps, plusieurs utilisateurs) :
    # toute écriture qui dépend d'un comptage ou d'un état est faite sous
    # verrou de ligne (SELECT ... FOR UPDATE), toujours dans le même ordre
    # pour éviter les interblocages : l'utilisateur (limite de sa liste),
    # puis le preset (statut, compteurs, partages).
    def _lock_preset(self, preset_id: int) -> Preset | None:
        return (
            self.db.query(Preset)
            .filter(Preset.id == preset_id)
            .with_for_update()
            .populate_existing()
            .first()
        )

    def _lock_user(self, user_id: int) -> None:
        """Sérialise les opérations sur la liste d'un même utilisateur."""
        self.db.query(User.id).filter(User.id == user_id).with_for_update().first()

    def get_visible(
        self, user: User | None, preset_id: int, lock: bool = False
    ) -> Preset:
        if lock:
            preset = self._lock_preset(preset_id)
        else:
            preset = self.db.query(Preset).filter(Preset.id == preset_id).first()
        if preset is None or not self.can_view(user, preset):
            raise PresetNotFoundException()
        return preset

    def get_owned(self, user: User, preset_id: int, lock: bool = False) -> Preset:
        """Preset du user ; 403 s'il le voit sans en être propriétaire."""
        preset = self.get_visible(user, preset_id, lock=lock)
        if preset.owner_id != user.id:
            raise NoPermissionException("You are not the owner of this preset.")
        return preset

    # ------------------------------------------------------------------
    # Création / modification (propriétaire)
    # ------------------------------------------------------------------
    def create(self, user: User, data: PresetCreateSchema) -> Preset:
        """Sauvegarde depuis le plugin : preset Private, ajouté à la liste."""
        tags = self.resolve_tags(data.tags)

        if data.remixed_from_id is not None:
            self.get_visible(user, data.remixed_from_id)  # 404 si inaccessible

        self._lock_user(user.id)
        if self.library_count(user.id) >= LIBRARY_MAX_ITEMS:
            raise LibraryFullException(LIBRARY_MAX_ITEMS)

        now = _now()
        preset = Preset(
            owner_id=user.id,
            name=data.name,
            description=data.description,
            parameters=dict(data.parameters),
            status="private",
            remixed_from_id=data.remixed_from_id,
            is_remix=data.remixed_from_id is not None,
            model_id=data.model_id,
            model_name=data.model_name,
            saves_count=0,
            created_at=now,
            updated_at=now,
        )
        preset.tags = tags
        self.db.add(preset)
        self.db.flush()
        self.db.add(LibraryItem(user_id=user.id, preset_id=preset.id, added_at=now))
        self.db.commit()
        self.db.refresh(preset)
        return preset

    def list_owned(
        self, user: User, page: int, page_size: int
    ) -> tuple[list[Preset], int]:
        query = self.db.query(Preset).filter(Preset.owner_id == user.id)
        total = query.count()
        items = (
            query.options(selectinload(Preset.tags))
            .order_by(Preset.created_at.desc(), Preset.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return items, total

    def update(self, user: User, preset_id: int, data: PresetUpdateSchema) -> Preset:
        preset = self.get_owned(user, preset_id, lock=True)
        fields = data.model_fields_set

        if "tags" in fields:
            preset.tags = self.resolve_tags(data.tags)
        if "name" in fields:
            preset.name = data.name
        if "description" in fields:
            preset.description = data.description

        preset.updated_at = _now()
        self.db.commit()
        self.db.refresh(preset)
        return preset

    def set_status(self, user: User, preset_id: int, status: str) -> Preset:
        preset = self.get_owned(user, preset_id, lock=True)
        self._apply_status(preset, status)
        self.db.commit()
        self.db.refresh(preset)
        return preset

    def unpublish(self, user: User, preset_id: int) -> Preset:
        """Propriétaire ou modérateur. Repasse en Shared s'il reste des amis
        choisis, sinon en Private. Sans effet si le preset n'est pas publié."""
        preset = self._lock_preset(preset_id)
        if preset is None or not (self.can_view(user, preset) or is_moderator(user)):
            raise PresetNotFoundException()
        if preset.owner_id != user.id and not is_moderator(user):
            raise NoPermissionException("You are not the owner of this preset.")

        if preset.status == "published":
            self._apply_status(
                preset, "shared" if self._has_shares(preset) else "private"
            )
            self.db.commit()
            self.db.refresh(preset)
        return preset

    def delete(self, user: User, preset_id: int) -> None:
        """Propriétaire ou modérateur. Supprime le preset partout (listes,
        tags, partages) ; ses remix restent, sans lien."""
        preset = self._lock_preset(preset_id)
        if preset is None or not (self.can_view(user, preset) or is_moderator(user)):
            raise PresetNotFoundException()
        if preset.owner_id != user.id and not is_moderator(user):
            raise NoPermissionException("You are not the owner of this preset.")

        self.db.delete(preset)
        self.db.commit()

    def _apply_status(self, preset: Preset, status: str) -> None:
        if status == "published":
            if preset.status != "published":
                preset.published_at = _now()
        else:
            preset.published_at = None
        preset.status = status
        preset.updated_at = _now()
        self.db.flush()
        self._revoke_lost_access(preset)

    def _has_shares(self, preset: Preset) -> bool:
        return (
            self.db.query(PresetShare)
            .filter(PresetShare.preset_id == preset.id)
            .first()
            is not None
        )

    def _revoke_lost_access(self, preset: Preset) -> None:
        """Retire le preset des listes des utilisateurs qui ne peuvent plus
        le voir (F26 : il disparaît pour eux)."""
        if preset.status == "published":
            return

        stale = self.db.query(LibraryItem).filter(
            LibraryItem.preset_id == preset.id,
            LibraryItem.user_id != preset.owner_id,
        )
        if preset.status == "shared":
            shared_with = self.db.query(PresetShare.user_id).filter(
                PresetShare.preset_id == preset.id
            )
            stale = stale.filter(LibraryItem.user_id.not_in(shared_with))

        stale.delete(synchronize_session=False)
        self._refresh_saves_count(preset)

    # ------------------------------------------------------------------
    # Liste commune (F28)
    # ------------------------------------------------------------------
    def library_count(self, user_id: int) -> int:
        return (
            self.db.query(func.count(LibraryItem.preset_id))
            .filter(LibraryItem.user_id == user_id)
            .scalar()
            or 0
        )

    def list_library(self, user: User) -> list[LibraryItem]:
        items = (
            self.db.query(LibraryItem)
            .options(selectinload(LibraryItem.preset).selectinload(Preset.tags))
            .filter(LibraryItem.user_id == user.id)
            .order_by(LibraryItem.added_at.desc())
            .all()
        )
        # Filet de sécurité : un preset devenu inaccessible n'est jamais renvoyé
        visible, stale = [], []
        for item in items:
            (visible if self.can_view(user, item.preset) else stale).append(item)
        if stale:
            for item in stale:
                self.db.delete(item)
            self.db.commit()
        return visible

    def add_to_library(self, user: User, preset_id: int) -> LibraryItem:
        self._lock_user(user.id)
        preset = self.get_visible(user, preset_id, lock=True)

        exists = (
            self.db.query(LibraryItem)
            .filter(LibraryItem.user_id == user.id, LibraryItem.preset_id == preset.id)
            .first()
        )
        if exists:
            raise AlreadyInLibraryException()
        if self.library_count(user.id) >= LIBRARY_MAX_ITEMS:
            raise LibraryFullException(LIBRARY_MAX_ITEMS)

        item = LibraryItem(user_id=user.id, preset_id=preset.id, added_at=_now())
        self.db.add(item)
        self.db.flush()
        self._refresh_saves_count(preset)
        self.db.commit()
        self.db.refresh(item)
        return item

    def remove_from_library(self, user: User, preset_id: int) -> None:
        """Retire de la liste ; un preset du user reste dans « Mes presets »."""
        self._lock_user(user.id)
        preset = self._lock_preset(preset_id)
        item = (
            self.db.query(LibraryItem)
            .filter(LibraryItem.user_id == user.id, LibraryItem.preset_id == preset_id)
            .first()
        )
        if item is None or preset is None:
            raise NotInLibraryException()

        self.db.delete(item)
        self.db.flush()
        self._refresh_saves_count(preset)
        self.db.commit()

    def library_preset_ids(self, user: User | None, preset_ids: list[int]) -> set[int]:
        if user is None or not preset_ids:
            return set()
        rows = self.db.query(LibraryItem.preset_id).filter(
            LibraryItem.user_id == user.id, LibraryItem.preset_id.in_(preset_ids)
        )
        return {row[0] for row in rows}

    def _refresh_saves_count(self, preset: Preset) -> None:
        """Popularité = nombre d'utilisateurs (hors auteur) qui l'ont en liste."""
        preset.saves_count = (
            self.db.query(func.count(LibraryItem.user_id))
            .filter(
                LibraryItem.preset_id == preset.id,
                LibraryItem.user_id != preset.owner_id,
            )
            .scalar()
            or 0
        )

    # ------------------------------------------------------------------
    # Partage avec des amis (F26)
    # ------------------------------------------------------------------
    def share_with(self, owner: User, preset_id: int, user_ids: list[int]) -> Preset:
        """Partage avec des amis. Un preset Private passe en Shared ; un
        preset publié reste publié (les partages sont mémorisés)."""
        from services.notification_service import NotificationService

        preset = self.get_owned(owner, preset_id, lock=True)
        targets = list(dict.fromkeys(user_ids))  # dédoublonne, garde l'ordre
        not_friends = [uid for uid in targets if not self._are_friends(owner.id, uid)]
        if not_friends:
            raise NotFriendsException(
                "You can only share with your friends "
                f"(not friends: {', '.join(map(str, not_friends))})."
            )

        already = {
            row[0]
            for row in self.db.query(PresetShare.user_id).filter(
                PresetShare.preset_id == preset.id
            )
        }
        notifications = NotificationService(self.db)
        now = _now()
        for uid in targets:
            if uid in already:
                continue
            self.db.add(PresetShare(preset_id=preset.id, user_id=uid, created_at=now))
            notifications.notify(uid, "share", actor_id=owner.id, preset_id=preset.id)

        if preset.status == "private":
            self._apply_status(preset, "shared")
        self.db.commit()
        self.db.refresh(preset)
        return preset

    def unshare(self, owner: User, preset_id: int, user_id: int) -> Preset:
        preset = self.get_owned(owner, preset_id, lock=True)
        if not self._share_exists(preset.id, user_id):
            raise ShareNotFoundException()
        self.remove_share(preset, user_id)
        self.db.commit()
        self.db.refresh(preset)
        return preset

    def remove_share(self, preset: Preset, user_id: int) -> None:
        """Retire un partage (sans commit). Un preset Shared qui n'est plus
        partagé avec personne repasse en Private ; le preset disparaît de
        la liste de l'ex-destinataire."""
        self.db.query(PresetShare).filter(
            PresetShare.preset_id == preset.id, PresetShare.user_id == user_id
        ).delete(synchronize_session=False)
        self.db.flush()
        if preset.status == "shared" and not self._has_shares(preset):
            self._apply_status(preset, "private")
        else:
            self._revoke_lost_access(preset)

    def list_shares(self, owner: User, preset_id: int) -> list[tuple[User, datetime]]:
        preset = self.get_owned(owner, preset_id)
        rows = (
            self.db.query(User, PresetShare.created_at)
            .join(PresetShare, PresetShare.user_id == User.id)
            .filter(PresetShare.preset_id == preset.id)
            .order_by(PresetShare.created_at.desc())
            .all()
        )
        return [(user, shared_at) for user, shared_at in rows]

    def shared_with_me(
        self, user: User, page: int, page_size: int
    ) -> tuple[list[Preset], int]:
        """Onglet « Shared with me » : presets partagés avec moi (Shared ou
        Published), du plus récent partage au plus ancien."""
        query = (
            self.db.query(Preset)
            .join(PresetShare, PresetShare.preset_id == Preset.id)
            .filter(
                PresetShare.user_id == user.id,
                Preset.status.in_(("shared", "published")),
            )
        )
        total = query.count()
        items = (
            query.options(selectinload(Preset.tags))
            .order_by(PresetShare.created_at.desc(), Preset.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return items, total

    def _are_friends(self, a: int, b: int) -> bool:
        low, high = (a, b) if a < b else (b, a)
        return self.db.get(Friendship, (low, high)) is not None

    def _share_exists(self, preset_id: int, user_id: int) -> bool:
        return (
            self.db.query(PresetShare)
            .filter(PresetShare.preset_id == preset_id, PresetShare.user_id == user_id)
            .first()
            is not None
        )

    # ------------------------------------------------------------------
    # Galerie publique (F27)
    # ------------------------------------------------------------------
    def gallery(
        self,
        sort: str = "recent",
        tags: list[str] | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Preset], int]:
        """Presets publiés uniquement. Plusieurs tags = le preset doit tous
        les avoir."""
        query = self.db.query(Preset).filter(Preset.status == "published")

        for slug in tags or []:
            tagged = (
                select(PresetTag.preset_id)
                .join(Tag, Tag.id == PresetTag.tag_id)
                .where(Tag.slug == slug.strip().lower())
            )
            query = query.filter(Preset.id.in_(tagged))

        if search and search.strip():
            pattern = (
                search.strip()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            query = query.filter(Preset.name.ilike(f"%{pattern}%", escape="\\"))

        total = query.count()

        if sort == "rating":
            order = (
                Preset.rating_avg.desc().nulls_last(),
                Preset.rating_count.desc(),
                Preset.published_at.desc(),
            )
        elif sort == "popular":
            order = (Preset.saves_count.desc(), Preset.published_at.desc())
        else:
            order = (Preset.published_at.desc(),)

        items = (
            query.options(selectinload(Preset.tags))
            .order_by(*order, Preset.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return items, total

    # ------------------------------------------------------------------
    # Notes (F29)
    # ------------------------------------------------------------------
    def rate(self, user: User, preset_id: int, stars: int) -> Preset:
        """Une note par compte ; noter à nouveau remplace l'ancienne note."""
        from services.notification_service import NotificationService

        preset = self.get_visible(user, preset_id, lock=True)
        if preset.status != "published":
            raise PresetNotPublishedException()
        if preset.owner_id == user.id:
            raise CannotRateOwnException()

        rating = self.db.get(Rating, (user.id, preset.id))
        now = _now()
        if rating is None:
            self.db.add(
                Rating(
                    user_id=user.id,
                    preset_id=preset.id,
                    stars=stars,
                    created_at=now,
                    updated_at=now,
                )
            )
            # Une seule notification par personne (pas à chaque changement)
            NotificationService(self.db).notify(
                preset.owner_id, "rating", actor_id=user.id, preset_id=preset.id
            )
        else:
            rating.stars = stars
            rating.updated_at = now
        self.db.flush()
        self._refresh_rating(preset)
        self.db.commit()
        self.db.refresh(preset)
        return preset

    def unrate(self, user: User, preset_id: int) -> Preset:
        preset = self.get_visible(user, preset_id, lock=True)
        rating = self.db.get(Rating, (user.id, preset.id))
        if rating is not None:
            self.db.delete(rating)
            self.db.flush()
            self._refresh_rating(preset)
            self.db.commit()
            self.db.refresh(preset)
        return preset

    def my_rating(self, user: User | None, preset_id: int) -> int | None:
        if user is None:
            return None
        rating = self.db.get(Rating, (user.id, preset_id))
        return rating.stars if rating is not None else None

    def _refresh_rating(self, preset: Preset) -> None:
        avg, count = (
            self.db.query(func.avg(Rating.stars), func.count(Rating.user_id))
            .filter(Rating.preset_id == preset.id)
            .one()
        )
        preset.rating_count = count or 0
        preset.rating_avg = round(float(avg), 2) if count else None

    # ------------------------------------------------------------------
    # Tags
    # ------------------------------------------------------------------
    def list_tags(self) -> list[Tag]:
        return self.db.query(Tag).order_by(Tag.slug).all()

    def resolve_tags(self, slugs: list[str] | None) -> list[Tag]:
        if not slugs:
            return []
        found = self.db.query(Tag).filter(Tag.slug.in_(slugs)).all()
        by_slug = {tag.slug: tag for tag in found}
        unknown = [s for s in slugs if s not in by_slug]
        if unknown:
            raise InvalidTagException(unknown)
        return [by_slug[s] for s in slugs]

    # ------------------------------------------------------------------
    # Sérialisation
    # ------------------------------------------------------------------
    @staticmethod
    def author_of(user: User) -> AuthorSchema:
        info = user.info
        return AuthorSchema(
            id=user.id,
            username=info.username if info else None,
            avatar_url=info.avatar_url if info else None,
        )

    def to_summary(self, preset: Preset, viewer: User | None) -> PresetSummarySchema:
        return PresetSummarySchema(**self._summary_fields(preset, viewer))

    def to_detail(
        self, preset: Preset, viewer: User | None, in_library: bool | None = None
    ) -> PresetDetailSchema:
        if in_library is None:
            in_library = preset.id in self.library_preset_ids(viewer, [preset.id])
        return PresetDetailSchema(
            **self._summary_fields(preset, viewer),
            description=preset.description,
            parameters=preset.parameters,
            is_owner=viewer is not None and viewer.id == preset.owner_id,
            in_library=in_library,
            my_rating=self.my_rating(viewer, preset.id),
        )

    def _summary_fields(self, preset: Preset, viewer: User | None) -> dict:
        remix_of = None
        original = preset.remixed_from
        if original is not None and self.can_view(viewer, original):
            remix_of = RemixRefSchema(
                id=original.id,
                name=original.name,
                author=self.author_of(original.owner),
            )
        return {
            "id": preset.id,
            "name": preset.name,
            "status": preset.status,
            "tags": [tag.slug for tag in preset.tags],
            "author": self.author_of(preset.owner),
            "saves_count": preset.saves_count or 0,
            "rating_avg": preset.rating_avg,
            "rating_count": preset.rating_count or 0,
            "is_remix": bool(preset.is_remix),
            "remix_of": remix_of,
            "model_id": preset.model_id,
            "model_name": preset.model_name,
            "created_at": preset.created_at,
            "published_at": preset.published_at,
        }
