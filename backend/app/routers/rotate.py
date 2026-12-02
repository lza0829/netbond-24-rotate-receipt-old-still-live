from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services import rotation as svc
from app.services.common import row_dict

router = APIRouter(tags=["轮换口"])


class RotateIn(BaseModel):
    device_id: int
    ssid: str = "home-edge-new"
    grace_minutes: int = Field(default=svc.DEFAULT_GRACE_MINUTES, ge=1, le=10080)


class JobIn(BaseModel):
    job_id: int


class GraceIn(BaseModel):
    cred_id: int | None = None


def _raise(e: Exception) -> None:
    if isinstance(e, LookupError):
        raise HTTPException(404, str(e))
    if isinstance(e, PermissionError):
        raise HTTPException(409, str(e))
    if isinstance(e, ValueError):
        raise HTTPException(400, str(e))
    raise HTTPException(500, str(e))


@router.get("/轮换口")
def list_jobs():
    with db() as conn:
        from app.services.ver_merge import collapsed_versions
        collapsed_versions(conn)
        return [row_dict(r) for r in conn.execute("SELECT * FROM rotate_jobs ORDER BY id DESC").fetchall()]


@router.get("/轮换口/{job_id}")
def get_job(job_id: int):
    with db() as conn:
        row = conn.execute("SELECT * FROM rotate_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "轮换任务不存在")
        return row_dict(row)


@router.post("/轮换口/开轮换")
def start_rotate(body: RotateIn):
    """第一段：落「在途」job 与「待挂」新证，旧证不动。"""
    try:
        with db() as conn:
            return svc.start_rotate(conn, body.device_id, body.ssid, body.grace_minutes)
    except Exception as e:  # noqa: BLE001
        _raise(e)


@router.post("/轮换口/提交")
def commit_rotate(body: JobIn):
    """第二段：成功提交。即废/宽限在此分叉旧证命运。"""
    try:
        with db() as conn:
            return svc.commit_rotate(conn, body.job_id)
    except Exception as e:  # noqa: BLE001
        _raise(e)


@router.post("/轮换口/打断")
def abort_rotate(body: JobIn):
    """半截打断：整体退到点轮换前，新证删除、旧证仍有效、留回退痕。"""
    try:
        with db() as conn:
            return svc.abort_rotate(conn, body.job_id)
    except Exception as e:  # noqa: BLE001
        _raise(e)


@router.post("/轮换口/关闭宽限")
def close_grace(body: GraceIn):
    """宽限关闭：到期（或指定）宽限旧证收回失效。"""
    with db() as conn:
        return svc.close_grace(conn, body.cred_id)
