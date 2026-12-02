"""点名脚本③：未入网（含空闲）误走轮换须硬拒，且匣面不新增任何有效行。"""
import pytest


def _pending_device(client):
    devs = client.get("/api/待入网册").json()
    return next(d for d in devs if d["join_state"] == "待入网")


def test_rotate_rejected_for_pending_device(client):
    dev = _pending_device(client)
    before = client.get("/api/凭证匣").json()

    r = client.post("/api/轮换口/开轮换", json={"device_id": dev["id"]})

    # 硬拒：409
    assert r.status_code == 409
    assert "未入网" in r.json()["detail"]

    # 不写新证、不开 job
    after = client.get("/api/凭证匣").json()
    assert before == after
    jobs = client.get("/api/轮换口").json()
    assert all(j["device_id"] != dev["id"] for j in jobs)


def test_idle_pending_device_box_has_no_valid_row(client):
    dev = _pending_device(client)
    # 空闲未入网设备：匣面本就没有它的有效行
    counts = client.get(f"/api/凭证匣/设备/{dev['id']}/有效计数").json()
    assert counts["有效计数"] == 0
    assert counts["逐行"] == []

    # 误点被拒后依旧无有效行新增
    r = client.post("/api/轮换口/开轮换", json={"device_id": dev["id"]})
    assert r.status_code == 409
    counts2 = client.get(f"/api/凭证匣/设备/{dev['id']}/有效计数").json()
    assert counts2["有效计数"] == 0
    assert counts2["逐行"] == []


@pytest.mark.parametrize("policy", ["旧证即废", "双证宽限"])
def test_rejection_holds_under_both_policies(client, policy):
    dev = _pending_device(client)
    cur = client.get("/api/配网规").json()
    cur["rotate_policy"] = policy
    client.post("/api/配网规", json=cur)

    r = client.post("/api/轮换口/开轮换", json={"device_id": dev["id"]})
    assert r.status_code == 409
