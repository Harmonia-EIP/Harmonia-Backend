"""Commentaires, réponses, propositions et versions (F30-F33).

- Commentaires possibles sur les presets Shared et Published, lisibles par
  quiconque voit le preset (y compris sans compte s'il est publié).
- Un seul niveau de réponses : répondre à une réponse ajoute au même fil.
- Une proposition (preset modifié joint) n'est possible que sur un
  commentaire racine ; l'onglet Versions liste ces commentaires.
- Supprimer un commentaire qui a des réponses le vide (« Comment deleted »)
  sans casser le fil ; sinon il est supprimé.
"""

from datetime import datetime, timezone

from sqlalchemy.orm import Session, selectinload

from exceptions.custom_exceptions import (
    CommentNotFoundException,
    CommentsDisabledException,
    InvalidCommentException,
    NoPermissionException,
    PresetNotFoundException,
)
from models.preset import PRESET_NAME_MAX, Preset
from models.social import Comment
from models.user import User
from schemas.preset import PresetCreateSchema
from schemas.social import (
    CommentCreateSchema,
    CommentSchema,
    ParameterDiffSchema,
    ProposalSchema,
)
from services.notification_service import NotificationService
from services.preset_service import PresetService, is_moderator

FLOAT_TOLERANCE = 1e-9


def _now() -> datetime:
    return datetime.now(timezone.utc)


def diff_parameters(
    old: dict[str, float], new: dict[str, float]
) -> list[ParameterDiffSchema]:
    """Paramètres modifiés, ajoutés ou retirés, triés par nom."""
    changes = []
    for name in sorted(set(old) | set(new)):
        before, after = old.get(name), new.get(name)
        if before is None or after is None:
            if before != after:
                changes.append(ParameterDiffSchema(name=name, old=before, new=after))
        elif abs(before - after) > FLOAT_TOLERANCE:
            changes.append(ParameterDiffSchema(name=name, old=before, new=after))
    return changes


class CommentService:
    def __init__(self, db: Session):
        self.db = db
        self.presets = PresetService(db)
        self.notifications = NotificationService(db)

    # ------------------------------------------------------------------
    # Lecture
    # ------------------------------------------------------------------
    def list_for_preset(
        self, viewer: User | None, preset_id: int, page: int, page_size: int
    ) -> tuple[Preset, list[Comment], int]:
        """Commentaires racines (plus récents d'abord) avec leurs réponses
        (plus anciennes d'abord)."""
        preset = self.presets.get_visible(viewer, preset_id)
        query = self.db.query(Comment).filter(
            Comment.preset_id == preset.id, Comment.parent_id.is_(None)
        )
        total = query.count()
        roots = (
            query.options(
                selectinload(Comment.author),
                selectinload(Comment.replies).selectinload(Comment.author),
            )
            .order_by(Comment.created_at.desc(), Comment.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return preset, roots, total

    def versions(
        self, viewer: User | None, preset_id: int
    ) -> tuple[Preset, list[Comment]]:
        """Onglet Versions (F33) : commentaires avec une proposition."""
        preset = self.presets.get_visible(viewer, preset_id)
        items = (
            self.db.query(Comment)
            .options(selectinload(Comment.author))
            .filter(
                Comment.preset_id == preset.id,
                Comment.parent_id.is_(None),
                Comment.proposed_parameters.isnot(None),
                Comment.deleted_at.is_(None),
            )
            .order_by(Comment.created_at.desc(), Comment.id.desc())
            .all()
        )
        return preset, items

    # ------------------------------------------------------------------
    # Écriture
    # ------------------------------------------------------------------
    def create(self, user: User, preset_id: int, data: CommentCreateSchema) -> Comment:
        preset = self.presets.get_visible(user, preset_id)
        if preset.status == "private":
            raise CommentsDisabledException()

        replied_to = None
        root_id = None
        if data.parent_id is not None:
            replied_to = self._get_in_preset(data.parent_id, preset.id)
            root = self._lock(replied_to.parent_id or replied_to.id)
            if root is None:  # supprimé pendant la requête
                raise CommentNotFoundException()
            if replied_to.id != root.id:
                self.db.refresh(replied_to)
            if root.deleted_at is not None or replied_to.deleted_at is not None:
                raise InvalidCommentException("You cannot reply to a deleted comment.")
            root_id = root.id

        comment = Comment(
            preset_id=preset.id,
            author_id=user.id,
            parent_id=root_id,
            body=data.body,
            proposed_parameters=(
                dict(data.proposal.parameters) if data.proposal else None
            ),
            created_at=_now(),
        )
        self.db.add(comment)
        self.db.flush()
        self._notify_new_comment(user, preset, comment, replied_to)
        self.db.commit()
        self.db.refresh(comment)
        return comment

    def update(self, user: User, comment_id: int, body: str) -> Comment:
        comment = self._get_visible(user, comment_id)
        if comment.author_id != user.id:
            raise NoPermissionException("You can only edit your own comments.")
        if comment.deleted_at is not None:
            raise InvalidCommentException("You cannot edit a deleted comment.")
        comment.body = body
        comment.edited_at = _now()
        self.db.commit()
        self.db.refresh(comment)
        return comment

    def delete(self, user: User, comment_id: int) -> None:
        """Auteur du commentaire, propriétaire du preset, ADMIN ou STAFF."""
        comment = self._get(comment_id)
        # Ordre fixe (racine puis réponse) : pas d'interblocage avec une
        # réponse ou une autre suppression dans le même fil.
        root_id = comment.parent_id or comment.id
        if self._lock(root_id) is None:
            raise CommentNotFoundException()
        if comment.parent_id is not None:
            comment = self._lock(comment.id)
            if comment is None:
                raise CommentNotFoundException()
        preset = comment.preset
        if not (self.presets.can_view(user, preset) or is_moderator(user)):
            raise CommentNotFoundException()
        if comment.deleted_at is not None:
            raise CommentNotFoundException()
        if not (
            comment.author_id == user.id
            or preset.owner_id == user.id
            or is_moderator(user)
        ):
            raise NoPermissionException("You cannot delete this comment.")

        if comment.parent_id is None and self._has_replies(comment.id):
            comment.body = None
            comment.proposed_parameters = None
            comment.deleted_at = _now()
        else:
            parent_id = comment.parent_id
            self.db.delete(comment)
            self.db.flush()
            # Dernière réponse d'un commentaire déjà supprimé : on retire le fil
            if parent_id is not None:
                parent = self.db.get(Comment, parent_id)
                if (
                    parent is not None
                    and parent.deleted_at is not None
                    and not self._has_replies(parent.id)
                ):
                    self.db.delete(parent)
        self.db.commit()

    def save_version(self, user: User, comment_id: int) -> Preset:
        """Ajoute une version (F33) à ma liste : crée un preset Private à moi,
        remix du preset d'origine, avec les paramètres proposés."""
        comment = self._get_visible(user, comment_id)
        if comment.proposed_parameters is None or comment.deleted_at is not None:
            raise InvalidCommentException("This comment has no proposed preset.")

        original = comment.preset
        author = comment.author.info.username if comment.author.info else "?"
        suffix = f" (v. {author})"
        name = original.name[: PRESET_NAME_MAX - len(suffix)] + suffix
        return self.presets.create(
            user,
            PresetCreateSchema(
                name=name,
                parameters=comment.proposed_parameters,
                tags=[tag.slug for tag in original.tags],
                remixed_from_id=original.id,
            ),
        )

    # ------------------------------------------------------------------
    def _notify_new_comment(
        self,
        user: User,
        preset: Preset,
        comment: Comment,
        replied_to: Comment | None,
    ) -> None:
        kwargs = {"actor_id": user.id, "preset_id": preset.id, "comment_id": comment.id}
        if comment.proposed_parameters is not None:
            self.notifications.notify(preset.owner_id, "proposal", **kwargs)
        elif replied_to is None:
            self.notifications.notify(preset.owner_id, "comment", **kwargs)
        else:
            self.notifications.notify(preset.owner_id, "reply", **kwargs)
            if replied_to.author_id != preset.owner_id:
                self.notifications.notify(replied_to.author_id, "reply", **kwargs)

    def _get(self, comment_id: int) -> Comment:
        comment = self.db.get(Comment, comment_id)
        if comment is None:
            raise CommentNotFoundException()
        return comment

    def _get_in_preset(self, comment_id: int, preset_id: int) -> Comment:
        comment = self._get(comment_id)
        if comment.preset_id != preset_id:
            raise CommentNotFoundException()
        return comment

    def _get_visible(self, user: User | None, comment_id: int) -> Comment:
        comment = self._get(comment_id)
        try:
            self.presets.get_visible(user, comment.preset_id)
        except PresetNotFoundException as exc:
            raise CommentNotFoundException() from exc
        return comment

    def _lock(self, comment_id: int) -> Comment | None:
        return (
            self.db.query(Comment)
            .filter(Comment.id == comment_id)
            .with_for_update()
            .populate_existing()
            .first()
        )

    def _has_replies(self, comment_id: int) -> bool:
        return (
            self.db.query(Comment.id).filter(Comment.parent_id == comment_id).first()
            is not None
        )

    # ------------------------------------------------------------------
    # Sérialisation
    # ------------------------------------------------------------------
    def to_schema(
        self,
        comment: Comment,
        viewer: User | None,
        preset: Preset,
        with_replies: bool = True,
    ) -> CommentSchema:
        deleted = comment.deleted_at is not None
        proposal = None
        if comment.proposed_parameters is not None and not deleted:
            proposal = ProposalSchema(
                parameters=comment.proposed_parameters,
                changes=diff_parameters(preset.parameters, comment.proposed_parameters),
            )

        is_author = viewer is not None and viewer.id == comment.author_id
        can_delete = (
            not deleted
            and viewer is not None
            and (is_author or viewer.id == preset.owner_id or is_moderator(viewer))
        )
        replies = []
        if with_replies and comment.parent_id is None:
            replies = [
                self.to_schema(reply, viewer, preset, with_replies=False)
                for reply in comment.replies
            ]

        return CommentSchema(
            id=comment.id,
            preset_id=comment.preset_id,
            parent_id=comment.parent_id,
            author=None if deleted else PresetService.author_of(comment.author),
            body=None if deleted else comment.body,
            is_deleted=deleted,
            is_edited=comment.edited_at is not None and not deleted,
            created_at=comment.created_at,
            edited_at=None if deleted else comment.edited_at,
            proposal=proposal,
            can_edit=is_author and not deleted,
            can_delete=can_delete,
            replies=replies,
        )
