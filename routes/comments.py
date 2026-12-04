from fastapi import APIRouter, Depends, Response

from routes.dependencies import CurrentUser, DbSession
from schemas.preset import PresetDetailSchema
from schemas.social import CommentSchema, CommentUpdateSchema
from services.comment_service import CommentService
from utils.rate_limit import rate_limit

router = APIRouter()


@router.patch("/{comment_id}", response_model=CommentSchema)
def edit_comment(
    comment_id: int, payload: CommentUpdateSchema, user: CurrentUser, db: DbSession
):
    """Modifier son propre commentaire (marqué « modifié »)."""
    service = CommentService(db)
    comment = service.update(user, comment_id, payload.body)
    return service.to_schema(comment, user, comment.preset)


@router.delete("/{comment_id}", status_code=204)
def delete_comment(comment_id: int, user: CurrentUser, db: DbSession):
    """Auteur, propriétaire du preset, ADMIN ou STAFF. S'il a des réponses,
    il reste affiché « Comment deleted »."""
    CommentService(db).delete(user, comment_id)
    return Response(status_code=204)


@router.post(
    "/{comment_id}/save-version",
    response_model=PresetDetailSchema,
    status_code=201,
    dependencies=[Depends(rate_limit("presets_write_ip"))],
)
def save_version(comment_id: int, user: CurrentUser, db: DbSession):
    """Ajoute la version proposée dans ce commentaire à ma liste (F33) : elle
    devient un preset privé à moi, remix du preset d'origine."""
    service = CommentService(db)
    preset = service.save_version(user, comment_id)
    return service.presets.to_detail(preset, user, in_library=True)
