from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services import rotation as svc
from app.services.common import now_iso, row_dict
from app.services.ver_merge import collapsed_versions, device_version_ledger

router = APIRouter(tags=["核读廊"])


@router.get("/核读廊")
def list_proj():
    with db() as conn:
        # 先把同设备同版本的多行冲突落成「版本」投影（与 /轮换口 同一扫描），
        # 再读廊面：廊上的版本数必须能和匣里逐行对上，冲突不得被一个干净数字盖掉。
        collapsed_versions(conn)
        return [row_dict(r) for r in conn.execute(
            "SELECT * FROM verify_proj ORDER BY id DESC LIMIT 80"
        ).fetchall()]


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


@router.get("/核读廊/版本钉选")
def version_pin_ledger(device_id: int | None = None):
    """版本对拍底账：匣里两行版本、廊上投影、握手回执三处对同一行。

    返回每台设备的逐行版本与同号冲突；``全部唯一=true`` 表示每台设备
    一个版本号都只指向一行。可带 ?device_id= 只看一台。
    """
    with db() as conn:
        ledger = device_version_ledger(conn, device_id)
        return {
            "设备": ledger,
            "全部唯一": all(item["一号一行"] for item in ledger),
            "读时": now_iso(),
        }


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
