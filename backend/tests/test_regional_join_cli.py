"""python -m app.cli.regional_join: a newly set-up town joins its host
(docs/design/regional-operations.md, "Part 2: town lifecycle").

It creates an updater token and an Open311 key that can read shared reports,
turns sharing and "host may operate" on, sets the front door URL, adds starter
services only to a town with none, prints one JSON line and nothing else on
stdout, and refuses (exit 3) to run twice. All names are fictional.
"""
import json
import logging

import pytest

pytest.importorskip("sqlalchemy.orm")
pytest.importorskip("aiosqlite")
models = pytest.importorskip("app.models")
join = pytest.importorskip("app.cli.regional_join")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.services import open311_keys, regional_transfers as T, upgrades as U  # noqa: E402

TABLES = ("User", "Department", "AuditLog", "UpdaterToken", "Open311ApiKey", "Open311Settings",
          "RegionalPartnership", "ServiceDefinition")
FRONTDOOR = "http://hub:8080"


@pytest.fixture
def role(monkeypatch):
    state = {"role": "member"}
    from app.core import config

    real = config.get_settings

    def fake():
        s = real()
        try:
            return s.model_copy(update={"regional_role": state["role"]})
        except AttributeError:
            s.regional_role = state["role"]
            return s

    monkeypatch.setattr(config, "get_settings", fake)
    return state


@pytest.fixture
async def factory(tmp_path, role, monkeypatch):
    from app.db import schema_features

    schema_features.reset()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'town.sqlite'}")
    async with engine.begin() as conn:
        for name in TABLES:
            await conn.run_sync(getattr(models, name).__table__.create)
        await conn.run_sync(models.service_departments.create)
        await conn.run_sync(models.user_departments.create)
    f = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    monkeypatch.setattr("app.db.session.SessionLocal", f)
    yield f
    await engine.dispose()
    schema_features.reset()


async def rows(factory, model):
    async with factory() as s:
        return (await s.execute(select(model))).scalars().all()


async def test_join_creates_the_token_key_and_switches(factory, caplog):
    caplog.set_level(logging.DEBUG)
    code, out = await join.run(FRONTDOOR, key_contact="IT@Lakemoor.example", starter_services=True)
    assert code == 0 and set(out) == {"updater_token", "api_key"}
    (tok,) = await rows(factory, models.UpdaterToken)
    assert tok.revoked_at is None and tok.token_hash == U.hash_token(out["updater_token"])
    (key,) = await rows(factory, models.Open311ApiKey)
    assert key.name == "Regional front door" and key.can_read_shared is True
    assert key.contact_email == "it@lakemoor.example" and key.key_hash == open311_keys.hash_key(out["api_key"])
    async with factory() as s:
        assert (await U.authenticate(s, out["updater_token"])) is not None
        assert (await open311_keys.authenticate(s, out["api_key"])) is not None
        assert (await open311_keys.read_settings(s)).share_with_partners is True
        p = await T.read_partnership(s)
    assert p.frontdoor_url == FRONTDOOR and p.host_operations is True
    assert p.sends_transfers is False and p.accepts_transfers is False
    services = await rows(factory, models.ServiceDefinition)
    assert [x.service_code for x in sorted(services, key=lambda x: x.display_order)] == [
        "POTHOLE", "STREETLIGHT", "STORM_DRAIN", "GRAFFITI", "MISSED_TRASH", "SIGN", "TREE", "OTHER"]
    (audit,) = await rows(factory, models.AuditLog)
    assert audit.event_type == "regional_join" and audit.details["starter_services"] == 8
    text = json.dumps(audit.details) + caplog.text
    assert out["updater_token"] not in text and out["api_key"] not in text


async def test_starter_services_only_where_there_are_none(factory):
    async with factory() as s:
        s.add(models.ServiceDefinition(service_code="POTHOLE", service_name="Pothole", is_active=True))
        await s.commit()
    code, _ = await join.run(FRONTDOOR, key_contact="it@lakemoor.example", starter_services=True)
    assert code == 0 and len(await rows(factory, models.ServiceDefinition)) == 1


async def test_no_starter_services_without_the_flag(factory):
    code, _ = await join.run(FRONTDOOR, key_contact="it@lakemoor.example")
    assert code == 0 and await rows(factory, models.ServiceDefinition) == []


async def test_a_second_run_creates_nothing(factory):
    assert (await join.run(FRONTDOOR, key_contact="it@lakemoor.example"))[0] == 0
    code, out = await join.run(FRONTDOOR, key_contact="it@lakemoor.example")
    assert code == 3 and "already joined" in out["error"] and "updater_token" not in out
    assert len(await rows(factory, models.UpdaterToken)) == 1 and len(await rows(factory, models.Open311ApiKey)) == 1


@pytest.mark.parametrize("existing", ["token", "key", "frontdoor"])
async def test_any_one_piece_already_there_stops_it(factory, existing):
    async with factory() as s:
        if existing == "token":
            _, prefix, digest = U.generate_token()
            s.add(models.UpdaterToken(token_prefix=prefix, token_hash=digest))
        elif existing == "key":
            _, prefix, digest = open311_keys.generate_key()
            s.add(models.Open311ApiKey(name="Regional front door", contact_email="a@b.example", key_prefix=prefix,
                                       key_hash=digest))
        else:
            s.add(models.RegionalPartnership(frontdoor_url="http://hub:8080", sends_transfers=False,
                                             accepts_transfers=False))
        await s.commit()
    code, _ = await join.run(FRONTDOOR, key_contact="it@lakemoor.example", starter_services=True)
    assert code == 3
    assert len(await rows(factory, models.Open311ApiKey)) == (1 if existing == "key" else 0)
    assert await rows(factory, models.ServiceDefinition) == []


async def test_refusals(factory, role):
    assert (await join.run("not a url", key_contact="it@lakemoor.example"))[0] == 2
    assert (await join.run(FRONTDOOR, key_contact="nobody"))[0] == 2
    assert (await join.run(FRONTDOOR, key_name=" ", key_contact="it@lakemoor.example"))[0] == 2
    role["role"] = "standalone"
    assert (await join.run(FRONTDOOR, key_contact="it@lakemoor.example"))[0] == 1
    assert await rows(factory, models.UpdaterToken) == []


def test_the_command_prints_one_json_line_and_nothing_else(monkeypatch, capsys):
    async def ok(*a, **k):
        print("noise from a library")
        return 0, {"updater_token": "pput_secret", "api_key": "pp311_secret"}

    monkeypatch.setattr(join, "run", ok)
    assert join.main(["--frontdoor-url", FRONTDOOR, "--starter-services"]) == 0
    out, err = capsys.readouterr()
    assert out.count("\n") == 1 and json.loads(out) == {"updater_token": "pput_secret", "api_key": "pp311_secret"}
    assert "noise" in err

    async def again(*a, **k):
        return 3, {"error": "already joined (updater token); nothing created"}

    monkeypatch.setattr(join, "run", again)
    assert join.main(["--frontdoor-url", FRONTDOOR]) == 3
    out, err = capsys.readouterr()
    assert out == "" and "already joined" in err

    async def boom(*a, **k):
        raise RuntimeError("pp311_secret")

    monkeypatch.setattr(join, "run", boom)
    assert join.main(["--frontdoor-url", FRONTDOOR]) == 1
    out, err = capsys.readouterr()
    assert out == "" and "secret" not in err and "RuntimeError" in err
    assert join.main([]) == 2
