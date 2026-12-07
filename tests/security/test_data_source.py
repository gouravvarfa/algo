"""Market data per person (Angel One or Sahi): the switch, the rule that real orders stay on Angel One, and the admin's Sahi key.
No broker is called: the engines are fakes and the Sahi token mint is replaced."""
import pytest

from app import data_source, main
from app.broker import api as broker_api
from app.ops import flags
from app.providers import sahi_client
from app.services import sahi_credential_store
from tests.security.helpers import PASSWORD, api, login, make_owner, make_user
from tests.test_sahi_data import FakeEngine, FakeInst


@pytest.fixture(autouse=True)
def _reset(monkeypatch, tmp_path):
    flags._cache = None
    broker_api._bad_pw.clear()
    data_source._cache.clear()
    monkeypatch.setattr(sahi_credential_store, "CREDENTIAL_PATH", tmp_path / "sahi_credentials.json")
    monkeypatch.setattr(data_source, "group", None)
    monkeypatch.setattr(main, "engine", None)
    yield
    flags._cache = None
    data_source._cache.clear()


def _user(db, new_client, name="trader", role="user"):
    u = make_user(db, name, role)
    c = new_client()
    assert login(c, u).status_code == 200
    return u, c


def _choose(db, uid, value):
    db.execute("INSERT INTO user_settings (user_id, key, value_json, updated_at) VALUES (?,?,?,0) "
               "ON CONFLICT(user_id, key) DO UPDATE SET value_json=excluded.value_json", (uid, "data_source", f'"{value}"'))
    db.commit()
    data_source._cache.clear()


def test_angel_one_is_the_default_and_sahi_needs_the_admins_key(db, new_client):
    u, c = _user(db, new_client)
    assert c.get("/api/me/data-source").json() == {"source": "angel", "sahi_available": False, "sahi_trading": False, "sahi_configured": False}
    assert api(c, "PUT", "/api/me/data-source", json={"source": "sahi"}).status_code == 503           # no engine at all
    g = data_source.EngineGroup(FakeEngine("angel"))
    data_source.group = g
    r = api(c, "PUT", "/api/me/data-source", json={"source": "sahi"})
    assert r.status_code == 409 and "admin" in r.json()["detail"]
    assert api(c, "PUT", "/api/me/data-source", json={"source": "dhan"}).status_code in (400, 422)


def test_switching_to_sahi_moves_the_nse_strategies_and_is_remembered(db, new_client):
    u, c = _user(db, new_client)
    g = data_source.EngineGroup(FakeEngine("angel"))
    g.sahi = FakeEngine("sahi")
    data_source.group = g
    for sym in ("RELIANCE", "GOLDTEN"):
        i = FakeInst(f"old-{sym}", u.id, sym)
        g.angel.instruments[i.id] = i
    r = api(c, "PUT", "/api/me/data-source", json={"source": "sahi"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "sahi" and [m["symbol"] for m in body["moved"]] == ["RELIANCE"] and body["kept"][0]["symbol"] == "GOLDTEN"
    assert c.get("/api/me/data-source").json()["source"] == "sahi"
    assert set(g.sahi.instruments) == {"sahi-RELIANCE"} and set(g.angel.instruments) == {"old-GOLDTEN"}
    assert api(c, "PUT", "/api/me/data-source", json={"source": "angel"}).json()["moved"][0]["symbol"] == "RELIANCE"


def test_a_person_on_sahi_trades_real_only_with_their_own_sahi_key(db, new_client):
    """Owner, 5 Dec 2026: a person who saves their own Sahi API key can turn REAL on; until then Sahi is charts (and paper) only."""
    from app.broker import sahi_keys
    u, c = _user(db, new_client)
    _choose(db, u.id, "sahi")
    r = api(c, "PUT", "/api/me/broker/mode", json={"mode": "real", "password": PASSWORD})
    assert r.status_code == 409 and "own Sahi API key" in r.json()["message"]
    sahi_keys.save(db, u.id, "pk_mine_1234", "sahi_sk_mine_secret", None)
    assert data_source.real_blocked_by_source(u.id, db) is None
    assert c.get("/api/me/sahi-key").json()["configured"] is True and "secret" not in c.get("/api/me/sahi-key").text
    _choose(db, u.id, "angel")
    assert data_source.real_blocked_by_source(u.id) is None


def test_a_person_in_real_mode_cannot_switch_to_sahi(db, new_client, monkeypatch):
    u, c = _user(db, new_client)
    g = data_source.EngineGroup(FakeEngine("angel"))
    g.sahi = FakeEngine("sahi")
    data_source.group = g
    i = FakeInst("old-RELIANCE", u.id, "RELIANCE")
    g.angel.instruments[i.id] = i
    from app.broker import store
    monkeypatch.setattr(store, "effective_mode", lambda r: "real")
    r = api(c, "PUT", "/api/me/data-source", json={"source": "sahi"})
    assert r.status_code == 409 and "REAL" in r.json()["detail"]
    assert set(g.angel.instruments) == {"old-RELIANCE"} and not g.sahi.instruments          # nothing moved


def test_only_a_developer_sets_the_sahi_key_it_is_checked_first_and_the_secret_never_comes_back(db, new_client, monkeypatch):
    owner = make_owner(db)
    c_owner = new_client()
    assert login(c_owner, owner).status_code == 200
    admin = make_user(db, "adm", "admin", created_by=owner.id)
    c_admin = new_client()
    assert login(c_admin, admin).status_code == 200
    body = {"key_id": "pk_abcdef123456", "secret": "sahi_sk_topsecret999", "totp_secret": "jbsw y3dp ehpk 3pxp"}
    assert api(c_admin, "PUT", "/api/admin/sahi", json=body).status_code == 403

    async def refuse(*a, **k):
        raise sahi_client.SahiApiError("Sahi login: HTTP 401 Unauthorized", 401)
    monkeypatch.setattr(sahi_client, "mint", refuse)
    r = api(c_owner, "PUT", "/api/admin/sahi", json=body)
    assert r.status_code == 400 and not sahi_credential_store.is_configured()

    seen = {}

    async def accept(key_id, secret, totp_secret=None, transport=None):
        seen.update(key_id=key_id, totp=totp_secret)
        return sahi_client.SahiToken("t", None)
    monkeypatch.setattr(sahi_client, "mint", accept)
    r = api(c_owner, "PUT", "/api/admin/sahi", json=body)
    assert r.status_code == 200, r.text
    assert seen == {"key_id": "pk_abcdef123456", "totp": "JBSWY3DPEHPK3PXP"}
    assert "topsecret" not in r.text and "JBSW" not in r.text and r.json()["configured"] and r.json()["key_id"] != body["key_id"]
    assert "topsecret" not in c_owner.get("/api/admin/sahi").text
    assert sahi_credential_store.get_credentials().secret == "sahi_sk_topsecret999"


def test_removing_the_key_sends_everybody_back_to_angel_one(db, new_client):
    owner = make_owner(db)
    c_owner = new_client()
    assert login(c_owner, owner).status_code == 200
    u = make_user(db, "trader2", "user")
    sahi_credential_store.save_credentials(sahi_credential_store.SahiCredentials(key_id="pk_abcdef123456", secret="sahi_sk_x123456789"))
    g = data_source.EngineGroup(FakeEngine("angel"))
    g.sahi = FakeEngine("sahi")

    async def stop():
        return None
    g.sahi.stop = stop
    data_source.group = g
    _choose(db, u.id, "sahi")
    i = FakeInst("s-RELIANCE", u.id, "RELIANCE")
    g.sahi.instruments[i.id] = i
    r = api(c_owner, "DELETE", "/api/admin/sahi")
    assert r.status_code == 200, r.text
    assert g.sahi is None and "angel-RELIANCE" in g.angel.instruments and not sahi_credential_store.is_configured()
    assert data_source.source_of(u.id) == "angel"


def test_the_developer_sahi_panel_shows_status_but_never_the_secret(db, new_client):
    owner = make_owner(db)
    c_owner = new_client()
    assert login(c_owner, owner).status_code == 200
    u, c_user = _user(db, new_client)
    assert c_user.get("/api/dev/sahi").status_code == 403                             # developer panel only
    sahi_credential_store.save_credentials(sahi_credential_store.SahiCredentials(key_id="pk_abcdef123456", secret="sahi_sk_topsecret999", totp_secret="JBSWY3DPEHPK3PXP"))
    g = data_source.EngineGroup(FakeEngine("angel"))
    g.sahi = FakeEngine("sahi")
    data_source.group = g
    _choose(db, u.id, "sahi")
    i = FakeInst("s-RELIANCE", u.id, "RELIANCE")
    i.trading_symbol = "RELIANCE29DEC26F"
    g.sahi.instruments[i.id] = i
    g.sahi.snapshots[i.id] = {"ltp": 1341.6, "latest_top": 1383.4, "latest_bottom": 1335.7, "position": None, "candles": [1, 2, 3], "updated_at": "2026-12-05 10:00"}
    r = c_owner.get("/api/dev/sahi")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["engine_running"] and d["key"]["configured"] and d["users"] == [{"username": "trader", "strategies": 1}]
    s = d["strategies"][0]
    assert (s["owner"], s["symbol"], s["ltp"], s["candles"], s["position"]) == ("trader", "RELIANCE", 1341.6, 3, None)
    assert "topsecret" not in r.text and "JBSWY3DP" not in r.text and "pk_abcdef123456" not in r.text
    assert api(c_owner, "POST", "/api/dev/sahi/probe").status_code == 409              # the fake engine has no Sahi client: says so, sends nothing


def test_the_market_bar_comes_from_sahi_for_a_person_on_sahi(db, new_client):
    u, c = _user(db, new_client)

    class Bar(FakeEngine):
        def __init__(self, name, source):
            super().__init__(name)
            self.source = source
            self._ticker_indices = {"NIFTY": ("NSE", "S10854" if source == "sahi" else "99926000", "NIFTY 50")}

        def ticker(self):
            return [{"key": "NIFTY", "token": self._ticker_indices["NIFTY"][1]}]
    g = data_source.EngineGroup(Bar("angel", "angel"))
    g.sahi = Bar("sahi", "sahi")
    data_source.group = g
    main.engine = g
    assert c.get("/api/market/ticker").json()["source"] == "angel"
    _choose(db, u.id, "sahi")
    body = c.get("/api/market/ticker").json()
    assert body["source"] == "sahi" and body["items"][0]["token"] == "S10854"
    _choose(db, u.id, "angel")
    assert c.get("/api/market/ticker").json()["items"][0]["token"] == "99926000"


def test_an_open_gold_position_does_not_stop_a_switch_but_an_nse_one_does(db, new_client):
    """Gold / silver stay on Angel One whatever the source, so only an NSE / NFO real position blocks the switch (owner, 6 Dec 2026)."""
    u, c = _user(db, new_client)
    g = data_source.EngineGroup(FakeEngine("angel"))
    g.sahi = FakeEngine("sahi")
    data_source.group = g
    g.angel.real = type("RT", (), {"has_open": lambda self, c, uid: ["GOLDTEN"]})()
    assert api(c, "PUT", "/api/me/data-source", json={"source": "sahi"}).status_code == 200
    api(c, "PUT", "/api/me/data-source", json={"source": "angel"})
    g.angel.real = type("RT", (), {"has_open": lambda self, c, uid: ["GOLDTEN", "DLF"]})()
    r = api(c, "PUT", "/api/me/data-source", json={"source": "sahi"})
    assert r.status_code == 409 and "DLF" in r.json()["detail"] and "GOLDTEN" not in r.json()["detail"]
