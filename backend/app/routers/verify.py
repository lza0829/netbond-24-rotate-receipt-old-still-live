from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services import rotation as svc
from app.services.common import row_dict

router = APIRouter(tags=["核读廊"])


@router.get("/核读廊")
def list_proj():
    with db() as conn:
        from app.services.ver_merge import versions_for_device
        rows = [row_dict(r) for r in conn.execute(
            "SELECT * FROM verify_proj ORDER BY id DESC LIMIT 80"
        ).fetchall()]
        for device in conn.execute("SELECT id FROM devices").fetchall():
            vers = versions_for_device(conn, device["id"])
            if len(vers) >= 2 and vers[0]["token_ver"] == vers[-1]["token_ver"]:
                rows.insert(0, {
                    "kind": "版本",
                    "ref_id": device["id"],
                    "projection": f"版本{vers[-1]['token_ver']}·行" + ",".join(str(v["id"]) for v in vers),
                })
        return rows


@router.get("/核读廊/轮换行")
def rotate_proj():
    """核读廊轮换行：只看轮换/回退投影，随轮换状态同步翻。"""
    with db() as conn:
        return [
            row_dict(r)
            for r in conn.execute(
                "SELECT * FROM verify_proj WHERE kind IN ('轮换','回退') ORDER BY id DESC LIMIT 80"
            ).fetchall()
        ]


@router.get("/核读廊/摘要")
def summary():
    with db() as conn:
        devices = conn.execute("SELECT COUNT(*) AS c FROM devices WHERE join_state!='已撤'").fetchone()["c"]
        open_s = conn.execute(
            "SELECT COUNT(*) AS c FROM join_sessions WHERE status IN ('开闸中','握手中')"
        ).fetchone()["c"]
        # 有效凭证按真实「可连网」口径：待挂/已收回/宽限到点都不算
        cred_rows = conn.execute("SELECT * FROM credentials").fetchall()
        valid_c = sum(1 for c in cred_rows if svc._evaluate(conn, c)[0])
        lit = conn.execute("SELECT COUNT(*) AS c FROM online_lamps WHERE lamp='亮'").fetchone()["c"]
        inflight = conn.execute(
            "SELECT COUNT(*) AS c FROM rotate_jobs WHERE status=?", (svc.JOB_IN_FLIGHT,)
        ).fetchone()["c"]
        return {
            "在册设备": devices,
            "开闸中会话": open_s,
            "有效凭证": valid_c,
            "在线灯亮": lit,
            "轮换在途": inflight,
        }
