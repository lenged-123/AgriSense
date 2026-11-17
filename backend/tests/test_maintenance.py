"""P0 三条验收：改密码、识别补偿、数据清理。"""
import pytest

from datetime import timedelta

from app.core.timeutil import now, to_iso


# ---------- 1. 修改本人口令 ----------


def _change(client, headers, old, new):
    return client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"old_password": old, "new_password": new},
    )


def test_change_password_success(client, sample, farmer_headers):
    resp = _change(client, farmer_headers, "123456", "brandnew1")
    assert resp.status_code == 200
    assert resp.json()["data"]["changed"] is True

    assert client.post(
        "/api/v1/auth/login", json={"username": "farmer01", "password": "123456"}
    ).status_code == 401
    assert client.post(
        "/api/v1/auth/login", json={"username": "farmer01", "password": "brandnew1"}
    ).status_code == 200


def test_change_password_wrong_old(client, sample, farmer_headers):
    resp = _change(client, farmer_headers, "wrong-old", "brandnew1")
    assert resp.status_code == 400
    assert "原口令不正确" in resp.json()["msg"]


def test_change_password_same_as_old(client, sample, farmer_headers):
    resp = _change(client, farmer_headers, "123456", "123456")
    assert resp.status_code == 400
    assert "不能与原口令相同" in resp.json()["msg"]


def test_change_password_too_short(client, sample, farmer_headers):
    resp = _change(client, farmer_headers, "123456", "123")
    assert resp.status_code in (400, 422)


def test_change_password_requires_login(client, sample):
    resp = client.post(
        "/api/v1/auth/change-password",
        json={"old_password": "123456", "new_password": "abcdef1"},
    )
    assert resp.status_code == 401


def test_change_password_writes_audit(client, sample, farmer_headers, session_factory):
    _change(client, farmer_headers, "123456", "brandnew1")
    from app.models import AuditLog

    s = session_factory()
    try:
        assert s.query(AuditLog).filter_by(action="auth.change_password").count() == 1
    finally:
        s.close()


# ---------- 2. 识别补偿 ----------


def _set_status(session_factory, status, *, age_minutes=0):
    from app.models import DetectionResult

    s = session_factory()
    try:
        result = s.query(DetectionResult).first()
        result.status = status
        if age_minutes:
            result.created_at = to_iso(now() - timedelta(minutes=age_minutes))
        media_id = result.media_id
        s.commit()
        return media_id
    finally:
        s.close()


def test_retry_pending_retries_failed(session_factory, sample, readings, monkeypatch):
    from app.services import detect_service

    monkeypatch.setattr(detect_service, "SessionLocal", session_factory)
    called: list[int] = []
    monkeypatch.setattr(detect_service, "run_detection", lambda mid: called.append(mid))

    media_id = _set_status(session_factory, "failed")
    n = detect_service.retry_pending()

    assert n == 1
    assert called == [media_id]


def test_retry_pending_picks_stale_pending(session_factory, sample, readings, monkeypatch):
    """卡住超过 5 分钟的 pending 也要补偿（进程重启会留下这种记录）。"""
    from app.services import detect_service

    monkeypatch.setattr(detect_service, "SessionLocal", session_factory)
    called: list[int] = []
    monkeypatch.setattr(detect_service, "run_detection", lambda mid: called.append(mid))

    _set_status(session_factory, "pending", age_minutes=10)
    assert detect_service.retry_pending() == 1
    assert len(called) == 1


def test_retry_pending_ignores_fresh_pending(session_factory, sample, readings, monkeypatch):
    """刚入队的 pending 不能抢，否则会和正在跑的任务打架。"""
    from app.services import detect_service

    monkeypatch.setattr(detect_service, "SessionLocal", session_factory)
    called: list[int] = []
    monkeypatch.setattr(detect_service, "run_detection", lambda mid: called.append(mid))

    _set_status(session_factory, "pending", age_minutes=0)
    assert detect_service.retry_pending() == 0
    assert called == []


def test_retry_pending_ignores_done(session_factory, sample, readings, monkeypatch):
    from app.services import detect_service

    monkeypatch.setattr(detect_service, "SessionLocal", session_factory)
    called: list[int] = []
    monkeypatch.setattr(detect_service, "run_detection", lambda mid: called.append(mid))

    _set_status(session_factory, "done")
    assert detect_service.retry_pending() == 0


def test_retry_pending_respects_limit(session_factory, sample, readings, monkeypatch):
    from app.services import detect_service

    monkeypatch.setattr(detect_service, "SessionLocal", session_factory)
    called: list[int] = []
    monkeypatch.setattr(detect_service, "run_detection", lambda mid: called.append(mid))

    _set_status(session_factory, "failed")
    assert detect_service.retry_pending(limit=0) == 0


# ---------- 3. 数据清理 ----------


def test_purge_orphans_removes_unknown_file(readings, monkeypatch, session_factory):
    from app.services import retention_service
    from app.core.config import settings

    monkeypatch.setattr(retention_service, "SessionLocal", session_factory)

    orphan = settings.media_path / "2026/11/06/DEV-001/orphan.jpg"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"not-referenced")

    result = retention_service.purge_orphans(dry_run=False)

    assert result["orphan_files"] == 1
    assert not orphan.exists()


def test_purge_orphans_keeps_known_file(readings, monkeypatch, session_factory):
    from app.services import retention_service
    from app.core.config import settings
    from app.models import MediaFile

    monkeypatch.setattr(retention_service, "SessionLocal", session_factory)

    s = session_factory()
    try:
        rel = s.query(MediaFile).first().rel_path
    finally:
        s.close()
    known = settings.media_path / rel
    assert known.exists()

    result = retention_service.purge_orphans(dry_run=False)

    assert result["orphan_files"] == 0
    assert known.exists(), "有数据库记录的图片不能被删"


def test_purge_orphans_dry_run_keeps_files(readings, monkeypatch, session_factory):
    from app.services import retention_service
    from app.core.config import settings

    monkeypatch.setattr(retention_service, "SessionLocal", session_factory)
    orphan = settings.media_path / "orphan2.jpg"
    orphan.write_bytes(b"x")

    result = retention_service.purge_orphans(dry_run=True)

    assert result["orphan_files"] >= 1
    assert orphan.exists(), "dry_run 不应该动文件"


def test_purge_orphans_removes_stale_thumbs(readings, monkeypatch, session_factory):
    from app.services import retention_service
    from app.core.config import settings

    monkeypatch.setattr(retention_service, "SessionLocal", session_factory)
    thumb_dir = settings.media_path.parent / "thumbs"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    stale = thumb_dir / "999999_1.jpg"   # media_id 不存在
    stale.write_bytes(b"x")

    result = retention_service.purge_orphans(dry_run=False)

    assert result["stale_thumbs"] >= 1
    assert not stale.exists()


def _age_media(session_factory, days: int) -> str:
    """把唯一那张图的时间改老，用于测试归档。返回相对路径。"""
    from app.models import MediaFile

    s = session_factory()
    try:
        media = s.query(MediaFile).first()
        media.created_at = to_iso(now() - timedelta(days=days))
        rel = media.rel_path
        s.commit()
        return rel
    finally:
        s.close()


def test_archive_dry_run_does_not_move(readings, monkeypatch, session_factory):
    from app.services import retention_service
    from app.core.config import settings

    monkeypatch.setattr(retention_service, "SessionLocal", session_factory)
    rel = _age_media(session_factory, 90)
    source = settings.media_path / rel

    result = retention_service.archive_old_media(days=30, dry_run=True)

    assert result["candidates"] >= 1
    assert result["moved"] >= 1  # 统计上算"可移动"
    assert source.exists(), "dry_run 不能真移文件"


def test_archive_apply_moves_file(readings, monkeypatch, session_factory):
    from app.services import retention_service
    from app.core.config import settings

    monkeypatch.setattr(retention_service, "SessionLocal", session_factory)
    rel = _age_media(session_factory, 90)
    source = settings.media_path / rel

    result = retention_service.archive_old_media(days=30, dry_run=False)

    assert result["moved"] >= 1
    assert not source.exists()
    assert (settings.media_path.parent / "archive" / rel).exists()


def test_archive_keeps_recent_files(readings, monkeypatch, session_factory):
    """未超期的图片不能被归档。"""
    from app.services import retention_service
    from app.core.config import settings
    from app.models import MediaFile

    monkeypatch.setattr(retention_service, "SessionLocal", session_factory)

    s = session_factory()
    try:
        rel = s.query(MediaFile).first().rel_path
    finally:
        s.close()

    result = retention_service.archive_old_media(days=30, dry_run=False)

    assert result["moved"] == 0
    assert (settings.media_path / rel).exists()


# ---------- 运维接口 ----------


def test_retry_endpoint_admin_only(client, sample, readings, farmer_headers, admin_headers):
    assert client.post("/api/v1/system/retry-detection", headers=farmer_headers).status_code == 403
    assert client.post("/api/v1/system/retry-detection", headers=admin_headers).status_code == 200


def test_retention_endpoint_admin_only(client, sample, readings, farmer_headers, admin_headers):
    assert client.post("/api/v1/system/retention", headers=farmer_headers).status_code == 403
    resp = client.post("/api/v1/system/retention", headers=admin_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "orphans" in data and "archive" in data
    assert data["archive"]["dry_run"] is True
