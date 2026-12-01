import pytest
from api.billing import charge_account


def test_charge_is_idempotent():
    first = charge_account("t_1", 2500, "idem-001")
    second = charge_account("t_1", 2500, "idem-001")
    assert first == second
    assert first["charged_cents"] == 2500


def test_charge_rejects_non_positive_amount():
    with pytest.raises(ValueError):
        charge_account("t_1", 0, "idem-002")
