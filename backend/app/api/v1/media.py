"""图片文件访问。

不暴露静态目录：静态目录无法做权限校验，换个 ID 就能看别人家的地。
"""
from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from app.api.deps import CurrentUser, DbSession, ensure_plot_access
from app.core.config import settings
from app.core.errors import raise_not_found
from app.models.farm import Plot
from app.models.reading import MediaFile, SensorReading

router = APIRouter(prefix="/media", tags=["media"])

THUMB_MAX = 320
_THUMB_DIR = settings.media_path.parent / "thumbs"


def _make_thumb(source, media_id: int, cache_stamp: str):
    """生成并缓存缩略图。以 media id + 修改时间命名，源文件不变则复用。"""
    from PIL import Image

    _THUMB_DIR.mkdir(parents=True, exist_ok=True)
    target = _THUMB_DIR / f"{media_id}_{cache_stamp}.jpg"
    if target.exists():
        return target

    with Image.open(source) as img:
        img = img.convert("RGB")
        img.thumbnail((THUMB_MAX, THUMB_MAX))
        img.save(target, "JPEG", quality=80)
    return target


@router.get("/{media_id}/file")
def get_file(
    media_id: int,
    user: CurrentUser,
    db: DbSession,
    thumb: int = Query(0, ge=0, le=1),
):
    media = db.get(MediaFile, media_id)
    if media is None:
        raise_not_found("图片不存在")

    reading = db.get(SensorReading, media.reading_id)
    if reading is None:
        raise_not_found("图片关联记录不存在")
    plot = db.get(Plot, reading.plot_id)
    if plot is None:
        raise_not_found("图片所属地块不存在")

    # 权限校验在读取文件之前，无权时连文件都不打开
    ensure_plot_access(user, plot)

    source = settings.media_path / media.rel_path
    if not source.exists():
        raise_not_found("图片文件已丢失")

    if thumb:
        stamp = str(int(source.stat().st_mtime))
        cached = _make_thumb(source, media.id, stamp)
        return FileResponse(cached, media_type="image/jpeg")

    return FileResponse(source, media_type="image/jpeg")
