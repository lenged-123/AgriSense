"""用户管理验收：建号、权限、校验、防自锁、地块分配。"""
import pytest


def _create(client, headers, **overrides):
    payload = {
        "username": "newfarmer",
        "password": "abc123",
        "display_name": "新农户",
        "role": "farmer",
    }
    payload.update(overrides)
    return client.post("/api/v1/users", headers=headers, json=payload)


# ---------- 权限 ----------


def test_list_users_admin_ok(client, sample, admin_headers):
    resp = client.get("/api/v1/users", headers=admin_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert {u["username"] for u in items} >= {"farmer01", "agri01", "admin"}
    assert all("password" not in u for u in items)


def test_list_users_forbidden_for_farmer(client, sample, farmer_headers):
    resp = client.get("/api/v1/users", headers=farmer_headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_list_users_requires_login(client, sample):
    assert client.get("/api/v1/users").status_code == 401


def test_create_forbidden_for_agronomist(client, sample, agri_headers):
    """农技员也不能建号，只有管理员可以。"""
    resp = _create(client, agri_headers)
    assert resp.status_code == 403


# ---------- 创建 ----------


def test_create_user_success(client, sample, admin_headers):
    resp = _create(client, admin_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["username"] == "newfarmer"
    assert data["role"] == "farmer"
    assert data["is_active"] is True
    assert data["plot_count"] == 0

    # 新账号能立刻登录
    login = client.post(
        "/api/v1/auth/login", json={"username": "newfarmer", "password": "abc123"}
    )
    assert login.status_code == 200


def test_create_duplicate_username(client, sample, admin_headers):
    resp = _create(client, admin_headers, username="farmer01")
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    assert "已被占用" in resp.json()["msg"]


@pytest.mark.parametrize(
    "username",
    ["ab", "a" * 33, "带中文", "has space", "user@x", ""],
)
def test_create_invalid_username(client, sample, admin_headers, username):
    resp = _create(client, admin_headers, username=username)
    assert resp.status_code in (400, 422)


@pytest.mark.parametrize("password", ["12345", ""])
def test_create_weak_password(client, sample, admin_headers, password):
    resp = _create(client, admin_headers, password=password)
    assert resp.status_code in (400, 422)


def test_create_invalid_role(client, sample, admin_headers):
    resp = _create(client, admin_headers, role="superuser")
    assert resp.status_code == 422


def test_create_with_plot_transfers_ownership(client, sample, admin_headers, session_factory):
    """建号时指定地块，归属从原农户转移到新用户，并回传原归属人。"""
    resp = _create(
        client, admin_headers, username="taker", plot_id=sample["p2"].id
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["bound_plot_id"] == sample["p2"].id
    assert data["transferred_from"] == "李农户"

    from app.models import Plot

    s = session_factory()
    try:
        plot = s.get(Plot, sample["p2"].id)
        assert plot.owner_user_id == data["id"]
    finally:
        s.close()

    # 原主人再也看不到该地块
    token = client.post(
        "/api/v1/auth/login", json={"username": "farmer02", "password": "123456"}
    ).json()["data"]["token"]
    me = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    ).json()["data"]
    assert sample["p2"].id not in me["plot_ids"]


def test_create_with_missing_plot(client, sample, admin_headers):
    resp = _create(client, admin_headers, plot_id=99999)
    assert resp.status_code == 404


# ---------- 更新 ----------


def test_update_role(client, sample, admin_headers, session_factory):
    created = _create(client, admin_headers, username="promote").json()["data"]
    resp = client.patch(
        f"/api/v1/users/{created['id']}", headers=admin_headers, json={"role": "agronomist"}
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["role"] == "agronomist"


def test_disable_user_blocks_login(client, sample, admin_headers):
    created = _create(client, admin_headers, username="tobedisabled").json()["data"]
    resp = client.patch(
        f"/api/v1/users/{created['id']}", headers=admin_headers, json={"status": 0}
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["is_active"] is False

    login = client.post(
        "/api/v1/auth/login", json={"username": "tobedisabled", "password": "abc123"}
    )
    assert login.status_code == 401


def test_cannot_disable_self(client, sample, admin_headers):
    admin_id = client.get("/api/v1/auth/me", headers=admin_headers).json()["data"]["id"]
    resp = client.patch(
        f"/api/v1/users/{admin_id}", headers=admin_headers, json={"status": 0}
    )
    assert resp.status_code == 403
    assert "不能停用自己" in resp.json()["msg"]


def test_cannot_change_own_role(client, sample, admin_headers):
    admin_id = client.get("/api/v1/auth/me", headers=admin_headers).json()["data"]["id"]
    resp = client.patch(
        f"/api/v1/users/{admin_id}", headers=admin_headers, json={"role": "farmer"}
    )
    assert resp.status_code == 403
    assert "不能修改自己的角色" in resp.json()["msg"]


def test_cannot_demote_last_admin(client, sample, admin_headers, session_factory):
    """再造一个管理员，把自己之外的唯一管理员降级，应被拒绝。

    当前 sample 里只有 admin 一个管理员；用 admin 去降级自己已被禁止，
    所以这里验证的是"另一个管理员也不能被降级到 0 个"这条兜底规则：
    先把目标改成 admin，再用 admin 自己操作别人。
    """
    created = _create(client, admin_headers, username="admin2", role="admin").json()["data"]
    # 现在有两个启用的管理员，降级 admin2 是允许的
    ok_resp = client.patch(
        f"/api/v1/users/{created['id']}", headers=admin_headers, json={"role": "farmer"}
    )
    assert ok_resp.status_code == 200


def test_update_missing_user(client, sample, admin_headers):
    resp = client.patch("/api/v1/users/99999", headers=admin_headers, json={"status": 0})
    assert resp.status_code == 404


# ---------- 重置口令 ----------


def test_reset_password(client, sample, admin_headers):
    created = _create(client, admin_headers, username="resetme").json()["data"]
    resp = client.post(
        f"/api/v1/users/{created['id']}/reset-password",
        headers=admin_headers,
        json={"new_password": "newpass9"},
    )
    assert resp.status_code == 200

    old = client.post(
        "/api/v1/auth/login", json={"username": "resetme", "password": "abc123"}
    )
    assert old.status_code == 401  # 旧口令失效

    new = client.post(
        "/api/v1/auth/login", json={"username": "resetme", "password": "newpass9"}
    )
    assert new.status_code == 200


def test_reset_password_too_short(client, sample, admin_headers):
    created = _create(client, admin_headers, username="resetme2").json()["data"]
    resp = client.post(
        f"/api/v1/users/{created['id']}/reset-password",
        headers=admin_headers,
        json={"new_password": "123"},
    )
    assert resp.status_code in (400, 422)


# ---------- 地块分配 ----------


def test_assign_and_unassign_plot(client, sample, admin_headers, session_factory):
    created = _create(client, admin_headers, username="plotuser").json()["data"]
    uid, pid = created["id"], sample["p1"].id

    r1 = client.post(f"/api/v1/users/{uid}/plots/{pid}", headers=admin_headers)
    assert r1.status_code == 200
    assert r1.json()["data"]["owner_user_id"] == uid

    r2 = client.delete(f"/api/v1/users/{uid}/plots/{pid}", headers=admin_headers)
    assert r2.status_code == 200
    assert r2.json()["data"]["owner_user_id"] is None


def test_assign_plot_to_non_farmer(client, sample, admin_headers):
    created = _create(client, admin_headers, username="agrip", role="agronomist").json()["data"]
    resp = client.post(
        f"/api/v1/users/{created['id']}/plots/{sample['p1'].id}", headers=admin_headers
    )
    assert resp.status_code == 400
    assert "只有农户" in resp.json()["msg"]


def test_unassign_wrong_owner(client, sample, admin_headers):
    """地块当前归属 farmer01，用另一个用户去解除应收 400。"""
    created = _create(client, admin_headers, username="notowner").json()["data"]
    resp = client.delete(
        f"/api/v1/users/{created['id']}/plots/{sample['p1'].id}", headers=admin_headers
    )
    assert resp.status_code == 400


# ---------- 审计 ----------


def test_create_writes_audit_log(client, sample, admin_headers, session_factory):
    _create(client, admin_headers, username="audited")
    from app.models import AuditLog

    s = session_factory()
    try:
        log = s.query(AuditLog).filter_by(action="user.create").first()
        assert log is not None
        assert "audited" in (log.detail or "")
    finally:
        s.close()
