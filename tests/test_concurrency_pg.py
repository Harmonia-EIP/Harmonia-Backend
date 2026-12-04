"""Accès simultanés (plugin + site, plusieurs utilisateurs) sur un VRAI
Postgres : SQLite ne gère pas les verrous de ligne, ces tests n'ont de sens
qu'ici.

Lancés seulement si TEST_DATABASE_URL est défini (la CI fournit un Postgres).
ATTENTION : la base indiquée est entièrement vidée. Ne jamais pointer vers la
base de dev ou de prod.

    TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/harmonia_test pytest tests/test_concurrency_pg.py
"""

import os
import threading

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import models  # noqa: F401 - enregistre toutes les tables
from database.base import Base
from exceptions.custom_exceptions import (
    AlreadyInLibraryException,
    CommentNotFoundException,
    InvalidCommentException,
    LibraryFullException,
)
from models.preset import LIBRARY_MAX_ITEMS, LibraryItem, Preset
from models.role import ROLE_ADMIN_ID, ROLE_STAFF_ID, ROLE_USER_ID, Role
from models.social import Comment, Rating
from models.user import User
from models.user_info import UserInfo
from models.user_params import UserParams
from schemas.preset import PresetCreateSchema
from schemas.social import CommentCreateSchema
from services.comment_service import CommentService
from services.preset_service import PresetService
from services.profile_service import ProfileService

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="TEST_DATABASE_URL non défini (Postgres requis)"
)

PARAMS = {"filter_cutoff": 0.24, "output_gain": 0.8}
THREADS = 12


@pytest.fixture(scope="module")
def engine():
    if TEST_DATABASE_URL == os.getenv("DATABASE_URL"):
        pytest.fail("TEST_DATABASE_URL ne doit pas être la base DATABASE_URL")
    eng = create_engine(TEST_DATABASE_URL, pool_size=THREADS + 5, max_overflow=10)
    assert eng.dialect.name == "postgresql", "ces tests exigent Postgres"
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def Session(engine):  # noqa: N802 - fabrique de sessions
    tables = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    factory = sessionmaker(bind=engine, autoflush=False)
    with factory() as db:
        db.add_all(
            [
                Role(id=ROLE_ADMIN_ID, code="ADMIN", label="Admin"),
                Role(id=ROLE_STAFF_ID, code="STAFF", label="Staff"),
                Role(id=ROLE_USER_ID, code="USER", label="User"),
            ]
        )
        db.commit()
    return factory


def make_users(Session, count, prefix="u"):  # noqa: N803
    with Session() as db:
        ids = []
        for i in range(count):
            user = User(
                email=f"{prefix}{i}@t.com",
                password_hash="x",
                is_active=True,
                role_id=ROLE_USER_ID,
                token_version=0,
            )
            db.add(user)
            db.flush()
            db.add(
                UserInfo(
                    user_id=user.id,
                    first_name="F",
                    last_name="L",
                    username=f"{prefix}{i}",
                )
            )
            ids.append(user.id)
        db.commit()
        return ids


def save(db, user_id, name="Pad", publish=False):
    user = db.get(User, user_id)
    service = PresetService(db)
    preset = service.create(user, PresetCreateSchema(name=name, parameters=PARAMS))
    if publish:
        service.set_status(user, preset.id, "published")
    return preset.id


def run_concurrently(Session, jobs):  # noqa: N803
    """Lance chaque job(db) dans son propre thread et sa propre session, tous
    libérés au même instant. Renvoie le résultat ou l'exception de chacun."""
    barrier = threading.Barrier(len(jobs))
    results = [None] * len(jobs)

    def worker(i, job):
        with Session() as db:
            barrier.wait()
            try:
                results[i] = job(db)
            except Exception as exc:  # noqa: BLE001 - on veut tout observer
                db.rollback()
                results[i] = exc

    threads = [threading.Thread(target=worker, args=(i, j)) for i, j in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads), "blocage (deadlock ?)"
    return results


def errors(results):
    return [r for r in results if isinstance(r, Exception)]


# =========================
# Liste commune : la limite de 100 tient
# =========================


def test_library_limit_holds_when_adds_arrive_together(Session):  # noqa: N803
    owner, user = make_users(Session, 2)
    with Session() as db:
        published = [save(db, owner, f"Pub{i}", publish=True) for i in range(6)]
        for i in range(LIBRARY_MAX_ITEMS - 1):
            save(db, user, f"Mine{i}")

    results = run_concurrently(
        Session,
        [
            (
                lambda db, pid=pid: PresetService(db).add_to_library(
                    db.get(User, user), pid
                )
            )
            for pid in published
        ],
    )

    assert len(errors(results)) == 5
    assert all(isinstance(e, LibraryFullException) for e in errors(results))
    with Session() as db:
        assert (
            db.query(LibraryItem).filter_by(user_id=user).count() == LIBRARY_MAX_ITEMS
        )


def test_plugin_save_and_web_add_at_the_same_time(Session):  # noqa: N803
    """Liste à 99 : le plugin sauvegarde pendant que le site ajoute."""
    owner, user = make_users(Session, 2)
    with Session() as db:
        published = save(db, owner, "Pub", publish=True)
        for i in range(LIBRARY_MAX_ITEMS - 1):
            save(db, user, f"Mine{i}")

    results = run_concurrently(
        Session,
        [
            lambda db: save(db, user, "From plugin"),
            lambda db: PresetService(db).add_to_library(db.get(User, user), published),
        ],
    )

    assert len(errors(results)) == 1
    assert isinstance(errors(results)[0], LibraryFullException)
    with Session() as db:
        assert (
            db.query(LibraryItem).filter_by(user_id=user).count() == LIBRARY_MAX_ITEMS
        )


def test_same_preset_added_twice_at_once(Session):  # noqa: N803
    owner, user = make_users(Session, 2)
    with Session() as db:
        pid = save(db, owner, publish=True)

    results = run_concurrently(
        Session,
        [lambda db: PresetService(db).add_to_library(db.get(User, user), pid)] * 2,
    )

    assert len(errors(results)) == 1
    assert isinstance(errors(results)[0], AlreadyInLibraryException)


# =========================
# Compteurs exacts
# =========================


def test_popularity_counter_is_exact(Session):  # noqa: N803
    owner, *others = make_users(Session, THREADS + 1)
    with Session() as db:
        pid = save(db, owner, publish=True)

    results = run_concurrently(
        Session,
        [
            (
                lambda db, uid=uid: PresetService(db).add_to_library(
                    db.get(User, uid), pid
                )
            )
            for uid in others
        ],
    )

    assert errors(results) == []
    with Session() as db:
        assert db.get(Preset, pid).saves_count == THREADS


def test_rating_counters_are_exact(Session):  # noqa: N803
    owner, *others = make_users(Session, THREADS + 1)
    with Session() as db:
        pid = save(db, owner, publish=True)
    stars = [i % 5 + 1 for i in range(THREADS)]

    results = run_concurrently(
        Session,
        [
            (lambda db, uid=uid, s=s: PresetService(db).rate(db.get(User, uid), pid, s))
            for uid, s in zip(others, stars, strict=True)
        ],
    )

    assert errors(results) == []
    with Session() as db:
        preset = db.get(Preset, pid)
        assert preset.rating_count == THREADS
        assert preset.rating_avg == round(sum(stars) / THREADS, 2)


def test_same_user_rates_from_plugin_and_web_at_once(Session):  # noqa: N803
    owner, user = make_users(Session, 2)
    with Session() as db:
        pid = save(db, owner, publish=True)

    results = run_concurrently(
        Session,
        [
            (lambda db, s=s: PresetService(db).rate(db.get(User, user), pid, s))
            for s in (2, 5)
        ],
    )

    assert errors(results) == []  # la seconde note remplace la première
    with Session() as db:
        assert db.query(Rating).filter_by(preset_id=pid).count() == 1
        assert db.get(Preset, pid).rating_count == 1


# =========================
# Commentaires : une réponse n'est jamais perdue
# =========================


def test_reply_never_lost_when_root_is_deleted_at_the_same_time(Session):  # noqa: N803
    owner, author, replier = make_users(Session, 3)
    with Session() as db:
        pid = save(db, owner, publish=True)

    for _ in range(10):
        with Session() as db:
            root = CommentService(db).create(
                db.get(User, author), pid, CommentCreateSchema(body="Root")
            )
            root_id = root.id

        results = run_concurrently(
            Session,
            [
                lambda db, rid=root_id: CommentService(db).delete(
                    db.get(User, author), rid
                ),
                lambda db, rid=root_id: (
                    CommentService(db)
                    .create(
                        db.get(User, replier),
                        pid,
                        CommentCreateSchema(body="Reply", parent_id=rid),
                    )
                    .id
                ),
            ],
        )
        delete_result, reply_result = results

        assert not isinstance(delete_result, Exception), delete_result
        with Session() as db:
            if isinstance(reply_result, Exception):
                # la suppression est passée avant : refus propre
                assert isinstance(
                    reply_result, CommentNotFoundException | InvalidCommentException
                )
                assert db.get(Comment, root_id) is None
            else:
                # la réponse est passée avant : elle existe toujours, et le
                # commentaire racine est gardé (affiché « supprimé »)
                assert db.get(Comment, reply_result) is not None
                root = db.get(Comment, root_id)
                assert root is not None and root.deleted_at is not None


# =========================
# Réglages créés deux fois au même instant
# =========================


def test_params_created_concurrently_without_error(Session):  # noqa: N803
    (user,) = make_users(Session, 1)

    results = run_concurrently(
        Session,
        [lambda db: ProfileService(db).get_or_create_params(user).user_id] * 6,
    )

    assert errors(results) == []
    with Session() as db:
        assert db.query(UserParams).filter_by(user_id=user).count() == 1
