"""数据保留与清理。

两级策略，风险递增：

1. ``purge_orphans()`` —— 删除磁盘上没有数据库记录的文件，以及已失效的缩略图。
   **零风险**：这些文件本来就没人引用（测试残留、写盘成功但事务回滚的图）。

2. ``archive_old_media(days)`` —— 把超期图片移到 ``data/archive/``，数据库记录保留。
   **默认 dry_run**，只报告不执行，需要显式传 ``dry_run=False`` 才动文件。

刻意不做 media 记录的物理删除：``detection_result`` 与 ``alert_event`` 都引用着它们，
删了历史就断了。真要释放空间，先归档、再人工确认。

为什么需要：实测媒体目录已 258 张 / 21MB，模拟端每 12 秒一张约 590MB/天，
不清理约 55 天写满磁盘，写满后上报会连续 500。
"""
import logging
import shutil
from datetime import timedelta

from app.core.config import settings
from app.core.timeutil import now, to_iso
from app.db.session import SessionLocal
from app.models.reading import MediaFile

logger = logging.getLogger(__name__)

DEFAULT_ARCHIVE_DAYS = 90


def _archive_dir():
    """必须运行时求值：settings.media_path 在测试中会被 monkeypatch。"""
    return settings.media_path.parent / "archive"


def _thumb_dir():
    return settings.media_path.parent / "thumbs"


def _known_media() -> tuple[set[str], set[int]]:
    db = SessionLocal()
    try:
        rows = db.query(MediaFile.id, MediaFile.rel_path).all()
    finally:
        db.close()
    return {row[1] for row in rows}, {row[0] for row in rows}


def purge_orphans(dry_run: bool = False) -> dict:
    """清理无人引用的图片与失效缩略图。"""
    rel_paths, media_ids = _known_media()

    orphan_files, orphan_bytes = 0, 0
    if settings.media_path.exists():
        for path in settings.media_path.rglob("*.jpg"):
            rel = path.relative_to(settings.media_path).as_posix()
            if rel in rel_paths:
                continue
            orphan_files += 1
            try:
                orphan_bytes += path.stat().st_size
                if not dry_run:
                    path.unlink()
            except OSError as exc:
                logger.warning("删除孤儿文件失败 %s: %s", path, exc)

    stale_thumbs, thumb_bytes = 0, 0
    if _thumb_dir().exists():
        for path in _thumb_dir().glob("*.jpg"):
            # 缩略图命名规则：{media_id}_{mtime}.jpg
            try:
                media_id = int(path.stem.split("_")[0])
            except (ValueError, IndexError):
                continue
            if media_id in media_ids:
                continue
            stale_thumbs += 1
            try:
                thumb_bytes += path.stat().st_size
                if not dry_run:
                    path.unlink()
            except OSError as exc:
                logger.warning("删除失效缩略图失败 %s: %s", path, exc)

    result = {
        "orphan_files": orphan_files,
        "orphan_bytes": orphan_bytes,
        "stale_thumbs": stale_thumbs,
        "thumb_bytes": thumb_bytes,
        "dry_run": dry_run,
    }
    if not dry_run and (orphan_files or stale_thumbs):
        logger.info("清理完成：孤儿 %s 个、失效缩略图 %s 个", orphan_files, stale_thumbs)
    return result


def archive_old_media(days: int = DEFAULT_ARCHIVE_DAYS, dry_run: bool = True) -> dict:
    """把超过 N 天的图片移到归档目录。数据库记录保留，只是文件挪走。"""
    cutoff = to_iso(now() - timedelta(days=days))
    db = SessionLocal()
    try:
        targets = [
            (m.id, m.rel_path)
            for m in db.query(MediaFile).filter(MediaFile.created_at < cutoff).all()
        ]
    finally:
        db.close()

    moved, moved_bytes, missing = 0, 0, 0
    for _media_id, rel in targets:
        src = settings.media_path / rel
        if not src.exists():
            missing += 1
            continue
        try:
            size = src.stat().st_size
            if not dry_run:
                dst = _archive_dir() / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
            moved += 1
            moved_bytes += size
        except OSError as exc:
            logger.warning("归档失败 %s: %s", src, exc)

    if not dry_run and moved:
        logger.info("归档 %s 张图片，释放 %s 字节", moved, moved_bytes)

    return {
        "cutoff": cutoff,
        "candidates": len(targets),
        "moved": moved,
        "missing_on_disk": missing,
        "bytes": moved_bytes,
        "dry_run": dry_run,
    }


def run_daily() -> dict:
    """每日例行：只做零风险的孤儿清理，并顺带报告可归档数量。"""
    result = purge_orphans(dry_run=False)
    result["archive_candidates"] = archive_old_media(dry_run=True)["candidates"]
    return result
