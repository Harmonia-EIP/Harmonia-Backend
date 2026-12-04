from typing import Annotated

from fastapi import APIRouter, Query, Response

from routes.dependencies import CurrentUser, DbSession
from schemas.social import (
    NotificationPageSchema,
    NotificationPreferencesSchema,
    NotificationPreferencesUpdateSchema,
    NotificationSchema,
    UnreadCountSchema,
)
from services.notification_service import NotificationService

router = APIRouter()


@router.get("", response_model=NotificationPageSchema)
def list_notifications(
    user: CurrentUser,
    db: DbSession,
    unread_only: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """Contenu de la cloche, plus récentes d'abord."""
    service = NotificationService(db)
    items, total = service.list_for_user(user, page, page_size, unread_only)
    return NotificationPageSchema(
        items=[service.to_schema(n) for n in items],
        total=total,
        unread_count=service.unread_count(user),
        page=page,
        page_size=page_size,
    )


@router.get("/unread-count", response_model=UnreadCountSchema)
def unread_count(user: CurrentUser, db: DbSession):
    """Pastille de la cloche (à interroger régulièrement par le site)."""
    return UnreadCountSchema(unread_count=NotificationService(db).unread_count(user))


@router.post("/{notification_id}/read", response_model=NotificationSchema)
def mark_read(notification_id: int, user: CurrentUser, db: DbSession):
    service = NotificationService(db)
    return service.to_schema(service.mark_read(user, notification_id))


@router.post("/read-all", status_code=204)
def mark_all_read(user: CurrentUser, db: DbSession):
    NotificationService(db).mark_all_read(user)
    return Response(status_code=204)


@router.get("/preferences", response_model=NotificationPreferencesSchema)
def get_preferences(user: CurrentUser, db: DbSession):
    return NotificationService(db).get_preferences(user)


@router.put("/preferences", response_model=NotificationPreferencesSchema)
def update_preferences(
    payload: NotificationPreferencesUpdateSchema, user: CurrentUser, db: DbSession
):
    """Active / désactive des types (seuls les champs envoyés changent)."""
    return NotificationService(db).update_preferences(user, payload)
