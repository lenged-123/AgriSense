"""P2/P3 阶段验收：登录、令牌校验、数据范围隔离。"""
import pytest


def _login(client, username="farmer01", password="123456"):
    return client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )


def test_login_success(client, sample):
    resp = _login(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["token"]
    assert data["expires_in"] > 0
    assert data["user"]["role"] == "farmer"
    # 响应中不得出现口令或哈希
    assert "password" not in str(body).lower()


def test_login_wrong_password(client, sample):
    resp = _login(client, password="wrong")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40101


def test_login_unknown_user_same_message(client, sample):
    """用户名不存在与口令错误的提示必须一致，防止枚举用户名。"""
    r1 = _login(client, username="nobody", password="x")
    r2 = _login(client, username="farmer01", password="x")
    assert r1.status_code == r2.status_code == 401
    assert r1.json()["msg"] == r2.json()["msg"]


def test_login_disabled_user_rejected(client, sample):
    resp = _login(client, username="ghost", password="123456")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40101


@pytest.mark.parametrize("payload", [{}, {"username": ""}, {"username": "a"}])
def test_login_validation(client, sample, payload):
    resp = client.post("/api/v1/auth/login", json=payload)
    assert resp.status_code == 422 or resp.status_code == 400


def test_me_requires_token(client, sample):
    resp = client.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40101


def test_me_rejects_bad_token(client, sample):
    resp = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert resp.status_code == 401


def test_me_rejects_wrong_scheme(client, sample):
    resp = client.get("/api/v1/auth/me", headers={"Authorization": "Basic abc"})
    assert resp.status_code == 401


def test_me_returns_own_plots(client, sample):
    token = _login(client).json()["data"]["token"]
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["username"] == "farmer01"
    # 农户只应看到自己的地块
    assert data["plot_ids"] == [sample["p1"].id]


def test_me_agronomist_sees_all_plots(client, sample):
    token = _login(client, "agri01").json()["data"]["token"]
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    ids = resp.json()["data"]["plot_ids"]
    assert set(ids) == {sample["p1"].id, sample["p2"].id}


def test_login_updates_last_login(client, sample, session_factory):
    _login(client)
    from app.models import User

    s = session_factory()
    try:
        user = s.query(User).filter_by(username="farmer01").first()
        assert user.last_login_at is not None
    finally:
        s.close()
