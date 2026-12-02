"""测试基建：每个用例一个独立临时库，互不污染。"""
from __future__ import annotations
import importlib
import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture()
def client(monkeypatch):
    tmp = tempfile.TemporaryDirectory()
    db_path = Path(tmp.name) / "test.db"
    monkeypatch.setenv("NETBOND_DB", str(db_path))

    # 以干净模块态启动，让 config 读到临时库，seed 只灌初始数据
    for name in list(sys.modules):
        if name.startswith("app"):
            del sys.modules[name]
    import app.config  # noqa: F401
    import app.main as main_mod

    with TestClient(main_mod.app) as c:
        c._tmp = tmp
        yield c
    tmp.cleanup()


@pytest.fixture()
def joined_device(client):
    """取一台种子里已入网、灯亮、带一张有效证的设备，返回其 id 与初始凭证 id。"""
    devs = client.get("/api/待入网册").json()
    dev = next(d for d in devs if d["join_state"] == "已入网")
    creds = client.get("/api/凭证匣").json()
    cred = next(c for c in creds if c["device_id"] == dev["id"] and c["status"] == "有效")
    return {"device_id": dev["id"], "old_cred_id": cred["id"]}


def set_policy(client, policy: str) -> dict:
    cur = client.get("/api/配网规").json()
    cur["rotate_policy"] = policy
    r = client.post("/api/配网规", json=cur)
    assert r.status_code == 200, r.text
    return r.json()


def rotate_to_done(client, device_id: int, grace_minutes: int | None = None) -> dict:
    """开轮换 -> 提交，一把走到成功，返回最终 job。"""
    payload = {"device_id": device_id}
    if grace_minutes is not None:
        payload["grace_minutes"] = grace_minutes
    r = client.post("/api/轮换口/开轮换", json=payload)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["status"] == "在途"
    r2 = client.post("/api/轮换口/提交", json={"job_id": job["id"]})
    assert r2.status_code == 200, r2.text
    out = r2.json()
    assert out["status"] == "已完成"
    return out


def lamp_of(client, device_id: int) -> str:
    rows = client.get("/api/在线灯").json()
    return next(x["lamp"] for x in rows if x["device_id"] == device_id)


def cred_rows(client, device_id: int):
    return [c for c in client.get("/api/凭证匣").json() if c["device_id"] == device_id]


def backdate_grace(cred_id: int) -> None:
    """直接落库把宽限钟拨到过去，模拟宽限到期（不经过被测接口）。"""
    from app.db import connect  # 延迟导入：此时 NETBOND_DB 已指向本用例临时库

    conn = connect()
    try:
        conn.execute(
            "UPDATE credentials SET grace_until=? WHERE id=?",
            ("2000-01-01T00:00:00Z", cred_id),
        )
        conn.commit()
    finally:
        conn.close()
