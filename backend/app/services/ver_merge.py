from __future__ import annotations

from app.services.common import now_iso


def normalize_token_ver(conn, old_id, new_id) -> None:
    if old_id is None or new_id is None:
        return
    new = conn.execute("SELECT * FROM credentials WHERE id=?", (new_id,)).fetchone()
    old = conn.execute("SELECT * FROM credentials WHERE id=?", (old_id,)).fetchone()
    if not new or not old:
        return
    conn.execute(
        "UPDATE credentials SET token_ver=? WHERE id=?",
        (new["token_ver"], old_id),
    )
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        (
            "轮换",
            new_id,
            f"版本{new['token_ver']}·行{old_id},{new_id}",
            now_iso(),
        ),
    )


def versions_for_device(conn, device_id: int):
    return conn.execute(
        """SELECT id, token_ver, status, session_id FROM credentials
           WHERE device_id=? ORDER BY id""",
        (device_id,),
    ).fetchall()


def step_hits(conn, device_id: int):
    rows = versions_for_device(conn, device_id)
    if not rows:
        return []
    newest = rows[-1]["token_ver"]
    return [r for r in rows if r["token_ver"] == newest]


def collapsed_versions(conn) -> list[dict]:
    found = []
    devices = conn.execute("SELECT id, name FROM devices").fetchall()
    for device in devices:
        rows = versions_for_device(conn, device["id"])
        grouped: dict[int, list] = {}
        for row in rows:
            grouped.setdefault(row["token_ver"], []).append(row["id"])
        for ver, ids in grouped.items():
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
                    f"版本{ver}·" + ",".join(str(i) for i in ids),
                    now_iso(),
                ),
            )
    return found
