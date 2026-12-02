"""握手轨水位旁读：走完开闸→下证→握手三步，设备才真正入网亮灯，随后可轮换。

同时旁读回退痕/核读廊水位，确认轮换写动作与既有握手轨不串道。
"""


def _pending_device(client):
    devs = client.get("/api/待入网册").json()
    return next(d for d in devs if d["join_state"] == "待入网")


def test_full_join_watermark_then_rotate(client):
    dev = _pending_device(client)
    did = dev["id"]

    # 开闸
    r = client.post("/api/配网闸/开闸", json={"device_id": did})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]

    # 下凭证
    r = client.post("/api/凭证匣/下发", json={"device_id": did, "session_id": sid, "ssid": "home-edge"})
    assert r.status_code == 200, r.text
    cred_id = r.json()["id"]

    # 握手满三步
    for _ in range(3):
        r = client.post("/api/握手轨/推进一步", json={"session_id": sid, "ok": True})
        assert r.status_code == 200, r.text

    # 握手轨水位旁读：该会话恰有 3 步且全通过
    steps = [s for s in client.get("/api/握手轨").json() if s["session_id"] == sid]
    assert len(steps) == 3
    assert all(s["result"] == "通过" for s in steps)

    # 设备入网、灯亮
    devs = {d["id"]: d for d in client.get("/api/待入网册").json()}
    assert devs[did]["join_state"] == "已入网"
    lamps = {x["device_id"]: x["lamp"] for x in client.get("/api/在线灯").json()}
    assert lamps[did] == "亮"

    # 入网后即可轮换（即废），旧证按 id 再读失效
    cur = client.get("/api/配网规").json()
    cur["rotate_policy"] = "旧证即废"
    client.post("/api/配网规", json=cur)
    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    assert r.status_code == 200
    job = r.json()
    client.post("/api/轮换口/提交", json={"job_id": job["id"]})
    assert client.get(f"/api/凭证匣/{cred_id}/复核").json()["可连网"] is False

    # 回退痕/核读廊水位旁读：轮换成功不产生回退痕，但核读廊有完成投影
    marks = client.get("/api/回退痕").json()
    assert all(m.get("device_id") != did for m in marks)
    proj = client.get("/api/核读廊/轮换行").json()
    assert any(p["ref_id"] == job["id"] and "完成" in p["projection"] for p in proj)
