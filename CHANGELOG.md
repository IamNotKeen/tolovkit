# Changelog

## 0.1.0 (2026-12-20)

- Payme Merchant API: all methods, 12-hour timeout with reason 4, idempotent retries, GetStatement, ChangePassword.
- Click SHOP API: Prepare and Complete with MD5 signature check and the full error table.
- `SQLiteStore` and `MemoryStore`, a six-method `Store` interface for your own database.
- FastAPI router and aiogram pay buttons.
- Checkout links for Payme and Click.
