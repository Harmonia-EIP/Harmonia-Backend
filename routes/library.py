from fastapi import APIRouter, Depends, Response

from routes.dependencies import CurrentUser, DbSession
from schemas.preset import LibraryAddSchema, LibraryItemSchema, LibrarySchema
from services.preset_service import PresetService
from utils.rate_limit import rate_limit

router = APIRouter()


@router.get("", response_model=LibrarySchema)
def get_library(user: CurrentUser, db: DbSession):
    """Liste commune web / plugin (F28) : mes presets sauvegardés et ceux des
    autres que j'ai ajoutés, avec leurs paramètres (chargeables dans le plugin)."""
    service = PresetService(db)
    items = service.list_library(user)
    return LibrarySchema(
        count=len(items),
        items=[
            LibraryItemSchema(
                added_at=item.added_at,
                preset=service.to_detail(item.preset, user, in_library=True),
            )
            for item in items
        ],
    )


@router.post(
    "",
    response_model=LibraryItemSchema,
    status_code=201,
    dependencies=[Depends(rate_limit("presets_write_ip"))],
)
def add_to_library(payload: LibraryAddSchema, user: CurrentUser, db: DbSession):
    """Ajoute un preset accessible (le mien, partagé avec moi, ou publié).
    409 LIBRARY_FULL au-delà de la limite, 409 ALREADY_IN_LIBRARY si déjà présent."""
    service = PresetService(db)
    item = service.add_to_library(user, payload.preset_id)
    return LibraryItemSchema(
        added_at=item.added_at,
        preset=service.to_detail(item.preset, user, in_library=True),
    )


@router.delete("/{preset_id}", status_code=204)
def remove_from_library(preset_id: int, user: CurrentUser, db: DbSession):
    """Retire de la liste (mes propres presets restent dans « Mes presets »)."""
    PresetService(db).remove_from_library(user, preset_id)
    return Response(status_code=204)
