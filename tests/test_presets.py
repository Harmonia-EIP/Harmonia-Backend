"""Presets communautaires et liste commune (F21-F24, F28).

Tests sur une vraie base SQLite en mémoire (pas de mocks) : les règles
d'accès et de liste reposent sur des requêtes SQL qu'il faut exécuter.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models  # noqa: F401 - enregistre toutes les tables
from database.base import Base
from database.connection import get_db
from exceptions.custom_exceptions import (
    AlreadyInLibraryException,
    ErrorCode,
    InvalidTagException,
    LibraryFullException,
    NoPermissionException,
    NotInLibraryException,
    PresetNotFoundException,
)
from exceptions.exception_handlers import register_exception_handlers
from models.preset import LIBRARY_MAX_ITEMS, LibraryItem, Preset, PresetShare, Tag
from models.role import ROLE_ADMIN_ID, ROLE_STAFF_ID, ROLE_USER_ID, Role
from models.user import User
from models.user_info import UserInfo
from routes.library import router as library_router
from routes.presets import router as presets_router
from schemas.preset import PresetCreateSchema, PresetUpdateSchema
from services.preset_service import PresetService
from tests.helpers import assert_error
from utils.jwt_handler import create_jwt_token

TAGS = ["bass", "lead", "pad", "warm", "dark", "fx"]
PARAMS = {"filter_cutoff": 0.24, "reverb_mix": 0.57, "output_gain": 0.8}


# =========================
# Base SQLite en mémoire
# =========================


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()

    session.add_all(
        [
            Role(id=ROLE_ADMIN_ID, code="ADMIN", label="Admin"),
            Role(id=ROLE_STAFF_ID, code="STAFF", label="Staff"),
            Role(id=ROLE_USER_ID, code="USER", label="User"),
        ]
    )
    session.add_all([Tag(slug=s, label=s.title()) for s in TAGS])
    session.commit()
    yield session
    session.close()
    engine.dispose()


def make_user(db, username, role_id=ROLE_USER_ID):
    user = User(
        email=f"{username}@test.com",
        password_hash="x",
        is_active=True,
        role_id=role_id,
        token_version=0,
    )
    db.add(user)
    db.flush()
    db.add(UserInfo(user_id=user.id, first_name="F", last_name="L", username=username))
    db.commit()
    return user


@pytest.fixture()
def users(db):
    return {
        "a": make_user(db, "alice"),
        "b": make_user(db, "bob"),
        "c": make_user(db, "carol"),
        "staff": make_user(db, "mod", ROLE_STAFF_ID),
    }


def save(db, user, name="Warm Pad", **overrides):
    data = {"name": name, "parameters": PARAMS, **overrides}
    return PresetService(db).create(user, PresetCreateSchema(**data))


def in_library(db, user, preset):
    return (
        db.query(LibraryItem).filter_by(user_id=user.id, preset_id=preset.id).first()
        is not None
    )


# =========================
# F22 — sauvegarde depuis le plugin
# =========================


def test_save_creates_private_preset_in_owner_library(db, users):
    preset = save(db, users["a"], tags=["pad", "warm"])

    assert preset.status == "private"
    assert preset.parameters == PARAMS  # output_gain inclus
    assert [t.slug for t in preset.tags] == ["pad", "warm"]
    assert preset.published_at is None
    assert in_library(db, users["a"], preset)
    assert preset.saves_count == 0  # l'auteur ne compte pas


def test_save_unknown_tag_is_refused_and_nothing_created(db, users):
    with pytest.raises(InvalidTagException):
        save(db, users["a"], tags=["pad", "dubstep"])
    assert db.query(Preset).count() == 0


def test_save_when_library_full_creates_nothing(db, users):
    a = users["a"]
    for i in range(LIBRARY_MAX_ITEMS):
        save(db, a, name=f"P{i}")

    with pytest.raises(LibraryFullException):
        save(db, a, name="one too many")

    assert db.query(Preset).filter_by(owner_id=a.id).count() == LIBRARY_MAX_ITEMS


@pytest.mark.parametrize(
    "data",
    [
        {"name": ""},  # nom obligatoire (F22 a)
        {"name": "   "},
        {"name": "x" * 101},
        {"parameters": {}},
        {"tags": ["a", "b", "c", "d", "e", "f"]},
    ],
)
def test_save_schema_rejects(data):
    base = {"name": "ok", "parameters": PARAMS}
    with pytest.raises(ValueError):
        PresetCreateSchema(**{**base, **data})


def test_save_schema_rejects_non_finite_parameter():
    with pytest.raises(ValueError):
        PresetCreateSchema(name="ok", parameters={"cutoff": float("nan")})


def test_save_schema_normalizes_tags():
    data = PresetCreateSchema(
        name="ok", parameters=PARAMS, tags=[" Pad", "pad", "WARM"]
    )
    assert data.tags == ["pad", "warm"]


# =========================
# Remix
# =========================


def test_remix_of_published_preset_keeps_link(db, users):
    service = PresetService(db)
    original = save(db, users["a"])
    service.set_status(users["a"], original.id, "published")

    remix = save(db, users["b"], remixed_from_id=original.id)

    assert remix.is_remix and remix.remixed_from_id == original.id
    summary = service.to_summary(remix, users["b"])
    assert summary.remix_of.id == original.id
    assert summary.remix_of.author.username == "alice"


def test_remix_of_inaccessible_preset_is_refused(db, users):
    private = save(db, users["a"])
    with pytest.raises(PresetNotFoundException):
        save(db, users["b"], remixed_from_id=private.id)


def test_remix_survives_deletion_of_original(db, users):
    service = PresetService(db)
    original = save(db, users["a"])
    service.set_status(users["a"], original.id, "published")
    remix = save(db, users["b"], remixed_from_id=original.id)

    service.delete(users["a"], original.id)
    db.expire_all()

    remix = db.get(Preset, remix.id)
    assert remix.remixed_from_id is None
    summary = service.to_summary(remix, users["b"])
    assert summary.is_remix is True and summary.remix_of is None  # « supprimé »


# =========================
# F23 — accès
# =========================


def test_private_preset_visible_only_by_owner(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])

    assert service.get_visible(users["a"], preset.id) is preset
    for viewer in (users["b"], None):
        with pytest.raises(PresetNotFoundException):
            service.get_visible(viewer, preset.id)


def test_shared_preset_visible_by_share_targets_only(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    service.set_status(users["a"], preset.id, "shared")
    db.add(PresetShare(preset_id=preset.id, user_id=users["b"].id))
    db.commit()

    assert service.get_visible(users["b"], preset.id) is preset
    for viewer in (users["c"], None):
        with pytest.raises(PresetNotFoundException):
            service.get_visible(viewer, preset.id)


def test_published_preset_visible_by_anyone(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    service.set_status(users["a"], preset.id, "published")

    assert service.get_visible(None, preset.id) is preset
    assert service.get_visible(users["c"], preset.id) is preset


# =========================
# F24 — statuts, édition, suppression
# =========================


def test_status_changes_and_published_at(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])

    service.set_status(users["a"], preset.id, "shared")
    assert preset.status == "shared" and preset.published_at is None

    service.set_status(users["a"], preset.id, "published")
    assert preset.status == "published" and preset.published_at is not None


def test_unpublish_goes_back_to_private_without_shares(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    service.set_status(users["a"], preset.id, "published")

    service.unpublish(users["a"], preset.id)

    assert preset.status == "private" and preset.published_at is None
    # reste dans « Mes presets »
    items, total = service.list_owned(users["a"], 1, 20)
    assert total == 1 and items[0].id == preset.id


def test_unpublish_goes_back_to_shared_when_shared_with_friends(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    db.add(PresetShare(preset_id=preset.id, user_id=users["b"].id))
    service.set_status(users["a"], preset.id, "published")

    service.unpublish(users["a"], preset.id)

    assert preset.status == "shared"


def test_losing_access_removes_preset_from_other_libraries(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    service.set_status(users["a"], preset.id, "published")
    service.add_to_library(users["b"], preset.id)
    assert preset.saves_count == 1

    service.set_status(users["a"], preset.id, "private")

    assert not in_library(db, users["b"], preset)
    assert in_library(db, users["a"], preset)  # l'auteur le garde
    assert preset.saves_count == 0


def test_shared_keeps_library_items_of_share_targets_only(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    db.add(PresetShare(preset_id=preset.id, user_id=users["b"].id))
    service.set_status(users["a"], preset.id, "published")
    service.add_to_library(users["b"], preset.id)
    service.add_to_library(users["c"], preset.id)

    service.set_status(users["a"], preset.id, "shared")

    assert in_library(db, users["b"], preset)
    assert not in_library(db, users["c"], preset)
    assert preset.saves_count == 1


def test_update_changes_metadata_only(db, users):
    service = PresetService(db)
    preset = save(db, users["a"], tags=["pad"])

    service.update(
        users["a"],
        preset.id,
        PresetUpdateSchema(name="Renamed", description="Nice", tags=["bass", "dark"]),
    )

    assert preset.name == "Renamed"
    assert preset.description == "Nice"
    assert [t.slug for t in preset.tags] == ["bass", "dark"]
    assert preset.parameters == PARAMS  # figés


def test_update_schema_has_no_parameters_field():
    assert "parameters" not in PresetUpdateSchema.model_fields


def test_non_owner_cannot_edit_or_change_status(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    service.set_status(users["a"], preset.id, "published")

    with pytest.raises(NoPermissionException):
        service.update(users["b"], preset.id, PresetUpdateSchema(name="hack"))
    with pytest.raises(NoPermissionException):
        service.set_status(users["b"], preset.id, "private")
    with pytest.raises(NoPermissionException):
        service.delete(users["b"], preset.id)


def test_non_owner_gets_404_on_private_preset(db, users):
    preset = save(db, users["a"])
    with pytest.raises(PresetNotFoundException):
        PresetService(db).update(users["b"], preset.id, PresetUpdateSchema(name="x"))


def test_delete_removes_preset_everywhere(db, users):
    service = PresetService(db)
    preset = save(db, users["a"], tags=["pad"])
    service.set_status(users["a"], preset.id, "published")
    service.add_to_library(users["b"], preset.id)
    preset_id = preset.id

    service.delete(users["a"], preset_id)

    assert db.get(Preset, preset_id) is None
    assert db.query(LibraryItem).filter_by(preset_id=preset_id).count() == 0


def test_moderator_can_unpublish_and_delete_any_preset(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    service.set_status(users["a"], preset.id, "published")

    service.unpublish(users["staff"], preset.id)
    assert preset.status == "private"

    service.delete(users["staff"], preset.id)
    assert db.query(Preset).count() == 0


# =========================
# F28 — liste commune
# =========================


def test_library_add_and_remove_updates_popularity(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    service.set_status(users["a"], preset.id, "published")

    service.add_to_library(users["b"], preset.id)
    service.add_to_library(users["c"], preset.id)
    assert preset.saves_count == 2

    service.remove_from_library(users["c"], preset.id)
    assert preset.saves_count == 1


def test_library_rejects_duplicates_and_inaccessible(db, users):
    service = PresetService(db)
    private = save(db, users["a"])

    with pytest.raises(AlreadyInLibraryException):
        service.add_to_library(users["a"], private.id)
    with pytest.raises(PresetNotFoundException):
        service.add_to_library(users["b"], private.id)


def test_library_full_on_101st_preset(db, users):
    service = PresetService(db)
    a, b = users["a"], users["b"]
    for i in range(LIBRARY_MAX_ITEMS):
        save(db, b, name=f"B{i}")
    published = save(db, a)
    service.set_status(a, published.id, "published")

    with pytest.raises(LibraryFullException):
        service.add_to_library(b, published.id)
    assert not in_library(db, b, published)


def test_removing_own_preset_from_library_keeps_it(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])

    service.remove_from_library(users["a"], preset.id)

    assert db.get(Preset, preset.id) is not None
    assert not in_library(db, users["a"], preset)
    with pytest.raises(NotInLibraryException):
        service.remove_from_library(users["a"], preset.id)


def test_list_library_never_returns_inaccessible_presets(db, users):
    service = PresetService(db)
    preset = save(db, users["a"])
    # entrée orpheline (ex. incohérence) : un preset privé dans la liste de B
    db.add(LibraryItem(user_id=users["b"].id, preset_id=preset.id))
    db.commit()

    assert service.list_library(users["b"]) == []
    assert not in_library(db, users["b"], preset)  # nettoyée


# =========================
# Routes HTTP
# =========================


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(presets_router, prefix="/presets")
    app.include_router(library_router, prefix="/library")
    app.dependency_overrides[get_db] = lambda: db
    register_exception_handlers(app)
    return TestClient(app)


def auth(user):
    return {"Authorization": f"Bearer {create_jwt_token({'sub': user.id, 'ver': 0})}"}


BODY = {
    "name": "Warm Pad",
    "parameters": PARAMS,
    "tags": ["pad"],
}


def test_route_save_requires_auth(client):
    assert_error(client.post("/presets", json=BODY), 401, ErrorCode.TOKEN_MISSING)


def test_route_save_then_library_then_detail(client, users):
    res = client.post("/presets", json=BODY, headers=auth(users["a"]))
    assert res.status_code == 201, res.text
    preset = res.json()
    assert preset["status"] == "private"
    assert "badges" not in preset and "origin" not in preset
    assert preset["parameters"] == PARAMS
    assert preset["is_owner"] and preset["in_library"]
    assert preset["author"]["username"] == "alice"

    library = client.get("/library", headers=auth(users["a"])).json()
    assert library["count"] == 1 and library["limit"] == LIBRARY_MAX_ITEMS
    assert library["items"][0]["preset"]["parameters"] == PARAMS


def test_route_save_keeps_the_ai_model_like_the_history(client, users):
    body = {**BODY, "model_id": "latest", "model_name": " Harmonia v3 "}
    res = client.post("/presets", json=body, headers=auth(users["a"]))
    assert res.status_code == 201, res.text
    assert res.json()["model_id"] == "latest"
    assert res.json()["model_name"] == "Harmonia v3"

    # Liste du plugin et du site, détail : le modèle suit partout
    item = client.get("/library", headers=auth(users["a"])).json()["items"][0]
    assert item["preset"]["model_name"] == "Harmonia v3"
    detail = client.get(f"/presets/{res.json()['id']}", headers=auth(users["a"]))
    assert detail.json()["model_id"] == "latest"


def test_route_save_without_model_is_unknown(client, users):
    body = {**BODY, "model_id": "", "model_name": None}
    preset = client.post("/presets", json=body, headers=auth(users["a"])).json()
    assert preset["model_id"] is None and preset["model_name"] is None


def test_route_model_name_too_long_is_422(client, users):
    body = {**BODY, "model_name": "x" * 201}
    res = client.post("/presets", json=body, headers=auth(users["a"]))
    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)


def test_route_empty_name_is_422(client, users):
    res = client.post("/presets", json={**BODY, "name": " "}, headers=auth(users["a"]))
    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)


def test_route_private_preset_leaks_nothing(client, users):
    preset_id = client.post("/presets", json=BODY, headers=auth(users["a"])).json()[
        "id"
    ]

    for headers in (auth(users["b"]), {}):
        res = client.get(f"/presets/{preset_id}", headers=headers)
        assert_error(res, 404, ErrorCode.PRESET_NOT_FOUND, "Preset not found.")
        assert "parameters" not in res.json()


def test_route_publish_then_anonymous_read_and_add_to_library(client, users):
    preset_id = client.post("/presets", json=BODY, headers=auth(users["a"])).json()[
        "id"
    ]

    res = client.put(
        f"/presets/{preset_id}/status",
        json={"status": "published"},
        headers=auth(users["a"]),
    )
    assert res.status_code == 200 and res.json()["published_at"] is not None

    anon = client.get(f"/presets/{preset_id}")
    assert anon.status_code == 200
    assert anon.json()["is_owner"] is False and anon.json()["in_library"] is False

    res = client.post(
        "/library", json={"preset_id": preset_id}, headers=auth(users["b"])
    )
    assert res.status_code == 201
    again = client.post(
        "/library", json={"preset_id": preset_id}, headers=auth(users["b"])
    )
    assert_error(again, 409, ErrorCode.ALREADY_IN_LIBRARY)

    detail = client.get(f"/presets/{preset_id}", headers=auth(users["b"])).json()
    assert detail["in_library"] is True and detail["saves_count"] == 1


def test_route_invalid_status_and_unknown_tag(client, users):
    preset_id = client.post("/presets", json=BODY, headers=auth(users["a"])).json()[
        "id"
    ]

    res = client.put(
        f"/presets/{preset_id}/status",
        json={"status": "public"},
        headers=auth(users["a"]),
    )
    assert_error(res, 422, ErrorCode.VALIDATION_ERROR)

    res = client.patch(
        f"/presets/{preset_id}", json={"tags": ["nope"]}, headers=auth(users["a"])
    )
    assert_error(res, 400, ErrorCode.INVALID_TAG)


def test_route_delete_and_tags_list(client, users):
    preset_id = client.post("/presets", json=BODY, headers=auth(users["a"])).json()[
        "id"
    ]

    assert (
        client.delete(f"/presets/{preset_id}", headers=auth(users["a"])).status_code
        == 204
    )
    assert (
        client.get(f"/presets/{preset_id}", headers=auth(users["a"])).status_code == 404
    )

    tags = client.get("/presets/tags").json()
    assert [t["slug"] for t in tags] == sorted(TAGS)


def test_route_my_presets_is_paginated(client, users):
    for i in range(3):
        client.post(
            "/presets", json={**BODY, "name": f"P{i}"}, headers=auth(users["a"])
        )

    res = client.get(
        "/presets/mine?page=1&page_size=2", headers=auth(users["a"])
    ).json()

    assert res["total"] == 3 and len(res["items"]) == 2
    assert res["items"][0]["name"] == "P2"  # plus récent d'abord
