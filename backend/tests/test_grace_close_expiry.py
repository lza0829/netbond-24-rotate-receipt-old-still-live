"""点名脚本②：宽限关闭后旧证失效——到期回收与显式关闭两条路都核。"""
from conftest import backdate_grace, rotate_to_done, set_policy


def test_expired_grace_closes_and_old_cred_dead(client, joined_device):
    set_policy(client, "双证宽限")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]
    job = rotate_to_done(client, did, grace_minutes=60)
    new_id = job["new_cred_id"]

    # 宽限内：两证皆有效
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is True
    assert client.get(f"/api/凭证匣/{new_id}/复核").json()["可连网"] is True

    # 把宽限钟拨到过去，模拟到点
    backdate_grace(old_id)

    # 复核读侧先识别到点失效
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is False

    # 关闭宽限：到期旧证收回
    r = client.post("/api/轮换口/关闭宽限", json={})
    assert r.status_code == 200, r.text
    closed = [c["id"] for c in r.json()]
    assert old_id in closed

    old_check = client.get(f"/api/凭证匣/{old_id}/复核").json()
    assert old_check["可连网"] is False
    assert old_check["库内状态"] == "已收回"
    # 新证不受影响，仍有效
    assert client.get(f"/api/凭证匣/{new_id}/复核").json()["可连网"] is True

    counts = client.get(f"/api/凭证匣/设备/{did}/有效计数").json()
    assert counts["有效计数"] == 1
    assert counts["有效凭证id"] == [new_id]


def test_explicit_close_grace_by_cred_id(client, joined_device):
    set_policy(client, "双证宽限")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]
    rotate_to_done(client, did, grace_minutes=120)

    # 未到期也可按旧证 id 显式关闭宽限
    r = client.post("/api/轮换口/关闭宽限", json={"cred_id": old_id})
    assert r.status_code == 200, r.text
    assert [c["id"] for c in r.json()] == [old_id]
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is False
