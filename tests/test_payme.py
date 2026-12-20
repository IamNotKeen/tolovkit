import asyncio
import base64
import json

import pytest

from conftest import basic
from tolovkit import SQLiteStore
from tolovkit.payme import TIMEOUT_MS, Payme

KEY = "test-key"
AUTH = basic("Paycom", KEY)


def call(payme, method, params, auth=AUTH, rid=1):
    body = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    return asyncio.run(payme.handle(body, auth))


def err(resp):
    return resp.get("error", {}).get("code")


@pytest.fixture
def payme(shop, store, clock):
    return Payme(shop, store, key=KEY, clock=clock)


def create(payme, clock, tid="t1", order="42", amount=15_000_000):
    return call(payme, "CreateTransaction",
                {"id": tid, "time": clock(), "amount": amount, "account": {"order_id": order}})


def test_auth_is_required(payme):
    assert err(call(payme, "CheckPerformTransaction", {}, auth=None)) == -32504
    assert err(call(payme, "CheckPerformTransaction", {}, auth=basic("Paycom", "wrong"))) == -32504
    assert err(call(payme, "CheckPerformTransaction", {}, auth="Basic %%%")) == -32504


def test_protocol_errors(payme):
    assert err(asyncio.run(payme.handle(b"{not json", AUTH))) == -32700
    assert err(asyncio.run(payme.handle(b"[]", AUTH))) == -32600
    r = call(payme, "Hack", {})
    assert err(r) == -32601 and r["error"]["data"] == "Hack"
    assert err(call(payme, "CreateTransaction", {"amount": 1})) in (-32600, -31050)


def test_check_perform(payme):
    ok = call(payme, "CheckPerformTransaction", {"amount": 15_000_000, "account": {"order_id": "42"}})
    assert ok["result"] == {"allow": True} and ok["id"] == 1
    assert err(call(payme, "CheckPerformTransaction", {"amount": 1, "account": {"order_id": "42"}})) == -31001
    missing = call(payme, "CheckPerformTransaction", {"amount": 15_000_000, "account": {"order_id": "999"}})
    assert err(missing) == -31050 and missing["error"]["data"] == "order_id"
    assert set(missing["error"]["message"]) == {"ru", "uz", "en"}
    # amount with tiyin: 1000.50 sum = 100050 tiyin
    assert "result" in call(payme, "CheckPerformTransaction", {"amount": 100_050, "account": {"order_id": "43"}})


def test_full_payment_flow(payme, shop, clock):
    r = create(payme, clock)["result"]
    assert r["state"] == 1 and r["transaction"] == "1"
    # Payme retries: same answer, no second transaction
    assert create(payme, clock)["result"] == r
    # another transaction for the same order while the first one is pending
    assert err(create(payme, clock, tid="t2")) == -31051
    assert err(call(payme, "CheckPerformTransaction", {"amount": 15_000_000, "account": {"order_id": "42"}})) == -31051

    clock.t += 5_000
    p = call(payme, "PerformTransaction", {"id": "t1"})["result"]
    assert p == {"transaction": "1", "perform_time": clock.t, "state": 2}
    assert shop.paid == [("42", "payme")]
    # repeated perform: same answer, delivered once
    clock.t += 1
    assert call(payme, "PerformTransaction", {"id": "t1"})["result"] == p
    assert shop.paid == [("42", "payme")]

    chk = call(payme, "CheckTransaction", {"id": "t1"})["result"]
    assert chk["state"] == 2 and chk["perform_time"] == p["perform_time"] and chk["reason"] is None
    # order is paid now: a new payment is refused
    assert err(create(payme, clock, tid="t3")) == -31051


def test_cancel_before_and_after_perform(payme, shop, clock):
    create(payme, clock)
    c = call(payme, "CancelTransaction", {"id": "t1", "reason": 3})["result"]
    assert c["state"] == -1 and c["cancel_time"] == clock.t
    assert call(payme, "CancelTransaction", {"id": "t1", "reason": 3})["result"] == c  # idempotent
    assert err(call(payme, "PerformTransaction", {"id": "t1"})) == -31008
    assert shop.cancelled == [("42", "payme")]

    create(payme, clock, tid="t2")
    call(payme, "PerformTransaction", {"id": "t2"})
    r = call(payme, "CancelTransaction", {"id": "t2", "reason": 5})["result"]
    assert r["state"] == -2
    assert call(payme, "CheckTransaction", {"id": "t2"})["result"]["reason"] == 5


def test_cannot_cancel_delivered_order(payme, shop, clock):
    create(payme, clock)
    call(payme, "PerformTransaction", {"id": "t1"})
    shop.delivered.add("42")
    assert err(call(payme, "CancelTransaction", {"id": "t1", "reason": 5})) == -31007
    assert call(payme, "CheckTransaction", {"id": "t1"})["result"]["state"] == 2


def test_timeout_cancels_with_reason_4(payme, shop, clock):
    create(payme, clock)
    clock.t += TIMEOUT_MS + 1
    assert err(call(payme, "PerformTransaction", {"id": "t1"})) == -31008
    chk = call(payme, "CheckTransaction", {"id": "t1"})["result"]
    assert chk["state"] == -1 and chk["reason"] == 4
    assert shop.paid == []
    # a request that was created by Payme too long ago is refused too
    r = call(payme, "CreateTransaction",
              {"id": "old", "time": clock.t - TIMEOUT_MS - 1, "amount": 15_000_000, "account": {"order_id": "42"}})
    assert err(r) == -31008


def test_unknown_transactions(payme):
    for m in ("PerformTransaction", "CancelTransaction", "CheckTransaction"):
        assert err(call(payme, m, {"id": "nope", "reason": 1})) == -31003


def test_statement(payme, clock):
    t0 = clock.t
    create(payme, clock)
    call(payme, "PerformTransaction", {"id": "t1"})
    rows = call(payme, "GetStatement", {"from": t0 - 1, "to": t0 + 1})["result"]["transactions"]
    assert len(rows) == 1 and rows[0]["id"] == "t1" and rows[0]["account"] == {"order_id": "42"}
    assert rows[0]["state"] == 2 and rows[0]["amount"] == 15_000_000
    assert call(payme, "GetStatement", {"from": 0, "to": 1})["result"]["transactions"] == []


def test_change_password(shop, store, clock):
    seen = []
    p = Payme(shop, store, key=KEY, clock=clock, on_password_change=seen.append)
    assert call(p, "ChangePassword", {"password": "new"})["result"] == {"success": True}
    assert seen == ["new"]
    assert err(call(p, "CheckTransaction", {"id": "x"})) == -32504  # old key no longer works
    assert err(call(p, "CheckTransaction", {"id": "x"}, auth=basic("Paycom", "new"))) == -31003
    assert err(call(Payme(shop, store, key=KEY), "ChangePassword", {"password": "x"})) == -32601


def test_internal_errors_are_hidden(store, clock):
    class Broken:
        async def get(self, order_id):
            raise RuntimeError("db is down")
    p = Payme(Broken(), store, key=KEY, clock=clock)
    r = call(p, "CheckPerformTransaction", {"amount": 1, "account": {"order_id": "42"}})
    assert err(r) == -32400 and "db is down" not in json.dumps(r)


def test_sqlite_store_survives_restart(tmp_path, shop, clock):
    db = str(tmp_path / "pay.sqlite3")
    create(Payme(shop, SQLiteStore(db), key=KEY, clock=clock), clock)
    again = Payme(shop, SQLiteStore(db), key=KEY, clock=clock)
    assert call(again, "PerformTransaction", {"id": "t1"})["result"]["state"] == 2
    assert call(again, "GetStatement", {"from": 0, "to": clock.t})["result"]["transactions"][0]["state"] == 2


def test_checkout_url():
    url = Payme.checkout_url("5e730e8e0b852a417aa49ceb", "42", 150000, return_url="https://shop.uz/ok")
    token = url.removeprefix("https://checkout.paycom.uz/")
    assert base64.b64decode(token).decode() == \
        "m=5e730e8e0b852a417aa49ceb;ac.order_id=42;a=15000000;l=ru;c=https://shop.uz/ok"
    assert Payme.checkout_url("m", "1", 1, test=True).startswith("https://test.paycom.uz/")
