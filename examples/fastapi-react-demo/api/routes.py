from api.auth import require_admin
from api.billing import charge_account


def Depends(fn):
    return fn


class _Router:
    def get(self, path: str):
        return lambda fn: fn

    def post(self, path: str):
        return lambda fn: fn


router = _Router()


# @feature [DEMO-HEALTH] Health check
# @boundary [public]
@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


# @feature [DEMO-CHARGE-ROUTE] Billing charge endpoint
# @test tests/test_routes.py::test_post_charge_requires_admin
@router.post("/billing/charge")
def post_charge(amount_cents: int, key: str, admin=Depends(require_admin)) -> dict:
    return charge_account(admin["tenant_id"], amount_cents, key)


# @feature [DEMO-EXPORT-ROUTE] Export users endpoint
@router.get("/admin/export-users")
def export_users(admin=Depends(require_admin)) -> dict:
    return {"tenant": admin["tenant_id"], "users": []}
