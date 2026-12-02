from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services import rotation as svc
from app.services.common import now_iso, row_dict

router = APIRouter(tags=["凭证匣"])


class IssueIn(BaseModel):
    device_id: int
    session_id: int
    ssid: str = "home-edge"


@router.get("/凭证匣")
def list_creds():
    with db() as conn:
        return [row_dict(r) for r in conn.execute("SELECT * FROM credentials ORDER BY id DESC").fetchall()]


@router.post("/凭证匣/下发")
def issue_cred(body: IssueIn):
    with db() as conn:
        s = conn.execute("SELECT * FROM join_sessions WHERE id=?", (body.session_id,)).fetchone()
        if not s:
            raise HTTPException(404, "会话不存在")
        if s["device_id"] != body.device_id:
            raise HTTPException(400, "会话与设备不匹配")
        if s["status"] not in ("开闸中", "握手中"):
            raise HTTPException(409, "会话未开闸，拒下发")
        ver = (
            conn.execute(
                "SELECT COALESCE(MAX(token_ver),0)+1 AS v FROM credentials WHERE device_id=?",
                (body.device_id,),
            ).fetchone()["v"]
        )
        cur = conn.execute(
            "INSERT INTO credentials(device_id, session_id, ssid, token_ver, status, issued_at) VALUES (?,?,?,?,?,?)",
            (body.device_id, body.session_id, body.ssid, ver, "有效", now_iso()),
        )
        cid = cur.lastrowid
        conn.execute(
            "UPDATE join_sessions SET status='握手中', detail=? WHERE id=?",
            ("凭证已下发，待握手", body.session_id),
        )
        conn.execute(
            "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
            ("凭证", cid, f"有效·v{ver}·{body.ssid}", now_iso()),
        )
        return row_dict(conn.execute("SELECT * FROM credentials WHERE id=?", (cid,)).fetchone())


@router.get("/凭证匣/设备/{device_id}/有效计数")
def device_valid_counts(device_id: int):
    """两证有效计数分开核：逐行口径 + 有效计数 + 有效凭证 id 列表。"""
    with db() as conn:
        d = conn.execute("SELECT id FROM devices WHERE id=?", (device_id,)).fetchone()
        if not d:
            raise HTTPException(404, "设备不存在")
        return svc.valid_counts(conn, device_id)


@router.get("/凭证匣/{cred_id}/复核")
def check_cred(cred_id: int):
    """按凭证 id 再读：旧证还能不能算有效连网依据，读侧独立可复核。"""
    try:
        with db() as conn:
            return svc.check_cred(conn, cred_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
