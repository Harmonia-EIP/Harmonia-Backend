from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from routes.dependencies import CurrentUser, DbSession, OptionalUser
from schemas.preset import (
    PresetCreateSchema,
    PresetDetailSchema,
    PresetPageSchema,
    PresetStatusSchema,
    PresetUpdateSchema,
    TagSchema,
)
from schemas.social import (
    CommentCreateSchema,
    CommentPageSchema,
    CommentSchema,
    RatingCreateSchema,
    RatingResultSchema,
    ShareCreateSchema,
    ShareSchema,
)
from services.comment_service import CommentService
from services.preset_service import PresetService
from utils.rate_limit import rate_limit

router = APIRouter()


@router.get("/tags", response_model=list[TagSchema])
def list_tags(db: DbSession):
    """Liste fixe des filtres à cocher (bass, lead, pad...)."""
    return PresetService(db).list_tags()


@router.post(
    "",
    response_model=PresetDetailSchema,
    status_code=201,
    dependencies=[Depends(rate_limit("presets_write_ip"))],
)
def save_preset(payload: PresetCreateSchema, user: CurrentUser, db: DbSession):
    """Bouton « Save » du plugin (F22) : crée un preset Private et l'ajoute à
    la liste commune. 409 LIBRARY_FULL si la liste est pleine (rien n'est créé)."""
    service = PresetService(db)
    preset = service.create(user, payload)
    return service.to_detail(preset, user, in_library=True)


@router.get("/mine", response_model=PresetPageSchema)
def my_presets(
    user: CurrentUser,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """« Mes presets » sur le web : tous mes presets, quel que soit leur statut."""
    service = PresetService(db)
    items, total = service.list_owned(user, page, page_size)
    return PresetPageSchema(
        items=[service.to_summary(p, user) for p in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/gallery", response_model=PresetPageSchema)
def gallery(
    db: DbSession,
    viewer: OptionalUser,
    sort: Literal["recent", "rating", "popular"] = "recent",
    tags: Annotated[list[str], Query(max_length=5)] = [],  # noqa: B006
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """Galerie publique (F27), accessible sans compte : presets publiés,
    triés (recent / rating / popular), filtrés par tags (tous requis) et par
    badge, recherche par nom. `items` vide = « No preset found »."""
    service = PresetService(db)
    items, total = service.gallery(sort, tags, q, page, page_size)
    return PresetPageSchema(
        items=[service.to_summary(p, viewer) for p in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/shared-with-me", response_model=PresetPageSchema)
def shared_with_me(
    user: CurrentUser,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """Onglet « Shared with me » (F26)."""
    service = PresetService(db)
    items, total = service.shared_with_me(user, page, page_size)
    return PresetPageSchema(
        items=[service.to_summary(p, user) for p in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{preset_id}", response_model=PresetDetailSchema)
def get_preset(preset_id: int, user: OptionalUser, db: DbSession):
    """Détail d'un preset. Accessible sans compte s'il est publié ; 404 s'il
    n'existe pas ou n'est pas accessible (aucune donnée renvoyée)."""
    service = PresetService(db)
    return service.to_detail(service.get_visible(user, preset_id), user)


@router.patch("/{preset_id}", response_model=PresetDetailSchema)
def update_preset(
    preset_id: int, payload: PresetUpdateSchema, user: CurrentUser, db: DbSession
):
    """Nom, description, tags. Les paramètres sont figés."""
    service = PresetService(db)
    return service.to_detail(service.update(user, preset_id, payload), user)


@router.put("/{preset_id}/status", response_model=PresetDetailSchema)
def set_preset_status(
    preset_id: int, payload: PresetStatusSchema, user: CurrentUser, db: DbSession
):
    """Private / Shared / Published (F24), propriétaire uniquement."""
    service = PresetService(db)
    return service.to_detail(service.set_status(user, preset_id, payload.status), user)


@router.post("/{preset_id}/unpublish", response_model=PresetDetailSchema)
def unpublish_preset(preset_id: int, user: CurrentUser, db: DbSession):
    """Propriétaire, ADMIN ou STAFF. Repasse en Shared s'il reste des amis
    choisis, sinon en Private."""
    service = PresetService(db)
    return service.to_detail(service.unpublish(user, preset_id), user)


@router.delete("/{preset_id}", status_code=204)
def delete_preset(preset_id: int, user: CurrentUser, db: DbSession):
    """Propriétaire, ADMIN ou STAFF. Supprimé partout (la confirmation est
    demandée côté web)."""
    PresetService(db).delete(user, preset_id)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Partage avec des amis (F26)
# ---------------------------------------------------------------------------
@router.get("/{preset_id}/shares", response_model=list[ShareSchema])
def list_shares(preset_id: int, user: CurrentUser, db: DbSession):
    """Amis avec qui le preset est partagé (propriétaire uniquement)."""
    service = PresetService(db)
    return [
        ShareSchema(**service.author_of(u).model_dump(), shared_at=shared_at)
        for u, shared_at in service.list_shares(user, preset_id)
    ]


@router.post("/{preset_id}/shares", response_model=PresetDetailSchema)
def share_preset(
    preset_id: int, payload: ShareCreateSchema, user: CurrentUser, db: DbSession
):
    """Partage avec des amis (400 NOT_FRIENDS sinon). Un preset Private
    passe en Shared."""
    service = PresetService(db)
    preset = service.share_with(user, preset_id, payload.user_ids)
    return service.to_detail(preset, user)


@router.delete("/{preset_id}/shares/{user_id}", response_model=PresetDetailSchema)
def unshare_preset(preset_id: int, user_id: int, user: CurrentUser, db: DbSession):
    """Arrête le partage avec cet ami : le preset disparaît pour lui. Plus
    partagé avec personne, un preset Shared repasse en Private."""
    service = PresetService(db)
    return service.to_detail(service.unshare(user, preset_id, user_id), user)


# ---------------------------------------------------------------------------
# Notes (F29)
# ---------------------------------------------------------------------------
@router.put("/{preset_id}/rating", response_model=RatingResultSchema)
def rate_preset(
    preset_id: int, payload: RatingCreateSchema, user: CurrentUser, db: DbSession
):
    """Note de 1 à 5 sur le preset publié d'un autre ; remplace ma note."""
    preset = PresetService(db).rate(user, preset_id, payload.stars)
    return RatingResultSchema(
        my_rating=payload.stars,
        rating_avg=preset.rating_avg,
        rating_count=preset.rating_count,
    )


@router.delete("/{preset_id}/rating", response_model=RatingResultSchema)
def unrate_preset(preset_id: int, user: CurrentUser, db: DbSession):
    preset = PresetService(db).unrate(user, preset_id)
    return RatingResultSchema(
        my_rating=None, rating_avg=preset.rating_avg, rating_count=preset.rating_count
    )


# ---------------------------------------------------------------------------
# Commentaires et versions (F30-F33)
# ---------------------------------------------------------------------------
@router.get("/{preset_id}/comments", response_model=CommentPageSchema)
def list_comments(
    preset_id: int,
    viewer: OptionalUser,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """Commentaires (plus récents d'abord) avec leurs réponses."""
    service = CommentService(db)
    preset, roots, total = service.list_for_preset(viewer, preset_id, page, page_size)
    return CommentPageSchema(
        items=[service.to_schema(c, viewer, preset) for c in roots],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/{preset_id}/comments",
    response_model=CommentSchema,
    status_code=201,
    dependencies=[Depends(rate_limit("comments_ip"))],
)
def post_comment(
    preset_id: int, payload: CommentCreateSchema, user: CurrentUser, db: DbSession
):
    """Commentaire, réponse (`parent_id`) ou proposition de modification
    (`proposal`, commentaire racine uniquement)."""
    service = CommentService(db)
    comment = service.create(user, preset_id, payload)
    return service.to_schema(comment, user, comment.preset)


@router.get("/{preset_id}/versions", response_model=list[CommentSchema])
def list_versions(preset_id: int, viewer: OptionalUser, db: DbSession):
    """Onglet Versions (F33) : commentaires avec un preset proposé, chacun
    avec la liste des paramètres modifiés."""
    service = CommentService(db)
    preset, items = service.versions(viewer, preset_id)
    return [service.to_schema(c, viewer, preset, with_replies=False) for c in items]
