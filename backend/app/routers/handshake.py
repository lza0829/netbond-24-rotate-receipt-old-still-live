from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import now_iso, row_dict
from app.services.ver_merge import VersionPinError, resolve_step_pin, require_unique_pin

router = APIRouter(tags=["握手轨"])


class StepIn(BaseModel):
    session_id: int
    ok: bool = True
    detail: str | None = None
    # 本步钉选的版本号：可传 token_ver / version / 「版本」任一种写法
    token_ver: int | None = None
    version: int | None = None
    版本: int | None = None

    def pin_version(self) -> int | None:
        if self.token_ver is not None:
            return self.token_ver
        if self.version is not None:
            return self.version
        return self.版本


def step_view(row: dict) -> dict:
    """握手回执：在原始列之外补中文可观测量，三处（匣/廊/回执）可对同一行。"""
    row["版本"] = row.get("token_ver")
    row["命中凭证id"] = row.get("cred_id")
    row["命中行"] = row.get("cred_id")
    return row


@router.get("/握手轨")
def list_steps():
    with db() as conn:
        return [step_view(row_dict(r)) for r in conn.execute(
            "SELECT * FROM handshake_steps ORDER BY id DESC"
        ).fetchall()]


@router.post("/握手轨/推进一步")
def advance(body: StepIn):
    with db() as conn:
        s = conn.execute("SELECT * FROM join_sessions WHERE id=?", (body.session_id,)).fetchone()
        if not s:
            raise HTTPException(404, "会话不存在")
        if s["status"] not in ("开闸中", "握手中"):
            raise HTTPException(409, "会话不可握手")
        n = conn.execute(
            "SELECT COALESCE(MAX(step_no),0)+1 AS n FROM handshake_steps WHERE session_id=?",
            (body.session_id,),
        ).fetchone()["n"]
        result = "通过" if body.ok else "失败"

        pin_ver = body.pin_version()
        if body.ok:
            # 成功步必须按版本钉到设备内唯一一行；同号多行/无此行都是「这一步没有主」，
            # 硬拒且不落步、不伪造通过回执（事务随异常整体回退）。
            try:
                pin = require_unique_pin(conn, s["device_id"], pin_ver, body.session_id)
            except VersionPinError as e:
                raise HTTPException(409, str(e)) from e
        else:
            # 人为失败步不卡钉选门槛，但能唯一解析时照样快照版本/行
            pin = resolve_step_pin(conn, s["device_id"], pin_ver, body.session_id)

        snap_ver = pin["token_ver"]
        snap_cred = pin["cred_id"]

        parts = [body.detail] if body.detail else []
        if pin["unique"]:
            parts.append(f"版本{snap_ver}·命中行{snap_cred}")
        elif body.ok:
            # 理论上不可达（成功步上面已硬拒），兜底不留无主成功
            raise HTTPException(409, "版本钉选不唯一，这一步没有主")
        else:
            ids = ",".join(str(r["id"]) for r in pin["hits"])
            if ids:
                parts.append(f"版本{snap_ver}·同号命中行{ids}·无主")
            elif snap_ver is not None:
                parts.append(f"版本{snap_ver}·无对应行")
        detail = "；".join(parts)

        cur = conn.execute(
            "INSERT INTO handshake_steps(session_id, step_no, result, at, detail, token_ver, cred_id) "
            "VALUES (?,?,?,?,?,?,?)",
            (body.session_id, n, result, now_iso(), detail, snap_ver, snap_cred),
        )
        if not body.ok:
            conn.execute(
                "UPDATE join_sessions SET status='握手失败', detail=? WHERE id=?",
                (f"第{n}步失败", body.session_id),
            )
        elif n >= 3:
            # complete join
            conn.execute(
                "UPDATE join_sessions SET status='已入网', closed_at=?, detail=? WHERE id=?",
                (now_iso(), "握手满三步", body.session_id),
            )
            conn.execute(
                "UPDATE devices SET join_state='已入网' WHERE id=?",
                (s["device_id"],),
            )
            lamp = conn.execute(
                "SELECT id FROM online_lamps WHERE device_id=?", (s["device_id"],)
            ).fetchone()
            if lamp:
                conn.execute(
                    "UPDATE online_lamps SET lamp='亮', updated_at=? WHERE device_id=?",
                    (now_iso(), s["device_id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)",
                    (s["device_id"], "亮", now_iso()),
                )
            conn.execute(
                "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                ("在线", s["device_id"], "亮·握手满步", now_iso()),
            )
        else:
            conn.execute(
                "UPDATE join_sessions SET status='握手中', detail=? WHERE id=?",
                (f"已至第{n}步", body.session_id),
            )
        row = conn.execute("SELECT * FROM handshake_steps WHERE id=?", (cur.lastrowid,)).fetchone()
        return step_view(row_dict(row))
