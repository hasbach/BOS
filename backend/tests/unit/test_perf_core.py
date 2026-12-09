"""Unit tests for PR 1 backend core per-request, DB pool, mailer, and auth optimizations."""

from __future__ import annotations

import dataclasses
import uuid
from concurrent.futures import Future
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from flask import Flask, g
from sqlalchemy.orm import Session

from app.config import Config, ConfigError
from app.core import db as db_mod
from app.core import idempotency, mailer, request_context, sessions
from app.core.permissions import Access, Role
from app.core.sessions import SessionRecord
from app.errors import ApiError
from app.services import accounts

STRONG_KEY = "k" * 32
DATABASE_URL = "postgresql+psycopg://user:pw@127.0.0.1:1/none"


def _session_record(
    *,
    user_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    last_seen_at: datetime | None = None,
) -> SessionRecord:
    now = datetime.now(UTC)
    return SessionRecord(
        id=uuid.uuid4(),
        user_id=user_id or uuid.uuid4(),
        tenant_id=tenant_id or uuid.uuid4(),
        operator_id=None,
        created_at=now - timedelta(hours=1),
        last_seen_at=last_seen_at or now,
        idle_expires_at=now + timedelta(days=30),
        absolute_expires_at=now + timedelta(days=90),
        user_agent="pytest",
        ip="127.0.0.1",
    )


def _base_config(*, testing: bool = True, mail_outbox_dir: str = "", smtp_host: str = "smtp.test") -> Config:
    return Config(
        secret_key=STRONG_KEY,
        database_url=DATABASE_URL,
        migration_database_url=DATABASE_URL,
        public_base_url="http://localhost:3000",
        cookie_secure=True,
        operator_emails=frozenset(),
        upload_dir="/data/uploads",
        smtp_host=smtp_host,
        smtp_port=587,
        smtp_user="",
        smtp_password="",
        smtp_from="BOS <no-reply@example.test>",
        testing=testing,
        mail_outbox_dir=mail_outbox_dir,
        environment="development" if mail_outbox_dir else "production",
    )


# ---- _load_user single-query tests --------------------------------------------------------------


def test_load_user_executes_single_joined_query(monkeypatch: pytest.MonkeyPatch) -> None:
    record = _session_record()
    store_id = uuid.uuid4()
    executed_sql: list[str] = []

    def fake_enter_tenant(_db: Any, _tenant_id: uuid.UUID) -> None:
        return None

    monkeypatch.setattr(request_context, "enter_tenant", fake_enter_tenant)

    row = SimpleNamespace(
        id=record.user_id,
        name="Lina",
        locale="en",
        roles=["sales"],
        all_stores=False,
        status="active",
        tenant_status="active",
        store_ids=[store_id],
    )
    fake_db = MagicMock()

    def fake_execute(stmt: Any, _params: Any = None) -> Any:
        executed_sql.append(str(stmt))
        result = MagicMock()
        result.one_or_none.return_value = row
        return result

    fake_db.execute.side_effect = fake_execute

    principal = request_context._load_user(fake_db, record)

    assert len(executed_sql) == 1
    assert "JOIN tenants" in executed_sql[0]
    assert "CASE WHEN u.all_stores" in executed_sql[0]
    assert principal.user_id == record.user_id
    assert principal.tenant_id == record.tenant_id
    assert principal.roles == frozenset({Role.SALES})
    assert principal.access.all_stores is False
    assert principal.access.store_ids == frozenset({store_id})


@pytest.mark.parametrize(
    ("tenant_status", "expected_code"),
    [("suspended", "business_suspended"), ("pending", "business_pending")],
)
def test_load_user_refuses_non_active_tenant_in_single_query(
    monkeypatch: pytest.MonkeyPatch, tenant_status: str, expected_code: str
) -> None:
    record = _session_record()
    monkeypatch.setattr(request_context, "enter_tenant", lambda _db, _tid: None)

    row = SimpleNamespace(
        id=record.user_id,
        name="Lina",
        locale="en",
        roles=["owner"],
        all_stores=True,
        status="active",
        tenant_status=tenant_status,
        store_ids=[],
    )
    fake_db = MagicMock()
    fake_db.execute.return_value.one_or_none.return_value = row

    with pytest.raises(ApiError) as raised:
        request_context._load_user(fake_db, record)

    assert raised.value.status == 403
    assert raised.value.code == expected_code
    assert fake_db.execute.call_count == 1


# ---- sessions.lookup single hash_token test -----------------------------------------------------


def test_sessions_lookup_hashes_token_once_even_on_touch_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    stale = now - timedelta(minutes=10)
    record = _session_record(last_seen_at=stale)
    hash_calls: list[str] = []

    def counting_hash(token: str) -> bytes:
        hash_calls.append(token)
        return b"hashed-token-bytes"

    monkeypatch.setattr(sessions, "hash_token", counting_hash)

    select_result = MagicMock()
    select_result.one_or_none.return_value = record
    update_result = MagicMock()
    update_result.one.return_value = dataclasses.replace(record, last_seen_at=now)

    fake_db = MagicMock()
    fake_db.execute.side_effect = [select_result, update_result]

    found = sessions.lookup(fake_db, "raw-secret-token", now=now)

    assert found is not None
    assert found.last_seen_at == now
    assert hash_calls == ["raw-secret-token"]
    assert fake_db.execute.call_count == 2


# ---- idempotency 3-state lookup tests -----------------------------------------------------------


def _make_idempotency_app(
    fake_db: MagicMock,
) -> tuple[Flask, request_context.UserPrincipal]:
    app = Flask(__name__)
    principal = request_context.UserPrincipal(
        session_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="User",
        locale="en",
        roles=frozenset({Role.OWNER}),
        access=Access(roles=frozenset({Role.OWNER}), all_stores=True, store_ids=frozenset()),
    )

    @app.post("/items")
    def create_item() -> tuple[dict[str, str], int]:
        g.principal = principal
        g.db = fake_db
        res = idempotency.idempotent(
            "item",
            create=lambda: (uuid.uuid4(), ({"created": "yes"}, 201)),
            replay=lambda rid: ({"replayed": str(rid)}, 200),
        )
        return res  # type: ignore[return-value]

    return app, principal


def test_idempotency_fresh_key_skips_delete_expired() -> None:
    executed: list[Any] = []
    fake_db = MagicMock(spec=Session)

    def fake_execute(stmt: Any, _params: Any = None) -> Any:
        executed.append(stmt)
        result = MagicMock()
        result.one_or_none.return_value = None
        return result

    fake_db.execute.side_effect = fake_execute
    fake_db.begin_nested.return_value.__enter__.return_value = None
    fake_db.begin_nested.return_value.__exit__.return_value = None

    app, _ = _make_idempotency_app(fake_db)
    resp = app.test_client().post(
        "/items", json={"name": "Widget"}, headers={"Idempotency-Key": "fresh-key-1"}
    )

    assert resp.status_code == 201
    assert idempotency._DELETE_EXPIRED not in executed
    assert executed == [idempotency._LOOKUP, idempotency._INSERT]


def test_idempotency_expired_key_runs_delete_expired() -> None:
    executed: list[Any] = []
    fake_db = MagicMock(spec=Session)
    expired_row = SimpleNamespace(
        request_hash=b"old",
        resource_type="item",
        resource_id=uuid.uuid4(),
        live=False,
    )

    def fake_execute(stmt: Any, _params: Any = None) -> Any:
        executed.append(stmt)
        result = MagicMock()
        result.one_or_none.return_value = expired_row
        return result

    fake_db.execute.side_effect = fake_execute
    fake_db.begin_nested.return_value.__enter__.return_value = None
    fake_db.begin_nested.return_value.__exit__.return_value = None

    app, _ = _make_idempotency_app(fake_db)
    resp = app.test_client().post(
        "/items", json={"name": "Widget"}, headers={"Idempotency-Key": "expired-key-1"}
    )

    assert resp.status_code == 201
    assert executed == [idempotency._LOOKUP, idempotency._DELETE_EXPIRED, idempotency._INSERT]


# ---- Config DB pool & make_engine tests ---------------------------------------------------------


def test_config_db_pool_defaults_and_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "BOS_ENVIRONMENT",
        "BOS_MAIL_OUTBOX_DIR",
        "BOS_MIGRATION_DATABASE_URL",
        "BOS_DB_POOL_SIZE",
        "BOS_DB_MAX_OVERFLOW",
        "BOS_DB_POOL_RECYCLE",
        "BOS_DB_POOL_TIMEOUT",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("BOS_DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("BOS_SECRET_KEY", STRONG_KEY)

    default_cfg = Config.from_env()
    assert (
        default_cfg.db_pool_size,
        default_cfg.db_max_overflow,
        default_cfg.db_pool_recycle,
        default_cfg.db_pool_timeout,
    ) == (10, 5, 1800, 10)

    monkeypatch.setenv("BOS_DB_POOL_SIZE", "20")
    monkeypatch.setenv("BOS_DB_MAX_OVERFLOW", "0")
    monkeypatch.setenv("BOS_DB_POOL_RECYCLE", "900")
    monkeypatch.setenv("BOS_DB_POOL_TIMEOUT", "15")

    custom_cfg = Config.from_env()
    assert (
        custom_cfg.db_pool_size,
        custom_cfg.db_max_overflow,
        custom_cfg.db_pool_recycle,
        custom_cfg.db_pool_timeout,
    ) == (20, 0, 900, 15)


@pytest.mark.parametrize(
    ("var", "bad_value"),
    [
        ("BOS_DB_POOL_SIZE", "0"),
        ("BOS_DB_MAX_OVERFLOW", "-1"),
        ("BOS_DB_POOL_RECYCLE", "abc"),
        ("BOS_DB_POOL_TIMEOUT", "0"),
    ],
)
def test_config_rejects_invalid_db_pool_values(
    monkeypatch: pytest.MonkeyPatch, var: str, bad_value: str
) -> None:
    monkeypatch.setenv("BOS_DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("BOS_SECRET_KEY", STRONG_KEY)
    monkeypatch.setenv(var, bad_value)

    with pytest.raises(ConfigError, match=var):
        Config.from_env()


def test_make_engine_passes_pool_args_and_prepare_threshold_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_create_engine(url: str, **kwargs: Any) -> Any:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return MagicMock()

    monkeypatch.setattr(db_mod, "create_engine", fake_create_engine)

    db_mod.make_engine(
        DATABASE_URL, pool_size=12, max_overflow=4, pool_recycle=600, pool_timeout=8
    )

    assert captured["url"] == DATABASE_URL
    kwargs = captured["kwargs"]
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["pool_size"] == 12
    assert kwargs["max_overflow"] == 4
    assert kwargs["pool_recycle"] == 600
    assert kwargs["pool_timeout"] == 8
    assert kwargs["hide_parameters"] is True
    assert kwargs["connect_args"]["prepare_threshold"] is None
    assert "force_custom_plan" in kwargs["connect_args"]["options"]


# ---- Mailer.send_async tests --------------------------------------------------------------------


def test_mailer_send_async_is_synchronous_in_testing_mode() -> None:
    cfg = _base_config(testing=True)
    m = mailer.Mailer(cfg, MagicMock())
    calls: list[str] = []
    m.send = lambda *a, **kw: (calls.append("sent") or True)  # type: ignore[method-assign]

    result = m.send_async("a@example.test", "Subj", "Body", tenant_id=uuid.uuid4(), purpose="test")

    assert result is None
    assert calls == ["sent"]


def test_mailer_send_async_offloads_real_smtp_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _base_config(testing=False, smtp_host="smtp.example.test")
    m = mailer.Mailer(cfg, MagicMock())
    m.send = lambda *a, **kw: True  # type: ignore[method-assign]

    submitted: list[tuple[Any, tuple[Any, ...], dict[str, Any]]] = []
    fake_future: Future[bool] = Future()
    fake_future.set_result(True)

    class _FakeExecutor:
        def submit(self, fn: Any, *args: Any, **kwargs: Any) -> Future[bool]:
            submitted.append((fn, args, kwargs))
            return fake_future

    monkeypatch.setattr(mailer, "_mail_executor", lambda: _FakeExecutor())

    tid = uuid.uuid4()
    fut = m.send_async("a@example.test", "Subj", "Body", tenant_id=tid, purpose="password_reset")

    assert fut is fake_future
    assert len(submitted) == 1
    assert submitted[0][1] == ("a@example.test", "Subj", "Body", None)
    assert submitted[0][2] == {"tenant_id": tid, "purpose": "password_reset"}


# ---- Blocked sign-in Argon2id short-circuit test ------------------------------------------------


def test_blocked_sign_in_skips_argon2_verify_password(monkeypatch: pytest.MonkeyPatch) -> None:
    app = Flask(__name__)
    fake_limiter = MagicMock()
    fake_limiter.sign_in_blocked.return_value = True
    monkeypatch.setattr(accounts.RateLimiter, "for_app", classmethod(lambda cls, _a: fake_limiter))

    fake_ctx = MagicMock()
    fake_ctx.__enter__.return_value = MagicMock()
    fake_ctx.__exit__.return_value = None
    monkeypatch.setattr(accounts, "transaction", lambda _eng: fake_ctx)

    verify_called = False

    def fail_if_called(*_args: Any, **_kwargs: Any) -> bool:
        nonlocal verify_called
        verify_called = True
        return False

    monkeypatch.setattr(accounts, "verify_password", fail_if_called)

    with app.app_context(), pytest.raises(ApiError) as raised:
        accounts.sign_in(MagicMock(), "user@example.test", "secret", ip="127.0.0.1", user_agent="")

    assert raised.value.status == 401
    assert raised.value.code == "invalid_credentials"
    assert verify_called is False
