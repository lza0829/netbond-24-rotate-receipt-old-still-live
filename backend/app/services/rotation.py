"""轮换服务：两段式轮换的全部业务规则都钉在这里。

口径（站规硬钉，只此一种听法）：
- 旧证即废：轮换一旦成功，旧证立即置「已收回」，按旧证 id 再读必为非有效。
- 双证宽限：轮换成功后旧证保留「有效」并挂 grace_until；宽限关闭后置「已收回」。
- 半截在途：新证以「待挂」落库，旧证不动；提交时新证才转「有效」；
  打断时整段回退到点轮换前（新证删除、旧证恢复、无有效行新增）。
- 轮换全程不碰在线灯：即废路不得因旧证作废无故熄灯。
"""
from __future__ import annotations
import sqlite3
from datetime import datetime, timedelta, timezone

from app.services.common import now_iso, row_dict

POLICY_REVOKE = "旧证即废"
POLICY_GRACE = "双证宽限"
POLICIES = (POLICY_REVOKE, POLICY_GRACE)

JOB_IN_FLIGHT = "在途"
JOB_DONE = "已完成"
JOB_ROLLED_BACK = "已回滚"

CRED_VALID = "有效"
CRED_SUSPEND = "待挂"
CRED_REVOKED = "已收回"

DEFAULT_GRACE_MINUTES = 60


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def get_policy(conn: sqlite3.Connection) -> str:
    rules = conn.execute("SELECT rotate_policy FROM join_rules WHERE id=1").fetchone()
    policy = rules["rotate_policy"] if rules else POLICY_REVOKE
    if policy not in POLICIES:
        raise ValueError(f"未知轮换策略: {policy}")
    return policy


def _latest_valid_cred(conn: sqlite3.Connection, device_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM credentials WHERE device_id=? AND status=? ORDER BY id DESC LIMIT 1",
        (device_id, CRED_VALID),
    ).fetchone()


def _next_ver(conn: sqlite3.Connection, device_id: int) -> int:
    return conn.execute(
        "SELECT COALESCE(MAX(token_ver),0)+1 AS v FROM credentials WHERE device_id=?",
        (device_id,),
    ).fetchone()["v"]


def _proj(conn: sqlite3.Connection, kind: str, ref_id: int, projection: str) -> None:
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        (kind, ref_id, projection, now_iso()),
    )


def _require_joined_device(conn: sqlite3.Connection, device_id: int) -> sqlite3.Row:
    d = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
    if not d:
        raise LookupError("设备不存在")
    if d["join_state"] != "已入网":
        raise PermissionError("未入网设备不可轮换")
    return d


def start_rotate(conn: sqlite3.Connection, device_id: int, ssid: str,
                 grace_minutes: int = DEFAULT_GRACE_MINUTES) -> dict:
    """第一段：开轮换。落一条「在途」job 与一张「待挂」新证，旧证原样不动。"""
    _require_joined_device(conn, device_id)

    inflight = conn.execute(
        "SELECT id FROM rotate_jobs WHERE device_id=? AND status=?",
        (device_id, JOB_IN_FLIGHT),
    ).fetchone()
    if inflight:
        raise PermissionError(f"设备已有在途轮换(job {inflight['id']})，互斥拒开")

    policy = get_policy(conn)
    old = _latest_valid_cred(conn, device_id)
    ver = _next_ver(conn, device_id)

    cur = conn.execute(
        "INSERT INTO credentials(device_id, session_id, ssid, token_ver, status, issued_at) "
        "VALUES (?,?,?,?,?,?)",
        (device_id, None, ssid, ver, CRED_SUSPEND, now_iso()),
    )
    new_id = cur.lastrowid
    job = conn.execute(
        "INSERT INTO rotate_jobs(device_id, old_cred_id, new_cred_id, status, at, detail, grace_minutes, policy) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (device_id, old["id"] if old else None, new_id, JOB_IN_FLIGHT, now_iso(), f"{policy}·在途", max(1, grace_minutes), policy),
    )
    job_id = job.lastrowid
    _proj(conn, "轮换", job_id, f"在途·{policy}·新v{ver}待挂·旧证{old['id'] if old else '-'}未动")
    return row_dict(conn.execute("SELECT * FROM rotate_jobs WHERE id=?", (job_id,)).fetchone())


def commit_rotate(conn: sqlite3.Connection, job_id: int) -> dict:
    """第二段：提交在途轮换。按策略决定旧证命运，成功才整体落账。"""
    job = conn.execute("SELECT * FROM rotate_jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        raise LookupError("轮换任务不存在")
    if job["status"] != JOB_IN_FLIGHT:
        raise PermissionError(f"轮换任务已收口({job['status']})，不可再提交")

    # 策略在开轮换那一刻已钉进 job；提交照钉好的执行，中途拧拨杆不改本 job 命运
    policy = job["policy"] or get_policy(conn)
    if policy not in POLICIES:
        raise ValueError(f"job 钉住的策略非法: {policy}")
    device_id = job["device_id"]
    new_id = job["new_cred_id"]
    old_id = job["old_cred_id"]

    # 新证转有效（与旧证有效性可分开验）
    conn.execute(
        "UPDATE credentials SET status=? WHERE id=?",
        (CRED_VALID, new_id),
    )
    from app.services.ver_merge import pin_rotation_versions
    # 版本钉选：旧行保留改写前版本、新行带插入时版本，绝不回抄成同一个数
    pin_rotation_versions(conn, job_id, old_id, new_id)

    if old_id is not None:
        if policy == POLICY_REVOKE:
            # 即废：旧证当场收回，revoked_at 留痕
            conn.execute(
                "UPDATE credentials SET status=?, revoked_at=?, grace_until=NULL WHERE id=?",
                (CRED_REVOKED, now_iso(), old_id),
            )
        else:
            # 宽限：旧证保持有效，挂宽限到期时刻（分钟数开轮换时已钉进 job）
            grace_until = _iso(_now_dt() + timedelta(minutes=max(1, job["grace_minutes"])))
            conn.execute(
                "UPDATE credentials SET grace_until=? WHERE id=?",
                (grace_until, old_id),
            )

    conn.execute(
        "UPDATE rotate_jobs SET status=?, detail=? WHERE id=?",
        (JOB_DONE, f"{policy}·已完成", job_id),
    )
    old_fate = "旧证即废" if policy == POLICY_REVOKE else "旧证宽限中"
    _proj(conn, "轮换", job_id, f"完成·{policy}·新证{new_id}有效·旧证{old_id if old_id is not None else '-'}·{old_fate}")
    return row_dict(conn.execute("SELECT * FROM rotate_jobs WHERE id=?", (job_id,)).fetchone())


def abort_rotate(conn: sqlite3.Connection, job_id: int, note: str = "半截打断") -> dict:
    """打断在途轮换：退到点轮换前。新证删除、旧证恢复原状、job 记已回滚并留回退痕。"""
    job = conn.execute("SELECT * FROM rotate_jobs WHERE id=? ", (job_id,)).fetchone()
    if not job:
        raise LookupError("轮换任务不存在")
    if job["status"] != JOB_IN_FLIGHT:
        raise PermissionError(f"轮换任务已收口({job['status']})，不可回滚")

    device_id = job["device_id"]
    new_id = job["new_cred_id"]
    old_id = job["old_cred_id"]

    before = conn.execute(
        "SELECT id, status FROM credentials WHERE device_id=? ORDER BY id", (device_id,)
    ).fetchall()
    before_snapshot = ",".join(f"{r['id']}:{r['status']}" for r in before)

    # 删掉半截新证（待挂证本就不算有效连网依据）
    conn.execute("DELETE FROM credentials WHERE id=? AND status=?", (new_id, CRED_SUSPEND))
    # 旧证本就未被改动，显式核对仍为有效
    if old_id is not None:
        old = conn.execute("SELECT status FROM credentials WHERE id=?", (old_id,)).fetchone()
        if not old or old["status"] != CRED_VALID:
            raise RuntimeError("回滚校验失败：旧证状态偏离轮换前")

    conn.execute(
        "UPDATE rotate_jobs SET status=?, detail=? WHERE id=?",
        (JOB_ROLLED_BACK, f"已回滚·{note}", job_id),
    )
    mark = conn.execute(
        "INSERT INTO rollback_marks(session_id, device_id, rotate_job_id, kind, at, note) "
        "VALUES (NULL,?,?,?,?,?)",
        (device_id, job_id, "轮换半截回退", now_iso(), f"{note}；回退前凭证快照[{before_snapshot}]"),
    )
    _proj(conn, "轮换", job_id, f"回滚·新证{new_id}已删·旧证{old_id if old_id is not None else '-'}仍有效·退到点轮换前")
    _proj(conn, "回退", mark.lastrowid, f"轮换job{job_id}半截回退")
    return row_dict(conn.execute("SELECT * FROM rotate_jobs WHERE id=?", (job_id,)).fetchone())


def check_cred(conn: sqlite3.Connection, cred_id: int) -> dict:
    """按凭证 id 复核：它现在还能不能当有效连网依据。读侧可独立复核。"""
    c = conn.execute("SELECT * FROM credentials WHERE id=?", (cred_id,)).fetchone()
    if not c:
        raise LookupError("凭证不存在")
    valid, reason = _evaluate(conn, c)
    return {
        "凭证id": c["id"],
        "设备id": c["device_id"],
        "版本": c["token_ver"],
        "库内状态": c["status"],
        "宽限至": c["grace_until"],
        "可连网": valid,
        "口径": reason,
        "读时": now_iso(),
    }


def _evaluate(conn: sqlite3.Connection, c: sqlite3.Row) -> tuple[bool, str]:
    if c["status"] == CRED_REVOKED:
        return False, "已收回：旧证即废或宽限关闭，不可连网"
    if c["status"] == CRED_SUSPEND:
        return False, "待挂：轮换半截态，未提交不算有效连网依据"
    if c["status"] != CRED_VALID:
        return False, f"非有效状态({c['status']})"
    # 有效行：再看宽限钟是否已到点
    if c["grace_until"]:
        if now_iso() >= c["grace_until"]:
            return False, f"宽限已到点({c['grace_until']})，按规已失效"
        return True, f"宽限内有效(至{c['grace_until']})"
    return True, "有效连网依据"


def close_grace(conn: sqlite3.Connection, cred_id: int | None = None) -> list[dict]:
    """关闭宽限：把宽限已到点（或指定 id）的旧证收回。"""
    now = now_iso()
    if cred_id is not None:
        rows = conn.execute(
            "SELECT * FROM credentials WHERE id=? AND status=? AND grace_until IS NOT NULL",
            (cred_id, CRED_VALID),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM credentials WHERE status=? AND grace_until IS NOT NULL AND grace_until<=?",
            (CRED_VALID, now),
        ).fetchall()
    out = []
    for c in rows:
        conn.execute(
            "UPDATE credentials SET status=?, revoked_at=?, grace_until=NULL WHERE id=?",
            (CRED_REVOKED, now, c["id"]),
        )
        _proj(conn, "凭证", c["id"], f"宽限关闭·证{c['id']}收回·不再可连网")
        out.append(row_dict(conn.execute("SELECT * FROM credentials WHERE id=?", (c["id"],)).fetchone()))
    return out


def valid_counts(conn: sqlite3.Connection, device_id: int) -> dict:
    """分开核：逐行列出可连网凭证，并给新旧证有效计数。"""
    rows = conn.execute(
        "SELECT * FROM credentials WHERE device_id=? ORDER BY id", (device_id,)
    ).fetchall()
    line = []
    valid_ids = []
    for c in rows:
        ok, reason = _evaluate(conn, c)
        line.append({"凭证id": c["id"], "版本": c["token_ver"], "库内状态": c["status"],
                     "宽限至": c["grace_until"], "可连网": ok, "口径": reason})
        if ok:
            valid_ids.append(c["id"])
    return {
        "设备id": device_id,
        "逐行": line,
        "有效计数": len(valid_ids),
        "有效凭证id": valid_ids,
    }
