"""P1 阶段验收：服务可启动、健康检查可用、统一响应包结构正确。"""
from unittest.mock import patch


def test_healthz_ok(client):
    """推理服务可达时整体状态为 ok。"""
    with patch("app.api.v1.system._probe_infer", return_value="ok"):
        resp = client.get("/api/v1/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 0
    assert body["msg"] == "ok"
    assert body["data"]["db"] == "ok"
    assert body["data"]["infer"] == "ok"
    assert body["data"]["status"] == "ok"
    assert "server_time" in body["data"]


def test_healthz_degraded_when_infer_down(client):
    """推理服务不可用时降级，但 HTTP 仍为 200。

    这是需求文档里的降级设计：业务与推理解耦，推理挂了业务不挂。
    """
    with patch("app.api.v1.system._probe_infer", return_value="down"):
        resp = client.get("/api/v1/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"]["status"] == "degraded"
    assert body["data"]["infer"] == "down"
    assert body["data"]["db"] == "ok"


def test_request_id_header_present(client):
    """每个响应都应带请求 ID，便于前后端对齐排查。"""
    resp = client.get("/api/v1/healthz")
    assert resp.headers.get("X-Request-ID")


def test_request_id_is_echoed(client):
    """客户端传入的请求 ID 应原样回显。"""
    resp = client.get("/api/v1/healthz", headers={"X-Request-ID": "trace-abc-123"})
    assert resp.headers["X-Request-ID"] == "trace-abc-123"


def test_unknown_path_returns_404(client):
    """不存在的路径返回 404，不应抛 500。"""
    resp = client.get("/api/v1/nope")
    assert resp.status_code == 404
