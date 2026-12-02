"""版本钉选（ver_merge）：同一台设备上，一个版本号只能指向一行。

版本维度的站规硬钉：
- 每张凭证的 token_ver 在本设备内单调唯一（开轮换 / 下证都取 MAX(token_ver)+1）。
  轮换合并**绝不**把新行的版本号回抄到旧行：旧行保留「改写前版本」，
  新行带着「插入时版本」，两个数各自只指一行。
- 握手下一步按 (device_id, token_ver) 找行：恰好命中一行才允许落步，
  回执快照 token_ver 与命中的 cred_id。命中 0 行（版本无主）或多行同号
  （两行都能被同一个版本命中）都判定「这一步没有主」，调用方必须硬拒，
  不得在 detail 里写「版本命中x」却仍记通过。
- 历史握手步把版本/行钉在步上，轮换不改写历史回执，
  不能把半步从旧行撕下来贴到新行上凑数。
- collapsed_versions / device_version_ledger 把同设备同版本的多行冲突
  投影到核读廊，防止「廊上只显一个数、匣里两行却是同一个数」的假分开。
"""
from __future__ import annotations

from app.services.common import now_iso


class VersionPinError(Exception):
    """版本钉选失败：版本在设备内没有唯一主行。"""

    def __init__(self, code: str, device_id: int, token_ver: int | None,
                 cred_ids: list[int], message: str):
        super().__init__(message)
        self.code = code  # "missing"（无此行）| "ambiguous"（同号多行）
        self.device_id = device_id
        self.token_ver = token_ver
        self.cred_ids = cred_ids


def versions_for_device(conn, device_id: int):
    """该设备匣里全部凭证行（按行 id 升序），版本字段原样读出。"""
    return conn.execute(
        """SELECT id, device_id, token_ver, status, session_id FROM credentials
           WHERE device_id=? ORDER BY id""",
        (device_id,),
    ).fetchall()


def group_versions(rows) -> dict[int, list]:
    grouped: dict[int, list] = {}
    for row in rows:
        grouped.setdefault(row["token_ver"], []).append(row)
    return grouped


def resolve_step_pin(conn, device_id: int, token_ver: int | None = None,
                     session_id: int | None = None) -> dict:
    """把一次握手下一步钉到设备内的版本行。

    - 显式给 token_ver：按该版本找行（规格里「只拿改写前/插入时的版本走一步」）。
    - 未给版本：兼容旧调用——优先钉本会话下发的那张凭证；否则钉最新一行的版本。
    返回 pin 字典；``unique=False`` 时由调用方按「无主」硬拒。
    """
    rows = versions_for_device(conn, device_id)
    if token_ver is None:
        key = None
        if session_id is not None:
            linked = [r for r in rows if r["session_id"] == session_id]
            if len(linked) == 1:
                key = linked[0]["token_ver"]
        if key is None and rows:
            key = rows[-1]["token_ver"]
        token_ver = key

    hits = [r for r in rows if r["token_ver"] == token_ver] if token_ver is not None else []
    return {
        "device_id": device_id,
        "token_ver": token_ver,
        "hits": hits,
        "cred_id": hits[0]["id"] if len(hits) == 1 else None,
        "unique": len(hits) == 1,
    }


def require_unique_pin(conn, device_id: int, token_ver: int | None = None,
                       session_id: int | None = None) -> dict:
    """握手成功步的硬门槛：版本必须恰好指向一行，否则抛 VersionPinError。"""
    pin = resolve_step_pin(conn, device_id, token_ver, session_id)
    if pin["unique"]:
        return pin
    ids = [r["id"] for r in pin["hits"]]
    ver = pin["token_ver"]
    if not ids:
        raise VersionPinError(
            "missing", device_id, ver, [],
            f"版本{ver}在设备{device_id}的凭证匣中没有对应行，这一步无主",
        )
    raise VersionPinError(
        "ambiguous", device_id, ver, ids,
        f"版本{ver}在设备{device_id}同时命中行{','.join(str(i) for i in ids)}："
        f"同一台设备上一个版本号只能指向一行，这一步没有主",
    )


def pin_rotation_versions(conn, job_id: int | None, old_id: int | None, new_id: int | None) -> dict:
    """轮换提交时的版本钉选：旧行留改写前版本、新行带插入时版本。

    不做任何版本回抄；只核对同设备内一号一行，并把两行版本抄进核读廊
    （投影挂在轮换 job 上，与完成投影同 ref_id），让「匣里两行版本 /
    廊上投影」对得上同一行。若发现同号冲突（正常写路径不可能产生，
    只可能来自绕过服务层的改写），抛错让整笔提交事务回退。
    """
    if old_id is None or new_id is None:
        return {"old_ver": None, "new_ver": None, "collision": False}

    new = conn.execute("SELECT * FROM credentials WHERE id=?", (new_id,)).fetchone()
    old = conn.execute("SELECT * FROM credentials WHERE id=?", (old_id,)).fetchone()
    old_ver = old["token_ver"] if old else None
    new_ver = new["token_ver"] if new else None
    collision = bool(old and new and old_ver == new_ver)

    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        (
            "轮换",
            job_id if job_id is not None else new_id,
            f"版本钉选·旧行{old_id}留v{old_ver}·新行{new_id}带v{new_ver}·"
            + ("同号冲突·一号两行" if collision else "同设备一号一行"),
            now_iso(),
        ),
    )
    if collision:
        raise VersionPinError(
            "ambiguous", old["device_id"], old_ver, [old_id, new_id],
            f"轮换版本钉选冲突：旧行{old_id}与新行{new_id}同为v{old_ver}，一个版本号只能指向一行",
        )
    return {"old_ver": old_ver, "new_ver": new_ver, "collision": False}


def collapsed_versions(conn) -> list[dict]:
    """扫描所有设备的同版本多行冲突，并把冲突投影追加到核读廊留痕。"""
    found = []
    devices = conn.execute("SELECT id, name FROM devices").fetchall()
    for device in devices:
        rows = versions_for_device(conn, device["id"])
        for ver, group in group_versions(rows).items():
            ids = [r["id"] for r in group]
            if len(ids) < 2:
                continue
            found.append({
                "device_id": device["id"],
                "name": device["name"],
                "token_ver": ver,
                "cred_ids": ids,
            })
            conn.execute(
                "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                (
                    "版本",
                    device["id"],
                    f"版本{ver}·同号多行[{','.join(str(i) for i in ids)}]·一步无主·须按版本钉行",
                    now_iso(),
                ),
            )
    return found


def device_version_ledger(conn, device_id: int | None = None) -> list[dict]:
    """核读廊版本对拍底账：每台设备逐行版本，以及每个版本是否唯一指向一行。"""
    if device_id is not None:
        devices = conn.execute(
            "SELECT id, name FROM devices WHERE id=?", (device_id,)
        ).fetchall()
    else:
        devices = conn.execute("SELECT id, name FROM devices ORDER BY id").fetchall()

    ledger = []
    for d in devices:
        rows = versions_for_device(conn, d["id"])
        lines = [
            {
                "凭证id": r["id"],
                "版本": r["token_ver"],
                "库内状态": r["status"],
                "会话id": r["session_id"],
                "唯一指向": True,
            }
            for r in rows
        ]
        conflicts = [
            {"版本": ver, "凭证id": [r["id"] for r in group]}
            for ver, group in group_versions(rows).items()
            if len(group) > 1
        ]
        for conflict in conflicts:
            for line in lines:
                if line["版本"] == conflict["版本"]:
                    line["唯一指向"] = False
        ledger.append({
            "设备id": d["id"],
            "设备名": d["name"],
            "逐行版本": lines,
            "同号冲突": conflicts,
            "一号一行": not conflicts,
        })
    return ledger
