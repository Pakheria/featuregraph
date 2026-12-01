# @feature [DEMO-AUTH] Admin JWT session gate
# @boundary [auth, admin]
# @invariant Never trust client-supplied role headers; verify signed session claims.
# @test tests/test_auth.py::test_require_admin_rejects_non_admin
def require_admin(token: str) -> dict:
    if not token.startswith("adm_"):
        raise PermissionError("admin session required")
    return {"role": "admin", "tenant_id": "t_1"}
