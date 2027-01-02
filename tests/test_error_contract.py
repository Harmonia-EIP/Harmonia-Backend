"""Contrat des erreurs de l'API : toute erreur renvoie
{"error_code": <ErrorCode>, "detail": <message>}, chaque exception métier a son
code et un message distinct, et rien n'échappe à ce format (404 de route,
405, conflit en base, erreur inattendue)."""

import ast
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, model_validator
from sqlalchemy import create_engine, text
from sqlalchemy.exc import (
    DBAPIError,
    IntegrityError,
    InterfaceError,
    OperationalError,
    ProgrammingError,
)

import exceptions.custom_exceptions as ce
from exceptions.custom_exceptions import AppException, ErrorCode
from exceptions.exception_handlers import register_exception_handlers

ROOT = Path(__file__).resolve().parent.parent

# Arguments obligatoires des exceptions qui en prennent
CTOR_ARGS = {
    "MissingParamException": ("email",),
    "AiBadStatusException": (503,),
    "InvalidTagException": (["dubstep"],),
    "LibraryFullException": (100,),
    "RateLimitedException": (12,),
}

# Codes produits par les handlers (pas par une classe d'exception)
HANDLER_CODES = {
    ErrorCode.VALIDATION_ERROR,
    ErrorCode.NOT_FOUND,
    ErrorCode.METHOD_NOT_ALLOWED,
    ErrorCode.HTTP_ERROR,
    ErrorCode.CONFLICT,
    ErrorCode.DATABASE_UNAVAILABLE,
    ErrorCode.INTERNAL_ERROR,
}


def all_app_exceptions() -> list[type[AppException]]:
    found, todo = [], [AppException]
    while todo:
        cls = todo.pop()
        for sub in cls.__subclasses__():
            todo.append(sub)
            found.append(sub)
    # seulement les exceptions du module (pas celles créées dans d'autres tests)
    return [c for c in found if c.__module__ == ce.__name__]


def build(cls):
    return cls(*CTOR_ARGS.get(cls.__name__, ()))


EXCEPTIONS = sorted(all_app_exceptions(), key=lambda c: c.__name__)


# =========================
# Exceptions métier
# =========================


@pytest.mark.parametrize("cls", EXCEPTIONS, ids=lambda c: c.__name__)
def test_each_exception_has_a_code_and_a_clean_message(cls):
    exc = build(cls)
    assert isinstance(exc.error_code, ErrorCode)
    assert 400 <= exc.status_code < 600
    assert isinstance(exc.detail, str) and exc.detail.strip()
    assert exc.detail[0].isupper() and exc.detail.endswith(".")


def test_every_exception_has_its_own_code():
    codes = [build(cls).error_code for cls in EXCEPTIONS]
    duplicates = {c for c in codes if codes.count(c) > 1}
    assert not duplicates, f"Codes partagés par plusieurs exceptions : {duplicates}"


def test_default_messages_are_distinct():
    messages = [build(cls).detail for cls in EXCEPTIONS]
    duplicates = {m for m in messages if messages.count(m) > 1}
    assert not duplicates, f"Messages identiques : {duplicates}"


def test_every_error_code_is_produced_somewhere():
    produced = {build(cls).error_code for cls in EXCEPTIONS} | HANDLER_CODES
    unused = set(ErrorCode) - produced
    assert not unused, f"Codes jamais renvoyés : {unused}"


def test_messages_raised_by_services_are_clean_and_consistent():
    """Message passé à une exception dans le code : majuscule, point final,
    en anglais comme les autres, et un même message = un même code."""
    seen: dict[str, str] = {}
    for path in [*ROOT.glob("services/*.py"), *ROOT.glob("routes/*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id.endswith("Exception")
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                continue
            message, exc_name = node.args[0].value, node.func.id
            where = f"{path.name}:{node.lineno}"
            assert message[0].isupper() and message.endswith("."), where
            assert message.isascii(), f"{where} : message non anglais ?"
            assert seen.setdefault(message, exc_name) == exc_name, (
                f"{where} : « {message} » utilisé avec deux exceptions"
            )


@pytest.mark.parametrize("folder", ["services", "routes", "utils"])
def test_no_raw_http_exception_in_application_code(folder):
    """Une HTTPException brute renverrait {"detail"} sans error_code."""
    for path in (ROOT / folder).glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "HTTPException(" not in source, path.name
        assert "fastapi import HTTPException" not in source, path.name


# =========================
# Handlers : même format partout
# =========================


class Body(BaseModel):
    name: str

    @model_validator(mode="after")
    def check(self):
        if self.name == "bad":
            raise ValueError("Name is not allowed")
        return self


@pytest.fixture()
def client():
    app = FastAPI()

    @app.get("/app-error")
    def app_error():
        raise ce.RateLimitedException(7)

    @app.get("/boom")
    def boom():
        raise RuntimeError("secret internal detail")

    @app.get("/conflict")
    def conflict():
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    @app.post("/body")
    def body(payload: Body):
        return payload

    @app.get("/items/{item_id}")
    def item(item_id: int):
        return {"id": item_id}

    register_exception_handlers(app)
    return TestClient(app, raise_server_exceptions=False)


def assert_contract(res, status, code):
    assert res.status_code == status
    body = res.json()
    assert set(body) == {"error_code", "detail"}, body
    assert body["error_code"] == code.value
    assert isinstance(body["detail"], str) and body["detail"]
    return body["detail"]


def test_app_exception_keeps_code_message_and_headers(client):
    res = client.get("/app-error")
    assert_contract(res, 429, ErrorCode.RATE_LIMITED)
    assert res.headers["Retry-After"] == "7"


def test_unknown_route_and_wrong_method(client):
    assert_contract(client.get("/nope"), 404, ErrorCode.NOT_FOUND)
    assert_contract(client.delete("/items/1"), 405, ErrorCode.METHOD_NOT_ALLOWED)


def test_unexpected_error_hides_internal_details(client):
    detail = assert_contract(client.get("/boom"), 500, ErrorCode.INTERNAL_ERROR)
    assert "secret" not in detail


def test_unanticipated_db_conflict_is_409(client):
    detail = assert_contract(client.get("/conflict"), 409, ErrorCode.CONFLICT)
    assert "duplicate key" not in detail


class PgError(Exception):
    """Erreur psycopg2 avec son code PostgreSQL."""

    def __init__(self, pgcode):
        super().__init__("secret host 10.0.0.1")
        self.pgcode = pgcode


def call_with_db_error(error: DBAPIError):
    app = FastAPI()

    @app.get("/db")
    def db():
        raise error

    register_exception_handlers(app)
    return TestClient(app, raise_server_exceptions=False).get("/db")


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("SELECT", {}, PgError(None)),  # connexion refusée
        OperationalError("SELECT", {}, PgError("08006")),  # connexion perdue
        OperationalError("SELECT", {}, PgError("57P01")),  # arrêt de PostgreSQL
        OperationalError("SELECT", {}, PgError("57P03")),  # démarrage en cours
        OperationalError("SELECT", {}, PgError("53300")),  # trop de connexions
        InterfaceError("SELECT", {}, PgError(None), connection_invalidated=True),
    ],
)
def test_database_unavailable_is_503(error):
    detail = assert_contract(
        call_with_db_error(error), 503, ErrorCode.DATABASE_UNAVAILABLE
    )
    assert "secret" not in detail


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("UPDATE", {}, PgError("40P01")),  # deadlock
        OperationalError("SELECT", {}, PgError("57014")),  # requête annulée
        ProgrammingError("SELECT", {}, PgError("42P01")),  # table absente
    ],
)
def test_other_database_errors_stay_500(error):
    detail = assert_contract(call_with_db_error(error), 500, ErrorCode.INTERNAL_ERROR)
    assert "secret" not in detail


def test_refused_postgres_connection_is_503():
    """Vrai pilote psycopg2, sur un port où rien n'écoute."""
    engine = create_engine("postgresql://user:pass@127.0.0.1:1/none")
    with pytest.raises(OperationalError) as caught, engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    assert_contract(
        call_with_db_error(caught.value), 503, ErrorCode.DATABASE_UNAVAILABLE
    )


def test_validation_errors(client):
    detail = assert_contract(
        client.post("/body", json={"name": "bad"}), 422, ErrorCode.VALIDATION_ERROR
    )
    assert detail == "Invalid request: Name is not allowed"  # sans "Value error,"

    detail = assert_contract(
        client.post("/body", json={}), 422, ErrorCode.VALIDATION_ERROR
    )
    assert detail.startswith("Invalid value for 'name'")

    assert_contract(
        client.post("/body", content=b"{not json"), 422, ErrorCode.VALIDATION_ERROR
    )
    assert_contract(client.get("/items/abc"), 422, ErrorCode.VALIDATION_ERROR)


def test_real_app_registers_the_handlers():
    """L'app réelle enregistre bien les mêmes handlers."""
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "register_exception_handlers(app)" in source
