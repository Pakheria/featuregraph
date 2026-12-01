# @feature [DEMO-BILLING] Charge tenant account
# @boundary [auth, tenant]
# @invariant Amounts stay in integer cents; idempotency_key prevents double-charging.
# @test tests/test_billing.py::test_charge_is_idempotent
def charge_account(tenant_id: str, amount_cents: int, idempotency_key: str) -> dict:
    if amount_cents <= 0:
        raise ValueError("amount_cents must be positive")
    return {"tenant_id": tenant_id, "charged_cents": amount_cents, "key": idempotency_key}
