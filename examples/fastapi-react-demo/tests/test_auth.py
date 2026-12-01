import pytest
from api.auth import require_admin


def test_require_admin_rejects_non_admin():
    with pytest.raises(PermissionError):
        require_admin("usr_regular_token")


def test_require_admin_accepts_admin_token():
    session = require_admin("adm_valid_session")
    assert session["role"] == "admin"
    assert session["tenant_id"] == "t_1"
