from fastapi import APIRouter, Depends, Response

from routes.dependencies import CurrentUser, DbSession
from schemas.social import (
    FriendRequestCreateSchema,
    FriendRequestResultSchema,
    FriendRequestsSchema,
    FriendSchema,
)
from services.friend_service import FriendService
from utils.rate_limit import rate_limit

router = APIRouter()


@router.get("", response_model=list[FriendSchema])
def list_friends(user: CurrentUser, db: DbSession):
    service = FriendService(db)
    return [service.to_friend(f, since) for f, since in service.list_friends(user)]


@router.get("/requests", response_model=FriendRequestsSchema)
def list_requests(user: CurrentUser, db: DbSession):
    """Demandes reçues (à accepter / refuser) et envoyées (annulables)."""
    service = FriendService(db)
    incoming, outgoing = service.list_requests(user)
    return FriendRequestsSchema(
        incoming=[service.to_request(r, user) for r in incoming],
        outgoing=[service.to_request(r, user) for r in outgoing],
    )


@router.post(
    "/requests",
    response_model=FriendRequestResultSchema,
    status_code=201,
    dependencies=[Depends(rate_limit("friends_ip"))],
)
def send_request(payload: FriendRequestCreateSchema, user: CurrentUser, db: DbSession):
    """Demande d'ami par pseudo. Si cette personne m'avait déjà envoyé une
    demande, on devient amis directement (status "accepted")."""
    service = FriendService(db)
    request, target = service.send_request(user, payload.username)
    if request is None:
        since = next(s for f, s in service.list_friends(user) if f.id == target.id)
        return FriendRequestResultSchema(
            status="accepted", friend=service.to_friend(target, since)
        )
    return FriendRequestResultSchema(
        status="pending", request=service.to_request(request, user)
    )


@router.post("/requests/{request_id}/accept", response_model=FriendSchema)
def accept_request(request_id: int, user: CurrentUser, db: DbSession):
    service = FriendService(db)
    friend = service.accept(user, request_id)
    since = next(s for f, s in service.list_friends(user) if f.id == friend.id)
    return service.to_friend(friend, since)


@router.post("/requests/{request_id}/decline", status_code=204)
def decline_request(request_id: int, user: CurrentUser, db: DbSession):
    FriendService(db).decline(user, request_id)
    return Response(status_code=204)


@router.delete("/requests/{request_id}", status_code=204)
def cancel_request(request_id: int, user: CurrentUser, db: DbSession):
    """Annule une demande que j'ai envoyée."""
    FriendService(db).cancel(user, request_id)
    return Response(status_code=204)


@router.delete("/{friend_id}", status_code=204)
def remove_friend(friend_id: int, user: CurrentUser, db: DbSession):
    """Retire un ami (des deux côtés) et supprime les partages entre vous."""
    FriendService(db).remove_friend(user, friend_id)
    return Response(status_code=204)
