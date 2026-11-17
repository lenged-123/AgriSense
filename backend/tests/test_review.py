"""识别人工复核验收。"""
import pytest


def _review(client, headers, media_id, label, note=None):
    body = {"reviewed_label": label}
    if note:
        body["note"] = note
    return client.patch(f"/api/v1/detections/{media_id}", headers=headers, json=body)


def test_review_success(client, sample, readings, agri_headers):
    resp = _review(client, agri_headers, readings["media"], "盆栽植物")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["status"] == "reviewed"
    assert data["reviewed_label"] == "盆栽植物"
    # 原始判定必须保留
    assert data["top_label"] == "potted plant"


def test_review_clears_need_review_flag(client, sample, readings, agri_headers, session_factory):
    from app.models import DetectionResult

    s = session_factory()
    try:
        result = s.query(DetectionResult).first()
        result.need_review = 1
        s.commit()
    finally:
        s.close()

    _review(client, agri_headers, readings["media"], "盆栽植物")

    s = session_factory()
    try:
        result = s.query(DetectionResult).first()
        assert result.need_review == 0
        assert result.status == "reviewed"
        assert result.reviewed_by is not None
        assert result.reviewed_at is not None
        assert result.top_label == "potted plant", "原始判定不能被覆盖"
    finally:
        s.close()


def test_review_forbidden_for_other_farmer(client, sample, readings, session_factory):
    token = client.post(
        "/api/v1/auth/login", json={"username": "farmer02", "password": "123456"}
    ).json()["data"]["token"]
    resp = _review(
        client, {"Authorization": f"Bearer {token}"}, readings["media"], "水稻"
    )
    assert resp.status_code == 403


def test_review_owner_can_review_own_plot(client, sample, readings, farmer_headers):
    """农户可以复核自己地块的识别结果。"""
    resp = _review(client, farmer_headers, readings["media"], "水稻")
    assert resp.status_code == 200


def test_review_missing_result(client, sample, readings, agri_headers):
    resp = _review(client, agri_headers, 999999, "水稻")
    assert resp.status_code == 404


@pytest.mark.parametrize("label", ["", "x" * 65])
def test_review_invalid_label(client, sample, readings, agri_headers, label):
    resp = _review(client, agri_headers, readings["media"], label)
    assert resp.status_code in (400, 422)


def test_review_requires_login(client, sample, readings):
    resp = client.patch(
        f"/api/v1/detections/{readings['media']}",
        json={"reviewed_label": "水稻"},
    )
    assert resp.status_code == 401


def test_detections_list_exposes_reviewed_label(client, sample, readings, agri_headers):
    _review(client, agri_headers, readings["media"], "盆栽植物")
    resp = client.get("/api/v1/detections", headers=agri_headers)
    item = resp.json()["data"]["items"][0]
    assert item["reviewed_label"] == "盆栽植物"
    assert item["status"] == "reviewed"
