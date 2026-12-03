"""Cas limites et erreurs de la partie communautaire et de l'IA, non couverts
par test_presets.py / test_community.py (base SQLite en mémoire)."""

from unittest.mock import MagicMock, patch

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database.connection import get_db
from exceptions.custom_exceptions import (
    AiBadStatusException,
    AiInvalidJsonException,
    AiInvalidResponseException,
    AiNetworkException,
    CommentNotFoundException,
    ErrorCode,
    FriendRequestNotFoundException,
    InvalidCommentException,
    NoPermissionException,
    PresetNotFoundException,
)
from exceptions.exception_handlers import register_exception_handlers
from models.preset import PresetShare
from routes.comments import router as comments_router
from routes.friends import router as friends_router
from routes.library import router as library_router
from routes.notifications import router as notifications_router
from routes.presets import router as presets_router
from schemas.preset import MAX_PARAMETERS, PresetCreateSchema, PresetUpdateSchema
from services.ai_service import AiService
from services.comment_service import CommentService
from services.friend_service import FriendService
from services.notification_service import NotificationService
from services.preset_service import PresetService
from tests.helpers import assert_error
from tests.test_community import befriend, comment, publish
from tests.test_presets import (  # noqa: F401 - fixtures partagées
    PARAMS,
    auth,
    db,
    save,
    users,
)
from utils.rate_limit import RateLimiter

# =========================
# Schémas presets
# =========================


def test_create_schema_empty_description_becomes_none():
    data = PresetCreateSchema(name="ok", parameters=PARAMS, description="   ")
    assert data.description is None


@pytest.mark.parametrize(
    "parameters",
    [
        {f"p{i}": 0.1 for i in range(MAX_PARAMETERS + 1)},
        {"": 0.1},
        {"x" * 101: 0.1},
    ],
)
def test_create_schema_rejects_bad_parameters(parameters):
    with pytest.raises(ValueError):
        PresetCreateSchema(name="ok", parameters=parameters)


@pytest.mark.parametrize("data", [{}, {"name": None}, {"tags": None}])
def test_update_schema_rejects(data):
    with pytest.raises(ValueError):
        PresetUpdateSchema(**data)


def test_update_schema_can_clear_description():
    data = PresetUpdateSchema(description="")
    assert data.description is None and "description" in data.model_fields_set


# =========================
# Presets : modération et erreurs
# =========================


def test_unpublish_and_delete_of_invisible_preset_is_404(db, users):  # noqa: F811
    private = save(db, users["a"])
    service = PresetService(db)
    with pytest.raises(PresetNotFoundException):
        service.unpublish(users["b"], private.id)
    with pytest.raises(PresetNotFoundException):
        service.delete(users["b"], private.id)
    with pytest.raises(PresetNotFoundException):
        service.unpublish(users["b"], 9999)


def test_non_owner_cannot_unpublish_visible_preset(db, users):  # noqa: F811
    preset = publish(db, users["a"])
    with pytest.raises(NoPermissionException):
        PresetService(db).unpublish(users["b"], preset.id)
    assert preset.status == "published"


def test_unpublish_non_published_preset_is_a_noop(db, users):  # noqa: F811
    preset = save(db, users["a"])
    PresetService(db).unpublish(users["a"], preset.id)
    assert preset.status == "private"


def test_unshare_of_published_preset_removes_only_that_friend(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    befriend(db, a, b)
    befriend(db, a, c)
    service = PresetService(db)
    preset = publish(db, a)
    service.share_with(a, preset.id, [b.id, c.id])

    service.unshare(a, preset.id, b.id)

    assert preset.status == "published"  # reste publié
    assert [u.id for u, _ in service.list_shares(a, preset.id)] == [c.id]


def test_list_shares_owner_only(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    befriend(db, a, b)
    service = PresetService(db)
    preset = save(db, a)
    service.share_with(a, preset.id, [b.id])

    assert [u.id for u, _ in service.list_shares(a, preset.id)] == [b.id]
    with pytest.raises(NoPermissionException):
        service.list_shares(b, preset.id)


def test_share_again_with_same_friend_does_not_duplicate(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    befriend(db, a, b)
    service = PresetService(db)
    preset = save(db, a)
    service.share_with(a, preset.id, [b.id])
    service.share_with(a, preset.id, [b.id])

    assert db.query(PresetShare).filter_by(preset_id=preset.id).count() == 1
    notifications = NotificationService(db).list_for_user(b, 1, 50)[0]
    assert [n.type for n in notifications].count("share") == 1


def test_unrate_without_rating_is_a_noop(db, users):  # noqa: F811
    preset = publish(db, users["a"])
    PresetService(db).unrate(users["b"], preset.id)
    assert preset.rating_count == 0


# =========================
# Amis : erreurs
# =========================


def test_friend_request_unknown_id_and_wrong_owner(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    service = FriendService(db)
    with pytest.raises(FriendRequestNotFoundException):
        service.accept(a, 9999)
    request, _ = service.send_request(a, "bob")
    with pytest.raises(FriendRequestNotFoundException):
        service.decline(a, request.id)  # seul le destinataire refuse
    with pytest.raises(FriendRequestNotFoundException):
        service.cancel(b, request.id)  # seul l'expéditeur annule


def test_friends_list_empty(db, users):  # noqa: F811
    assert FriendService(db).list_friends(users["a"]) == []


def test_inactive_user_cannot_be_invited(db, users):  # noqa: F811
    from exceptions.custom_exceptions import UserNotFoundException

    users["b"].is_active = False
    db.commit()
    with pytest.raises(UserNotFoundException):
        FriendService(db).send_request(users["a"], "bob")


# =========================
# Commentaires : erreurs
# =========================


def test_cannot_edit_deleted_comment_or_delete_twice(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    service = CommentService(db)
    preset = publish(db, a)
    root = comment(db, b, preset)
    comment(db, c, preset, parent_id=root.id)
    service.delete(b, root.id)  # suppression douce (il a une réponse)

    with pytest.raises(InvalidCommentException):
        service.update(b, root.id, "back")
    with pytest.raises(CommentNotFoundException):
        service.delete(b, root.id)


def test_comment_of_invisible_preset_is_404(db, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]
    service = CommentService(db)
    preset = publish(db, a)
    c1 = comment(db, b, preset)
    PresetService(db).set_status(a, preset.id, "private")

    with pytest.raises(CommentNotFoundException):
        service.delete(c, c1.id)
    with pytest.raises(CommentNotFoundException):
        service.update(b, c1.id, "edit")  # b ne voit plus le preset
    with pytest.raises(CommentNotFoundException):
        service.update(b, 9999, "edit")


def test_owner_still_reads_comments_after_going_private(db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    preset = publish(db, a)
    comment(db, b, preset, "kept")
    PresetService(db).set_status(a, preset.id, "private")

    _, roots, total = CommentService(db).list_for_preset(a, preset.id, 1, 20)
    assert total == 1 and roots[0].body == "kept"


# =========================
# Notifications : erreurs
# =========================


def test_notify_unknown_type_is_a_programming_error(db, users):  # noqa: F811
    with pytest.raises(ValueError):
        NotificationService(db).notify(users["a"].id, "nope", actor_id=users["b"].id)


def test_default_preferences_are_all_enabled(db, users):  # noqa: F811
    prefs = NotificationService(db).get_preferences(users["a"])
    assert all(prefs.model_dump().values())


def test_notification_without_actor_or_preset(db, users):  # noqa: F811
    service = NotificationService(db)
    notification = service.notify(users["a"].id, "friend_request")
    db.commit()
    data = service.to_schema(notification)
    assert data.actor is None and data.preset is None and data.is_read is False


# =========================
# Limitation de débit
# =========================


def test_rate_limiter_disabled_by_env(monkeypatch):
    monkeypatch.setattr("utils.rate_limit.RATE_LIMIT_ENABLED", False)
    limiter = RateLimiter()
    for _ in range(5):
        limiter.hit("k", limit=1, window=60)


def test_rate_limiter_sweeps_stale_keys(monkeypatch):
    monkeypatch.setattr("utils.rate_limit._SWEEP_EVERY", 3)
    limiter = RateLimiter()
    with patch("utils.rate_limit.time.monotonic", return_value=0.0):
        limiter.hit("old", limit=5, window=60)
    with patch("utils.rate_limit.time.monotonic", return_value=100_000.0):
        limiter.hit("new", limit=5, window=60)
        limiter.hit("new", limit=5, window=60)  # 3e appel : nettoyage
    assert "old" not in limiter._hits and "new" in limiter._hits


# =========================
# IA : liste des modèles et erreurs du GET
# =========================


@pytest.fixture()
def ai(monkeypatch):
    monkeypatch.setattr("services.ai_service.AI_URL", "http://ai.local")
    return AiService(MagicMock())


def fake_response(ok=True, status=200, json_data=None, json_error=False):
    response = MagicMock(ok=ok, status_code=status)
    if json_error:
        response.json.side_effect = ValueError("not json")
    else:
        response.json.return_value = json_data
    return response


@patch("services.ai_service.requests.get")
def test_list_models_ok(mock_get, ai):
    mock_get.return_value = fake_response(
        json_data={"count": 1, "models": [{"id": "charter_v1", "name": "Charter"}]}
    )
    result = ai.list_models()
    assert result.count == 1 and result.models[0].id == "charter_v1"
    assert mock_get.call_args.args[0] == "http://ai.local/models"


@pytest.mark.parametrize(
    "response, exc",
    [
        (fake_response(ok=False, status=503), AiBadStatusException),
        (fake_response(json_error=True), AiInvalidJsonException),
        (fake_response(json_data={"models": "nope"}), AiInvalidResponseException),
    ],
)
@patch("services.ai_service.requests.get")
def test_list_models_errors(mock_get, ai, response, exc):
    mock_get.return_value = response
    with pytest.raises(exc):
        ai.list_models()


@patch("services.ai_service.requests.get")
def test_list_models_network_error_hides_internal_url(mock_get, ai):
    mock_get.side_effect = requests.ConnectionError("http://internal-ai:5000 refused")
    with pytest.raises(AiNetworkException) as err:
        ai.list_models()
    assert "internal-ai" not in err.value.detail


# =========================
# Routes HTTP non couvertes ailleurs
# =========================


@pytest.fixture()
def client(db):  # noqa: F811
    app = FastAPI()
    for router, prefix in (
        (presets_router, "/presets"),
        (library_router, "/library"),
        (friends_router, "/friends"),
        (comments_router, "/comments"),
        (notifications_router, "/notifications"),
    ):
        app.include_router(router, prefix=prefix)
    app.dependency_overrides[get_db] = lambda: db
    register_exception_handlers(app)
    return TestClient(app)


def test_http_friend_requests_full_cycle(client, users):  # noqa: F811
    a, b, c = users["a"], users["b"], users["c"]

    # demande croisée = acceptée directement
    client.post("/friends/requests", json={"username": "bob"}, headers=auth(a))
    res = client.post("/friends/requests", json={"username": "alice"}, headers=auth(b))
    assert res.status_code == 201
    assert res.json()["status"] == "accepted" and res.json()["friend"]["id"] == a.id

    # refus et annulation
    rid = client.post(
        "/friends/requests", json={"username": "carol"}, headers=auth(a)
    ).json()["request"]["id"]
    requests_c = client.get("/friends/requests", headers=auth(c)).json()
    assert [r["user"]["username"] for r in requests_c["incoming"]] == ["alice"]
    assert (
        client.post(f"/friends/requests/{rid}/decline", headers=auth(c)).status_code
        == 204
    )

    rid = client.post(
        "/friends/requests", json={"username": "carol"}, headers=auth(a)
    ).json()["request"]["id"]
    outgoing = client.get("/friends/requests", headers=auth(a)).json()["outgoing"]
    assert [r["user"]["username"] for r in outgoing] == ["carol"]
    assert client.delete(f"/friends/requests/{rid}", headers=auth(a)).status_code == 204

    # retrait d'un ami
    assert client.delete(f"/friends/{b.id}", headers=auth(a)).status_code == 204
    assert client.get("/friends", headers=auth(a)).json() == []
    res = client.delete(f"/friends/{b.id}", headers=auth(a))
    assert_error(res, 400, ErrorCode.NOT_FRIENDS)

    unknown = client.post(
        "/friends/requests", json={"username": "ghost"}, headers=auth(a)
    )
    assert_error(unknown, 404, ErrorCode.USER_NOT_FOUND)


def test_http_shares_list_and_unshare(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    befriend(db, a, b)
    preset = save(db, a)
    client.post(
        f"/presets/{preset.id}/shares", json={"user_ids": [b.id]}, headers=auth(a)
    )

    shares = client.get(f"/presets/{preset.id}/shares", headers=auth(a)).json()
    assert [s["username"] for s in shares] == ["bob"]

    res = client.delete(f"/presets/{preset.id}/shares/{b.id}", headers=auth(a))
    assert res.status_code == 200 and res.json()["status"] == "private"
    assert client.get(f"/presets/{preset.id}", headers=auth(b)).status_code == 404

    res = client.post(
        f"/presets/{preset.id}/shares", json={"user_ids": []}, headers=auth(a)
    )
    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)


def test_http_update_unpublish_unrate_and_library_remove(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    preset = publish(db, a)

    res = client.patch(
        f"/presets/{preset.id}",
        json={"name": "Renamed", "tags": ["bass"], "parameters": {"x": 1}},
        headers=auth(a),
    )
    assert res.status_code == 200
    assert res.json()["name"] == "Renamed" and res.json()["tags"] == ["bass"]
    assert res.json()["parameters"] == PARAMS  # "parameters" ignoré : figés

    client.put(f"/presets/{preset.id}/rating", json={"stars": 3}, headers=auth(b))
    res = client.delete(f"/presets/{preset.id}/rating", headers=auth(b))
    assert res.json() == {"my_rating": None, "rating_avg": None, "rating_count": 0}

    client.post("/library", json={"preset_id": preset.id}, headers=auth(b))
    assert client.delete(f"/library/{preset.id}", headers=auth(b)).status_code == 204
    res = client.delete(f"/library/{preset.id}", headers=auth(b))
    assert_error(res, 404, ErrorCode.NOT_IN_LIBRARY)

    res = client.post(f"/presets/{preset.id}/unpublish", headers=auth(b))
    assert_error(res, 403, ErrorCode.NO_PERMISSION)
    res = client.post(f"/presets/{preset.id}/unpublish", headers=auth(a))
    assert res.json()["status"] == "private" and res.json()["published_at"] is None


def test_http_library_full_on_save_and_add(client, db, users):  # noqa: F811
    from models.preset import LIBRARY_MAX_ITEMS

    a, b = users["a"], users["b"]
    for i in range(LIBRARY_MAX_ITEMS):
        save(db, b, name=f"B{i}")
    preset = publish(db, a)

    res = client.post("/library", json={"preset_id": preset.id}, headers=auth(b))
    assert_error(res, 409, ErrorCode.LIBRARY_FULL)
    res = client.post(
        "/presets",
        json={"name": "one more", "parameters": PARAMS},
        headers=auth(b),
    )
    assert_error(res, 409, ErrorCode.LIBRARY_FULL)


def test_http_comment_edit_and_delete(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    preset = publish(db, a)
    c1 = comment(db, b, preset, "Hello")

    res = client.patch(f"/comments/{c1.id}", json={"body": "Hello!"}, headers=auth(b))
    assert res.status_code == 200
    assert res.json()["body"] == "Hello!" and res.json()["is_edited"] is True
    res = client.patch(f"/comments/{c1.id}", json={"body": "x"}, headers=auth(a))
    assert_error(res, 403, ErrorCode.NO_PERMISSION)

    assert client.delete(f"/comments/{c1.id}", headers=auth(a)).status_code == 204
    res = client.delete(f"/comments/{c1.id}", headers=auth(a))
    assert_error(res, 404, ErrorCode.COMMENT_NOT_FOUND)

    res = client.post(
        f"/presets/{preset.id}/comments",
        json={"body": "reply", "parent_id": 9999},
        headers=auth(b),
    )
    assert_error(res, 404, ErrorCode.COMMENT_NOT_FOUND)


def test_http_comment_on_private_preset_is_disabled(client, db, users):  # noqa: F811
    preset = save(db, users["a"])
    res = client.post(
        f"/presets/{preset.id}/comments", json={"body": "x"}, headers=auth(users["a"])
    )
    assert_error(res, 403, ErrorCode.COMMENTS_DISABLED)


def test_http_notifications_read_all_and_preferences(client, db, users):  # noqa: F811
    a, b = users["a"], users["b"]
    preset = publish(db, a)
    comment(db, b, preset)
    comment(db, b, preset)

    assert client.get("/notifications/preferences", headers=auth(a)).json()["comment"]
    assert client.post("/notifications/read-all", headers=auth(a)).status_code == 204
    page = client.get("/notifications?unread_only=true", headers=auth(a)).json()
    assert page["total"] == 0 and page["unread_count"] == 0
    assert client.get("/notifications").status_code == 401


def test_http_pagination_params_are_validated(client, users):  # noqa: F811
    for url in (
        "/presets/gallery?page=0",
        "/presets/gallery?page_size=51",
        "/presets/gallery?sort=best",
    ):
        assert_error(client.get(url), 422, ErrorCode.VALIDATION_ERROR)
