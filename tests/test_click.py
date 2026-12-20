import asyncio
import hashlib

import pytest

from tolovkit.click import Click, sign

SECRET = "s3cret"


@pytest.fixture
def click(shop, store, clock):
    return Click(shop, store, service_id="555", secret_key=SECRET, clock=clock)


def form(action, **kw):
    f = {"click_trans_id": "9001", "service_id": "555", "click_paydoc_id": "1", "merchant_trans_id": "42",
         "amount": "150000", "action": str(action), "error": "0", "error_note": "Success",
         "sign_time": "2026-12-20 20:00:00"}
    f.update(kw)
    f["sign_string"] = sign(f, SECRET, complete=action == 1)
    return f


def run(click, f):
    return asyncio.run(click.handle(f))


def test_sign_matches_docs_formula():
    f = form(0)
    raw = "9001" + "555" + SECRET + "42" + "150000" + "0" + "2026-12-20 20:00:00"
    assert f["sign_string"] == hashlib.md5(raw.encode()).hexdigest()
    c = form(1, merchant_prepare_id="7")
    raw = "9001" + "555" + SECRET + "42" + "7" + "150000" + "1" + "2026-12-20 20:00:00"
    assert c["sign_string"] == hashlib.md5(raw.encode()).hexdigest()


def test_prepare_and_complete(click, shop):
    p = run(click, form(0))
    assert p["error"] == 0 and p["merchant_prepare_id"] == 1 and p["merchant_trans_id"] == "42"
    assert run(click, form(0)) == p  # retry gives the same prepare id
    c = run(click, form(1, merchant_prepare_id=str(p["merchant_prepare_id"])))
    assert c["error"] == 0 and c["merchant_confirm_id"] == 1
    assert shop.paid == [("42", "click")]
    again = run(click, form(1, merchant_prepare_id="1"))
    assert again["error"] == -4 and shop.paid == [("42", "click")]
    assert run(click, form(0, click_trans_id="9002"))["error"] == -4  # order already paid


def test_amount_with_kopecks(click):
    assert run(click, form(0, merchant_trans_id="43", amount="1000.50"))["error"] == 0
    assert run(click, form(0, merchant_trans_id="43", amount="1000.5", click_trans_id="9003"))["error"] == 0


def test_errors(click):
    bad = form(0)
    bad["sign_string"] = "0" * 32
    assert run(click, bad)["error"] == -1
    assert run(click, form(0, amount="1"))["error"] == -2
    assert run(click, form(5))["error"] == -3
    assert run(click, form(0, merchant_trans_id="999"))["error"] == -5
    assert run(click, form(1, merchant_prepare_id="77"))["error"] == -6
    assert run(click, form(0, service_id="1"))["error"] == -8
    missing = form(0)
    del missing["sign_time"]
    assert run(click, missing)["error"] == -8


def test_complete_must_match_prepare(click):
    run(click, form(0))
    assert run(click, form(1, merchant_prepare_id="1", click_trans_id="other"))["error"] == -6
    assert run(click, form(1, merchant_prepare_id="1", amount="1"))["error"] == -2


def test_click_cancel_releases_order(click, shop):
    run(click, form(0))
    r = run(click, form(1, merchant_prepare_id="1", error="-5017", error_note="Insufficient funds"))
    assert r["error"] == -9 and shop.cancelled == [("42", "click")] and shop.paid == []
    assert run(click, form(1, merchant_prepare_id="1"))["error"] == -9
    assert run(click, form(0))["error"] == -9


def test_pay_url():
    url = Click.pay_url(555, 777, "42", 150000, return_url="https://shop.uz/ok")
    assert url == ("https://my.click.uz/services/pay?service_id=555&merchant_id=777&amount=150000"
                   "&transaction_param=42&return_url=https%3A%2F%2Fshop.uz%2Fok")
