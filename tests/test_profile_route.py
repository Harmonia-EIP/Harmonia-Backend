from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from exceptions.custom_exceptions import (
    ErrorCode,
    NoPermissionException,
    TokenMissingException,
)
from models.user_params import DEFAULT_PALETTE, build_palette
from routes.profile import router as profile_router
from schemas.profile import ProfileDetailsSchema, ProfileSchema
from schemas.user_params import UserParamsResponse
from tests.helpers import assert_error

HEADERS = {"Authorization": "Bearer tok"}
NOW = datetime.now(timezone.utc)


@pytest.fixture()
def client(make_client):
    return make_client(profile_router, prefix="/profile")


@pytest.fixture()
def service():
    with (
        patch("routes.profile.ProfileService") as cls,
        patch("routes.dependencies.ProfileService", cls),
    ):
        svc = cls.return_value
        svc.get_current_user.return_value = SimpleNamespace(id=1, role_id=1)
        yield svc


def profile_schema():
    return ProfileSchema(
        id=1,
        first_name="John",
        last_name="Doe",
        username="johndoe",
        email="test@test.com",
        created_at=NOW,
        palette=build_palette(*DEFAULT_PALETTE),
        last_color_id=1,
    )


def details_schema(**overrides):
    data = dict(
        id=2,
        first_name="John",
        last_name="Doe",
        username="johndoe",
        email="test@test.com",
        created_at=NOW,
        is_active=True,
        role="USER",
        palette=build_palette(*DEFAULT_PALETTE),
        last_color_id=1,
    )
    data.update(overrides)
    return ProfileDetailsSchema(**data)


# ---------- GET /me ----------


def test_get_me(client, service):
    service.get_profile.return_value = profile_schema()

    res = client.get("/profile/me", headers=HEADERS)

    assert res.status_code == 200
    assert res.json()["username"] == "johndoe"
    service.get_current_user.assert_called_once_with("Bearer tok")


def test_get_me_without_header_passes_none(client, service):
    service.get_current_user.side_effect = TokenMissingException()

    res = client.get("/profile/me")

    assert_error(res, 401, ErrorCode.TOKEN_MISSING, "Missing token.")
    service.get_current_user.assert_called_once_with(None)


# ---------- GET /{id} ----------


def test_get_user_profile_admin(client, service):
    service.get_profile_by_id.return_value = details_schema()

    res = client.get("/profile/2", headers=HEADERS)

    assert res.status_code == 200
    assert res.json()["role"] == "USER"
    service.ensure_admin.assert_called_once()
    service.get_profile_by_id.assert_called_once_with(2)


def test_get_user_profile_non_admin_forbidden(client, service):
    service.ensure_admin.side_effect = NoPermissionException("Admin role required")

    res = client.get("/profile/2", headers=HEADERS)

    assert_error(res, 403, ErrorCode.NO_PERMISSION, "Admin role required")
    service.get_profile_by_id.assert_not_called()


def test_get_user_profile_invalid_id_is_422(client, service):
    res = client.get("/profile/abc", headers=HEADERS)

    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)


# ---------- PUT /{id}/role ----------


@pytest.mark.parametrize("sent", ["STAFF", "staff", "  Staff "])
def test_update_role(client, service, sent):
    service.update_user_role.return_value = details_schema(role="STAFF")

    res = client.put("/profile/2/role", json={"role": sent}, headers=HEADERS)

    assert res.status_code == 200
    assert res.json()["role"] == "STAFF"
    admin = service.get_current_user.return_value
    service.update_user_role.assert_called_once_with(admin, 2, "STAFF")
    service.ensure_admin.assert_called_once_with(admin)


def test_update_role_unknown_code_is_422(client, service):
    res = client.put("/profile/2/role", json={"role": "king"}, headers=HEADERS)

    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)
    service.update_user_role.assert_not_called()


def test_update_role_forbidden(client, service):
    service.ensure_admin.side_effect = NoPermissionException("nope")

    res = client.put("/profile/2/role", json={"role": "STAFF"}, headers=HEADERS)

    assert_error(res, 403, ErrorCode.NO_PERMISSION, "nope")
    service.update_user_role.assert_not_called()


def test_update_role_missing_body_is_422(client, service):
    res = client.put("/profile/2/role", json={}, headers=HEADERS)

    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)


# ---------- PUT /{id}/active ----------


@pytest.mark.parametrize("active", [True, False])
def test_update_active(client, service, active):
    service.update_user_active_status.return_value = details_schema(is_active=active)

    res = client.put("/profile/2/active", json={"is_active": active}, headers=HEADERS)

    assert res.status_code == 200
    assert res.json()["is_active"] is active
    admin = service.get_current_user.return_value
    service.update_user_active_status.assert_called_once_with(admin, 2, active)


def test_update_active_forbidden(client, service):
    service.ensure_admin.side_effect = NoPermissionException("nope")

    res = client.put("/profile/2/active", json={"is_active": False}, headers=HEADERS)

    assert_error(res, 403, ErrorCode.NO_PERMISSION, "nope")
    service.update_user_active_status.assert_not_called()


def test_update_active_missing_body_is_422(client, service):
    res = client.put("/profile/2/active", json={}, headers=HEADERS)

    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)


# ---------- PUT /{id}/palette ----------


def test_update_palette(client, service):
    service.update_palette.return_value = UserParamsResponse(
        user_id=1, palette=build_palette(*DEFAULT_PALETTE), last_color_id=2
    )

    res = client.put(
        "/profile/1/palette",
        json={"colors": [{"id": 1, "color": "#FF0000"}], "last_color_id": 2},
        headers=HEADERS,
    )

    assert res.status_code == 200
    assert res.json()["last_color_id"] == 2
    current, user_id, payload = service.update_palette.call_args.args
    assert user_id == 1
    assert payload.last_color_id == 2
    assert payload.colors[0].color.upper() == "#FF0000"


def test_update_tooltip_mode(client, service):
    service.update_palette.return_value = UserParamsResponse(
        user_id=1,
        palette=build_palette(*DEFAULT_PALETTE),
        last_color_id=1,
        tooltip_mode="audio",
    )

    res = client.put(
        "/profile/1/palette", json={"tooltip_mode": "audio"}, headers=HEADERS
    )

    assert res.status_code == 200
    assert res.json()["tooltip_mode"] == "audio"
    payload = service.update_palette.call_args.args[2]
    assert payload.tooltip_mode == "audio"
    assert payload.colors is None and payload.last_color_id is None


def test_update_palette_forbidden(client, service):
    service.update_palette.side_effect = NoPermissionException("only yours")

    res = client.put("/profile/9/palette", json={"last_color_id": 1}, headers=HEADERS)

    assert_error(res, 403, ErrorCode.NO_PERMISSION, "only yours")


@pytest.mark.parametrize(
    "body",
    [
        {},  # au moins un champ requis
        {"last_color_id": 99},  # id hors 1..3
        {"colors": [{"id": 1, "color": "not-a-hex"}]},
        {"colors": [{"id": 7, "color": "#FFFFFF"}]},
        {"tooltip_mode": "loud"},  # mode inconnu
    ],
)
def test_update_palette_invalid_body_is_422(client, service, body):
    res = client.put("/profile/1/palette", json=body, headers=HEADERS)

    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)
    service.update_palette.assert_not_called()


# ---------- PUT /me/password ----------


def test_update_password_returns_new_token(client, service):
    service.update_password.return_value = "NEW.TOKEN"

    res = client.put(
        "/profile/me/password",
        json={"current_password": "old-pass", "new_password": "new-pass-123"},
        headers=HEADERS,
    )

    assert res.status_code == 200
    assert res.json()["token"] == "NEW.TOKEN"


def test_credentials_changes_are_rate_limited(client, service):
    body = {"current_password": "old-pass", "new_password": "new-pass-123"}
    service.update_password.return_value = "T"

    for _ in range(10):
        client.put("/profile/me/password", json=body, headers=HEADERS)

    res = client.put("/profile/me/password", json=body, headers=HEADERS)
    assert_error(res, 429, ErrorCode.RATE_LIMITED)


# ---------- compte désactivé ----------


@pytest.mark.parametrize(
    "method, url",
    [
        ("GET", "/profile/me"),
        ("PATCH", "/profile/me"),
        ("DELETE", "/profile/me/avatar"),
        ("DELETE", "/profile/me/history"),
        ("GET", "/profile/2"),
    ],
)
def test_disabled_account_is_rejected_everywhere(client, service, method, url):
    from exceptions.custom_exceptions import AccountDisabledException

    service.get_current_user.side_effect = AccountDisabledException()

    res = client.request(method, url, json={"first_name": "x"}, headers=HEADERS)

    assert_error(
        res, 403, ErrorCode.ACCOUNT_DISABLED, "This account has been disabled."
    )


def test_new_email_invalid_uses_invalid_email_code(client, service):
    res = client.put(
        "/profile/me/email",
        json={"new_email": "not-an-email", "current_password": "x"},
        headers=HEADERS,
    )
    assert_error(res, 400, ErrorCode.INVALID_EMAIL, "Invalid email.")


# ---------- historique : prompt d'origine ----------


def test_get_me_returns_history_prompt(client, service):
    from schemas.history import HistoryEntrySchema

    entry = dict(
        type="generate",
        parameters={"cutoff": 0.5},
        created_at=NOW,
        last_used_at=NOW,
    )
    service.get_profile.return_value = profile_schema().model_copy(
        update={
            "history": [
                HistoryEntrySchema(id=1, name="Warm", prompt="warm pad", **entry),
                HistoryEntrySchema(id=2, name="Old", **entry),
            ]
        }
    )

    res = client.get("/profile/me", headers=HEADERS)

    assert res.status_code == 200
    history = res.json()["history"]
    assert history[0]["prompt"] == "warm pad"
    assert history[1]["prompt"] is None


# ---------- PATCH /me, email, avatar ----------


def test_patch_me_updates_profile(client, service):
    service.update_profile.return_value = profile_schema()

    res = client.patch("/profile/me", json={"first_name": "Jo"}, headers=HEADERS)

    assert res.status_code == 200
    user, payload = service.update_profile.call_args.args
    assert payload.first_name == "Jo"


def test_put_email_updates_email(client, service):
    service.update_email.return_value = profile_schema()

    res = client.put(
        "/profile/me/email",
        json={"new_email": "New@Mail.com", "current_password": "pwd"},
        headers=HEADERS,
    )

    assert res.status_code == 200
    _, payload = service.update_email.call_args.args
    assert payload.new_email == "new@mail.com"  # normalisé en minuscules


def test_upload_avatar_returns_url(client, service):
    with patch("routes.profile.AvatarService") as avatar_cls:
        avatar_cls.return_value.set_avatar.return_value = (
            "http://x/uploads/avatars/1-a.png"
        )

        res = client.post(
            "/profile/me/avatar",
            files={"file": ("a.png", b"data", "image/png")},
            headers=HEADERS,
        )

    assert res.status_code == 200
    assert res.json() == {"avatar_url": "http://x/uploads/avatars/1-a.png"}


def test_delete_avatar(client, service):
    with patch("routes.profile.AvatarService") as avatar_cls:
        res = client.delete("/profile/me/avatar", headers=HEADERS)

    assert res.status_code == 204
    avatar_cls.return_value.remove_avatar.assert_called_once()
