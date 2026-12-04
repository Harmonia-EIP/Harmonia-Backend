"""Amis, partage, galerie, notes, commentaires, versions, notifications
(F25-F27, F29-F34). Base SQLite en mémoire, comme tests/test_presets.py."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database.connection import get_db
from exceptions.custom_exceptions import (
    AlreadyFriendsException,
    CannotFriendSelfException,
    CannotRateOwnException,
    CommentNotFoundException,
    CommentsDisabledException,
    ErrorCode,
    FriendRequestExistsException,
    FriendRequestNotFoundException,
    InvalidCommentException,
    NoPermissionException,
    NotFriendsException,
    PresetNotFoundException,
    PresetNotPublishedException,
    ShareNotFoundException,
    UserNotFoundException,
)
from exceptions.exception_handlers import register_exception_handlers
from models.preset import LibraryItem, Preset, PresetShare
from models.social import Comment, Notification
from routes.comments import router as comments_router
from routes.friends import router as friends_router
from routes.notifications import router as notifications_router
from routes.presets import router as presets_router
from schemas.social import (
    CommentCreateSchema,
    NotificationPreferencesUpdateSchema,
)
from services.comment_service import CommentService, diff_parameters
from services.friend_service import FriendService
from services.notification_service import (
    MAX_NOTIFICATIONS_PER_USER,
    NotificationService,
)
from services.preset_service import PresetService
from tests.helpers import assert_error
from tests.test_presets import (  # noqa: F401 - fixtures partagées
    PARAMS,
    auth,
    db,
    save,
    users,
)

# =========================
# Helpers
# =========================


def befriend(db, a, b):  # noqa: F811
    service = FriendService(db)
    request, _ = service.send_request(a, b.info.username)
    service.accept(b, request.id)


def publish(db, user, **kw):  # noqa: F811
    preset = save(db, user, **kw)
    return PresetService(db).set_status(user, preset.id, "published")


def notifs(db, user, type_=None):  # noqa: F811
    q = db.query(Notification).filter_by(user_id=user.id)
    if type_:
        q = q.filter_by(type=type_)
    return q.all()


def comment(db, user, preset, body="Nice", **kw):  # noqa: F811
    return CommentService(db).create(
        user, preset.id, CommentCreateSchema(body=body, **kw)
    )


# =========================
# F25 — amis
# =========================


def test_friend_request_accept_flow(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    service = FriendService(db)

    request, target = service.send_request(a, "BOB")  # pseudo insensible à la casse
    assert target.id == b.id
    assert [n.actor_id for n in notifs(db, b, "friend_request")] == [a.id]
    incoming, _ = service.list_requests(b)
    assert [r.id for r in incoming] == [request.id]

    service.accept(b, request.id)

    assert service.are_friends(a.id, b.id)
    assert [f.id for f, _ in service.list_friends(a)] == [b.id]
    assert [f.id for f, _ in service.list_friends(b)] == [a.id]
    assert len(notifs(db, a, "friend_accepted")) == 1
    assert service.list_requests(b) == ([], [])


@pytest.mark.parametrize(
    "username, exc",
    [("ghost", UserNotFoundException), ("alice", CannotFriendSelfException)],
)
def test_friend_request_errors(db, users, username, exc):  # noqa: F811
    with pytest.raises(exc):
        FriendService(db).send_request(users["a"], username)


def test_friend_request_duplicate_and_already_friends(db, users):  # noqa: F811
    a = users["a"]
    service = FriendService(db)
    service.send_request(a, "bob")
    with pytest.raises(FriendRequestExistsException):
        service.send_request(a, "bob")

    befriend(db, a, users["c"])
    with pytest.raises(AlreadyFriendsException):
        service.send_request(a, "carol")


def test_crossed_requests_accept_directly(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    service = FriendService(db)
    service.send_request(a, "bob")

    request, _ = service.send_request(b, "alice")

    assert request is None and service.are_friends(a.id, b.id)


def test_decline_cancel_and_wrong_user(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    service = FriendService(db)
    request, _ = service.send_request(a, "bob")

    with pytest.raises(FriendRequestNotFoundException):
        service.accept(c, request.id)
    with pytest.raises(FriendRequestNotFoundException):
        service.accept(a, request.id)  # l'expéditeur ne peut pas accepter

    service.decline(b, request.id)
    assert not service.are_friends(a.id, b.id)

    request, _ = service.send_request(a, "bob")
    service.cancel(a, request.id)
    assert service.list_requests(b) == ([], [])


def test_remove_friend_drops_shares_both_ways(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    befriend(db, a, b)
    presets = PresetService(db)
    mine = save(db, a)
    presets.share_with(a, mine.id, [b.id])
    presets.add_to_library(b, mine.id)
    theirs = save(db, b)
    presets.share_with(b, theirs.id, [a.id])

    FriendService(db).remove_friend(a, b.id)

    assert not FriendService(db).are_friends(a.id, b.id)
    assert db.query(PresetShare).count() == 0
    assert mine.status == "private" and theirs.status == "private"
    assert db.query(LibraryItem).filter_by(user_id=b.id, preset_id=mine.id).count() == 0
    with pytest.raises(NotFriendsException):
        FriendService(db).remove_friend(a, b.id)


# =========================
# F26 — partage
# =========================


def test_share_private_preset_with_friend(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    befriend(db, a, b)
    presets = PresetService(db)
    preset = save(db, a)

    presets.share_with(a, preset.id, [b.id])

    assert preset.status == "shared"
    items, total = presets.shared_with_me(b, 1, 20)
    assert total == 1 and items[0].id == preset.id
    assert [n.preset_id for n in notifs(db, b, "share")] == [preset.id]
    with pytest.raises(PresetNotFoundException):
        presets.get_visible(c, preset.id)


def test_share_with_non_friend_is_refused(db, users):  # noqa: F811
    preset = save(db, users["a"])
    with pytest.raises(NotFriendsException):
        PresetService(db).share_with(users["a"], preset.id, [users["c"].id])
    assert preset.status == "private"


def test_unshare_removes_access_and_goes_back_private(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    befriend(db, a, b)
    presets = PresetService(db)
    preset = save(db, a)
    presets.share_with(a, preset.id, [b.id])
    presets.add_to_library(b, preset.id)

    presets.unshare(a, preset.id, b.id)

    assert preset.status == "private"
    assert presets.shared_with_me(b, 1, 20)[1] == 0
    assert (
        db.query(LibraryItem).filter_by(user_id=b.id, preset_id=preset.id).count() == 0
    )
    with pytest.raises(ShareNotFoundException):
        presets.unshare(a, preset.id, b.id)


def test_sharing_a_published_preset_keeps_it_published(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    befriend(db, a, b)
    preset = publish(db, a)

    PresetService(db).share_with(a, preset.id, [b.id, b.id])

    assert preset.status == "published"
    assert db.query(PresetShare).filter_by(preset_id=preset.id).count() == 1


# =========================
# F27 — galerie
# =========================


def test_gallery_lists_only_published(db, users):  # noqa: F811
    a = users["a"]
    publish(db, a, name="Public")
    save(db, a, name="Private")

    items, total = PresetService(db).gallery()

    assert total == 1 and [p.name for p in items] == ["Public"]


def test_gallery_filters_search_and_sorts(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    presets = PresetService(db)
    bass = publish(db, a, name="Deep Bass", tags=["bass", "dark"])
    lead = publish(db, a, name="Bright Lead", tags=["lead"])
    pad = publish(
        db,
        a,
        name="50% Pad_x",
        tags=["pad", "dark"],
    )

    presets.rate(b, lead.id, 5)
    presets.rate(c, lead.id, 3)
    presets.rate(b, bass.id, 2)
    presets.add_to_library(b, pad.id)
    presets.add_to_library(c, pad.id)
    presets.add_to_library(b, bass.id)

    def names(**kw):
        return [p.name for p in presets.gallery(**kw)[0]]

    assert names(sort="rating") == ["Bright Lead", "Deep Bass", "50% Pad_x"]
    assert names(sort="popular") == ["50% Pad_x", "Deep Bass", "Bright Lead"]
    assert names(sort="recent") == ["50% Pad_x", "Bright Lead", "Deep Bass"]
    assert names(tags=["dark"]) == ["50% Pad_x", "Deep Bass"]
    assert names(tags=["dark", "bass"]) == ["Deep Bass"]  # tous les tags requis
    assert names(search="bass") == ["Deep Bass"]  # insensible à la casse
    assert names(search="50%") == ["50% Pad_x"]  # % littéral
    assert names(search="P_d") == []  # _ littéral (sinon "Pad" correspondrait)
    assert names(search="nothing") == []


# =========================
# F29 — notes
# =========================


def test_rating_average_update_and_once_per_account(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    presets = PresetService(db)
    preset = publish(db, a)

    presets.rate(b, preset.id, 4)
    presets.rate(c, preset.id, 5)
    assert (preset.rating_avg, preset.rating_count) == (4.5, 2)

    presets.rate(b, preset.id, 2)  # remplace sa note
    assert (preset.rating_avg, preset.rating_count) == (3.5, 2)
    assert presets.my_rating(b, preset.id) == 2
    assert len(notifs(db, a, "rating")) == 2  # pas de notif au changement

    presets.unrate(c, preset.id)
    assert (preset.rating_avg, preset.rating_count) == (2.0, 1)
    presets.unrate(b, preset.id)
    assert (preset.rating_avg, preset.rating_count) == (None, 0)


def test_cannot_rate_own_or_unpublished(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    befriend(db, a, b)
    presets = PresetService(db)
    published = publish(db, a)
    shared = save(db, a)
    presets.share_with(a, shared.id, [b.id])

    with pytest.raises(CannotRateOwnException):
        presets.rate(a, published.id, 5)
    with pytest.raises(PresetNotPublishedException):
        presets.rate(b, shared.id, 5)


# =========================
# F30 / F31 — commentaires et réponses
# =========================


def test_comment_edit_and_delete(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    service = CommentService(db)
    preset = publish(db, a)
    c1 = comment(db, b, preset, "First")
    assert [n.comment_id for n in notifs(db, a, "comment")] == [c1.id]

    service.update(b, c1.id, "First (edited)")
    data = service.to_schema(c1, b, preset)
    assert data.body == "First (edited)" and data.is_edited and data.can_edit

    with pytest.raises(NoPermissionException):
        service.update(a, c1.id, "hack")  # même le propriétaire ne modifie pas

    service.delete(b, c1.id)
    assert db.get(Comment, c1.id) is None


def test_preset_owner_and_moderator_can_delete_others_comments(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    service = CommentService(db)
    preset = publish(db, a)
    c1, c2 = comment(db, b, preset), comment(db, b, preset)

    with pytest.raises(NoPermissionException):
        service.delete(c, c1.id)
    service.delete(a, c1.id)  # auteur du preset
    service.delete(users["staff"], c2.id)  # modération
    assert db.query(Comment).count() == 0


def test_comments_disabled_on_private_and_hidden_from_strangers(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    befriend(db, a, b)
    private = save(db, a)
    with pytest.raises(CommentsDisabledException):
        comment(db, a, private)

    shared = save(db, a)
    PresetService(db).share_with(a, shared.id, [b.id])
    comment(db, b, shared)  # un ami avec qui c'est partagé peut commenter
    with pytest.raises(PresetNotFoundException):
        comment(db, c, shared)
    with pytest.raises(PresetNotFoundException):
        CommentService(db).list_for_preset(None, shared.id, 1, 20)


def test_replies_stay_one_level_and_notify(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    service = CommentService(db)
    preset = publish(db, a)
    root = comment(db, b, preset, "Root")
    r1 = comment(db, c, preset, "Reply 1", parent_id=root.id)
    r2 = comment(db, a, preset, "Reply to reply", parent_id=r1.id)

    assert r1.parent_id == root.id and r2.parent_id == root.id  # même fil
    _, roots, total = service.list_for_preset(None, preset.id, 1, 20)
    assert total == 1
    data = service.to_schema(roots[0], None, preset)
    assert [r.body for r in data.replies] == ["Reply 1", "Reply to reply"]

    # r1 : propriétaire du preset (a) + auteur du commentaire (b)
    assert {n.comment_id for n in notifs(db, b, "reply")} == {r1.id}
    # r2 écrit par a : pas de notif pour lui-même, mais c (auteur de r1) oui
    assert {n.comment_id for n in notifs(db, c, "reply")} == {r2.id}
    assert {n.comment_id for n in notifs(db, a, "reply")} == {r1.id}


def test_deleting_comment_with_replies_keeps_thread(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    service = CommentService(db)
    preset = publish(db, a)
    root = comment(db, b, preset, "Root")
    reply = comment(db, c, preset, "Reply", parent_id=root.id)

    service.delete(b, root.id)

    data = service.to_schema(db.get(Comment, root.id), c, preset)
    assert data.is_deleted and data.body is None and data.author is None
    assert [r.body for r in data.replies] == ["Reply"]
    with pytest.raises(InvalidCommentException):
        comment(db, c, preset, "late", parent_id=root.id)

    service.delete(c, reply.id)  # dernière réponse : le fil disparaît
    assert db.query(Comment).count() == 0


@pytest.mark.parametrize(
    "data",
    [
        {"body": ""},
        {"body": "   "},
        {"body": "x" * 2001},
        {
            "body": "ok",
            "parent_id": 1,
            "proposal": {"parameters": PARAMS},
        },
    ],
)
def test_comment_schema_rejects(data):
    with pytest.raises(ValueError):
        CommentCreateSchema(**data)


def test_reply_to_comment_of_other_preset_is_404(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    p1, p2 = publish(db, a, name="P1"), publish(db, a, name="P2")
    c1 = comment(db, b, p1)
    with pytest.raises(CommentNotFoundException):
        comment(db, b, p2, parent_id=c1.id)


# =========================
# F32 / F33 — propositions et versions
# =========================


def test_diff_lists_exactly_changed_parameters():
    old = {"cutoff": 0.2, "reso": 0.5, "gain": 0.8}
    new = {"cutoff": 0.2, "reso": 0.7, "drive": 0.1}
    changes = [(c.name, c.old, c.new) for c in diff_parameters(old, new)]
    assert changes == [("drive", None, 0.1), ("gain", 0.8, None), ("reso", 0.5, 0.7)]


def test_proposal_versions_and_save_version(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    service = CommentService(db)
    preset = publish(db, a, tags=["pad"])
    proposed = {**PARAMS, "reverb_mix": 0.2}
    prop = comment(
        db,
        b,
        preset,
        "Less reverb",
        proposal={"parameters": proposed},
    )
    comment(db, c, preset, "Just a comment")

    assert [n.comment_id for n in notifs(db, a, "proposal")] == [prop.id]

    _, versions = service.versions(None, preset.id)
    assert [v.id for v in versions] == [prop.id]
    data = service.to_schema(versions[0], None, preset, with_replies=False)
    assert [(x.name, x.old, x.new) for x in data.proposal.changes] == [
        ("reverb_mix", 0.57, 0.2)
    ]

    saved = service.save_version(c, prop.id)
    assert saved.owner_id == c.id and saved.status == "private"
    assert saved.parameters == proposed
    assert saved.is_remix and saved.remixed_from_id == preset.id
    assert saved.name.endswith("(v. bob)")
    assert [t.slug for t in saved.tags] == ["pad"]

    with pytest.raises(InvalidCommentException):
        service.save_version(c, db.query(Comment).filter_by(author_id=c.id).one().id)


# =========================
# F34 — notifications
# =========================


def test_notification_preferences_disable_a_type(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    service = NotificationService(db)
    service.update_preferences(a, NotificationPreferencesUpdateSchema(comment=False))
    preset = publish(db, a)

    comment(db, b, preset)
    PresetService(db).rate(b, preset.id, 5)

    assert notifs(db, a, "comment") == []
    assert len(notifs(db, a, "rating")) == 1
    prefs = service.get_preferences(a)
    assert prefs.comment is False and prefs.rating is True


def test_notifications_read_flow(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    service = NotificationService(db)
    preset = publish(db, a)
    comment(db, b, preset)
    comment(db, b, preset)

    assert service.unread_count(a) == 2
    first = service.list_for_user(a, 1, 20)[0][0]
    service.mark_read(a, first.id)
    assert service.unread_count(a) == 1
    assert service.list_for_user(a, 1, 20, unread_only=True)[1] == 1

    service.mark_all_read(a)
    assert service.unread_count(a) == 0


def test_no_notification_for_own_actions_and_purge(db, users):  # noqa: F811
    a = users["a"]
    service = NotificationService(db)
    assert service.notify(a.id, "comment", actor_id=a.id) is None

    for _ in range(MAX_NOTIFICATIONS_PER_USER + 5):
        service.notify(a.id, "friend_request", actor_id=users["b"].id)
    db.commit()
    assert len(notifs(db, a)) == MAX_NOTIFICATIONS_PER_USER


# =========================
# Routes HTTP
# =========================


@pytest.fixture()
def client(db):  # noqa: F811
    app = FastAPI()
    app.include_router(presets_router, prefix="/presets")
    app.include_router(friends_router, prefix="/friends")
    app.include_router(comments_router, prefix="/comments")
    app.include_router(notifications_router, prefix="/notifications")
    app.dependency_overrides[get_db] = lambda: db
    register_exception_handlers(app)
    return TestClient(app)


def test_http_friends_share_and_shared_with_me(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    res = client.post("/friends/requests", json={"username": "bob"}, headers=auth(a))
    assert res.status_code == 201 and res.json()["status"] == "pending"
    request_id = res.json()["request"]["id"]

    again = client.post("/friends/requests", json={"username": "bob"}, headers=auth(a))
    assert_error(again, 409, ErrorCode.FRIEND_REQUEST_EXISTS)
    self_req = client.post(
        "/friends/requests", json={"username": "alice"}, headers=auth(a)
    )
    assert_error(self_req, 400, ErrorCode.CANNOT_FRIEND_SELF)

    res = client.post(f"/friends/requests/{request_id}/accept", headers=auth(b))
    assert res.status_code == 200 and res.json()["username"] == "alice"
    assert [f["username"] for f in client.get("/friends", headers=auth(a)).json()] == [
        "bob"
    ]

    preset = save(db, a)
    res = client.post(
        f"/presets/{preset.id}/shares", json={"user_ids": [b.id]}, headers=auth(a)
    )
    assert res.status_code == 200 and res.json()["status"] == "shared"
    shared = client.get("/presets/shared-with-me", headers=auth(b)).json()
    assert [p["id"] for p in shared["items"]] == [preset.id]

    unread = client.get("/notifications/unread-count", headers=auth(b)).json()
    assert unread["unread_count"] == 2  # demande d'ami + partage


def test_http_gallery_and_comments_are_public_read(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    preset = publish(db, a, tags=["bass"])
    comment(db, b, preset, "Hello")

    gallery = client.get("/presets/gallery?sort=rating&tags=bass").json()
    assert (
        gallery["total"] == 1 and gallery["items"][0]["author"]["username"] == "alice"
    )
    assert client.get("/presets/gallery?q=zzz").json()["items"] == []

    comments = client.get(f"/presets/{preset.id}/comments").json()
    assert comments["items"][0]["body"] == "Hello"
    assert comments["items"][0]["can_delete"] is False

    res = client.post(f"/presets/{preset.id}/comments", json={"body": "x"})
    assert_error(res, 401, ErrorCode.TOKEN_MISSING)
    res = client.post(
        f"/presets/{preset.id}/comments", json={"body": "  "}, headers=auth(b)
    )
    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)


def test_http_rating_and_versions(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    preset = publish(db, a)

    res = client.put(f"/presets/{preset.id}/rating", json={"stars": 4}, headers=auth(b))
    assert res.json() == {"my_rating": 4, "rating_avg": 4.0, "rating_count": 1}
    own = client.put(f"/presets/{preset.id}/rating", json={"stars": 5}, headers=auth(a))
    assert_error(own, 403, ErrorCode.CANNOT_RATE_OWN)
    bad = client.put(f"/presets/{preset.id}/rating", json={"stars": 6}, headers=auth(b))
    assert_error(bad, 422, ErrorCode.VALIDATION_ERROR)

    detail = client.get(f"/presets/{preset.id}", headers=auth(b)).json()
    assert detail["my_rating"] == 4 and detail["rating_avg"] == 4.0

    res = client.post(
        f"/presets/{preset.id}/comments",
        json={
            "body": "Try this",
            "proposal": {
                "parameters": {**PARAMS, "filter_cutoff": 0.5},
            },
        },
        headers=auth(b),
    )
    assert res.status_code == 201, res.text
    comment_id = res.json()["id"]
    versions = client.get(f"/presets/{preset.id}/versions").json()
    assert versions[0]["proposal"]["changes"] == [
        {"name": "filter_cutoff", "old": 0.24, "new": 0.5}
    ]

    res = client.post(f"/comments/{comment_id}/save-version", headers=auth(a))
    assert res.status_code == 201 and res.json()["in_library"] is True


def test_http_notifications_and_preferences(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    preset = publish(db, a)
    comment(db, b, preset)

    page = client.get("/notifications", headers=auth(a)).json()
    assert page["unread_count"] == 1
    item = page["items"][0]
    assert item["type"] == "comment" and item["actor"]["username"] == "bob"
    assert item["preset"]["id"] == preset.id and item["comment_id"] is not None

    res = client.post(f"/notifications/{item['id']}/read", headers=auth(a))
    assert res.json()["is_read"] is True
    other = client.post(f"/notifications/{item['id']}/read", headers=auth(b))
    assert_error(other, 404, ErrorCode.NOTIFICATION_NOT_FOUND)

    res = client.put(
        "/notifications/preferences", json={"rating": False}, headers=auth(a)
    )
    assert res.json()["rating"] is False and res.json()["comment"] is True
    empty = client.put("/notifications/preferences", json={}, headers=auth(a))
    assert_error(empty, 422, ErrorCode.VALIDATION_ERROR)


def test_http_delete_preset_cascades_comments_and_notifications(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    preset = publish(db, a)
    comment(db, b, preset)
    PresetService(db).rate(b, preset.id, 3)

    assert client.delete(f"/presets/{preset.id}", headers=auth(a)).status_code == 204
    db.expire_all()

    assert db.query(Comment).count() == 0
    assert db.query(Notification).count() == 0
    assert db.query(Preset).count() == 0
