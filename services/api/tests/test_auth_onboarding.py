from tests.conftest import Api, add_member, make_business, register, uniq


def test_health(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    r = client.get("/health/ready").json()
    assert r["checks"]["database"] == "ok"


def test_register_login_refresh_logout(client):
    _token, email = register(client)
    r = client.post("/api/v1/auth/login", json={"email": email.upper(), "password": "Passw0rd!x"})
    assert r.status_code == 200
    tokens = r.json()
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}).json()
    assert me["user"]["email"] == email and me["memberships"] == []

    r2 = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r2.status_code == 200
    # refresh tokens rotate: the old one is no longer valid
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401

    new_access = r2.json()["access_token"]
    assert client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {new_access}"}).status_code == 200
    # session revoked -> access token rejected even though the JWT has not expired
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"}).status_code == 401


def test_weak_password_and_duplicate_email(client):
    r = client.post("/api/v1/auth/register", json={"full_name": "A B", "email": f"{uniq()}@x.com", "password": "12345678"})
    assert r.status_code == 422
    _, email = register(client)
    r = client.post("/api/v1/auth/register", json={"full_name": "A B", "email": email, "password": "Passw0rd!x"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


def test_login_lockout(client):
    _, email = register(client)
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"email": email, "password": "wrong-pass1"}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "Passw0rd!x"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "account_locked"


def test_unauthenticated_rejected(client):
    assert client.get("/api/v1/orgs/current").status_code == 401
    assert client.get("/api/v1/orgs/current", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_create_business_for_each_vertical(client):
    for bt, module in [("qsr", "recipes"), ("kirana", "batches"), ("restaurant", "kot"), ("retail", "variants")]:
        api = make_business(client, bt)
        org = api.get("/orgs/current")
        assert org["business_type"] == bt
        assert module in org["enabled_modules"]
        stores = api.get("/stores")
        assert len(stores) == 1 and stores[0]["code"] == "MAIN"
        me = api.get("/auth/me")
        assert me["role_code"] == "owner" and "sales.create" in me["permissions"]
    # verticals do not leak concepts: a retail shop has no recipes/tables
    retail = make_business(client, "retail")
    mods = retail.get("/orgs/current")["enabled_modules"]
    assert "recipes" not in mods and "tables" not in mods and "ingredients" not in mods


def test_unregistered_business_must_not_provide_gstin(client):
    token, _ = register(client)
    r = client.post(
        "/api/v1/orgs",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "X Shop", "business_type": "kirana", "gst_status": "unregistered", "gstin": "07AAAAA0000A1Z5"},
    )
    assert r.status_code == 422


def test_rbac_cashier_cannot_manage(kirana: Api):
    cashier = add_member(kirana, "cashier")
    me = cashier.get("/auth/me")
    assert me["role_code"] == "cashier"
    assert "sales.create" in me["permissions"] and "tax.configure" not in me["permissions"]
    cashier.patch("/orgs/current", {"name": "Hacked"}, expected=403)
    cashier.post("/stores", {"name": "Branch", "code": "B2"}, expected=403)
    cashier.get("/members", expected=403)
    # owner can
    kirana.post("/stores", {"name": "Branch 2", "code": "B2"}, expected=201)


def test_custom_role_and_store_restriction(kirana: Api):
    b2 = kirana.post("/stores", {"name": "Branch 2", "code": "B2"}, expected=201)
    kirana.post("/roles", {"code": "night_cashier", "name": "Night cashier", "permissions": ["sales.create"]}, expected=201)
    m = kirana.post(
        "/members",
        {
            "email": f"{uniq()}@x.com",
            "full_name": "Night",
            "role_code": "night_cashier",
            "store_ids": [b2["id"]],
            "temporary_password": "TempPassw0rd!",
        },
        expected=201,
    )
    assert m["store_ids"] == [b2["id"]]
    kirana.post("/roles", {"code": "bad", "name": "Bad", "permissions": ["nope.perm"]}, expected=422)


def test_platform_admin_role_does_not_grant_tenant_access(client, kirana: Api, admin_engine):
    from sqlalchemy import text

    token, email = register(client)
    with admin_engine.begin() as c:
        c.execute(text("UPDATE users SET platform_role='super_admin' WHERE email=:e"), {"e": email})
    r = client.get("/api/v1/orgs/current", headers={"Authorization": f"Bearer {token}", "X-Org-Id": kirana.org_id})
    assert r.status_code == 403


def test_business_profile_updates_are_validated(kirana: Api):
    org = kirana.patch("/orgs/current", {"city": "Pune", "timezone": "Asia/Kolkata", "financial_year_start_month": 1})
    assert org["city"] == "Pune" and org["financial_year_start_month"] == 1
    for bad in ({"timezone": "Mars/Base"}, {"name": None}, {"financial_year_start_month": 13}, {"phone": "12"}):
        kirana.patch("/orgs/current", bad, expected=422)
    store = kirana.get("/stores")[0]
    kirana.patch(f"/stores/{store['id']}", {"name": None}, expected=422)
    kirana.patch(f"/stores/{store['id']}", {"pincode": "000000"}, expected=422)


def test_change_password_and_profile(client, kirana: Api):
    cashier = add_member(kirana, "cashier")
    me = cashier.get("/auth/me")["user"]
    other = Api(
        client,
        client.post("/api/v1/auth/login", json={"email": me["email"], "password": "TempPassw0rd!"}).json()["access_token"],
    )
    body = {"current_password": "wrong-one-1", "new_password": "N3w-Passw0rd"}
    assert cashier.post("/auth/change-password", body, expected=422)["error"]["code"] == "wrong_password"
    cashier.post("/auth/change-password", {**body, "new_password": "short"}, expected=422)
    r = cashier.post("/auth/change-password", {**body, "current_password": "TempPassw0rd!"})
    assert "1 other session" in r["message"]
    other.get("/auth/me", expected=401)  # the other device was signed out
    cashier.get("/auth/me")  # this one stays signed in
    assert client.post("/api/v1/auth/login", json={"email": me["email"], "password": "TempPassw0rd!"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": me["email"], "password": "N3w-Passw0rd"}).status_code == 200
    user = cashier.patch("/auth/me", {"full_name": "Asha (counter)", "preferred_language": "hi"})
    assert user["full_name"] == "Asha (counter)" and user["preferred_language"] == "hi"
    cashier.patch("/auth/me", {"full_name": None}, expected=422)
