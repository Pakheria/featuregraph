import pytest
from api.auth import require_admin
from api.routes import export_users, health, post_charge


def test_post_charge_requires_admin():
    with pytest.raises(PermissionError):
        require_admin("usr_not_admin")

    admin = require_admin("adm_demo")
    res = post_charge(1500, "idem-route-1", admin=admin)
    assert res == {"tenant_id": "t_1", "charged_cents": 1500, "key": "idem-route-1"}


def test_health_is_public():
    assert health() == {"status": "ok"}


def test_export_users_returns_tenant():
    admin = require_admin("adm_demo")
    assert export_users(admin=admin) == {"tenant": "t_1", "users": []}
