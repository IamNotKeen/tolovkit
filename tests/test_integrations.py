import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import basic
from tolovkit import Click, Payme
from tolovkit.click import sign
from tolovkit.integrations.aiogram import pay_keyboard
from tolovkit.integrations.fastapi import payment_router


def test_fastapi_routes(shop, store, clock):
    app = FastAPI()
    app.include_router(payment_router(payme=Payme(shop, store, key="k", clock=clock),
                                      click=Click(shop, store, service_id="5", secret_key="s", clock=clock)))
    c = TestClient(app)
    r = c.post("/payments/payme", content=json.dumps({"id": 3, "method": "CheckPerformTransaction",
                                                      "params": {"amount": 15_000_000, "account": {"order_id": "42"}}}),
               headers={"Authorization": basic("Paycom", "k")})
    assert r.status_code == 200 and r.json() == {"jsonrpc": "2.0", "id": 3, "result": {"allow": True}}
    assert c.post("/payments/payme", content=b"{}").json()["error"]["code"] == -32504
    f = {"click_trans_id": "1", "service_id": "5", "merchant_trans_id": "42", "amount": "150000", "action": "0",
         "sign_time": "2026-12-20 20:00:00", "error": "0"}
    f["sign_string"] = sign(f, "s", complete=False)
    assert c.post("/payments/click", data=f).json()["error"] == 0


def test_pay_keyboard():
    kb = pay_keyboard({"payme": "https://checkout.paycom.uz/x", "click": "https://my.click.uz/y", "none": ""})
    assert [row[0].text for row in kb.inline_keyboard] == ["Payme", "Click"]
