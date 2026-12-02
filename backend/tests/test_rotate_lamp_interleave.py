"""点名脚本①：轮换与拨灯交错半截——灯动作与轮换互不串道。"""
from conftest import lamp_of, rotate_to_done, set_policy


def _toggle_lamp(client, device_id, lamp):
    r = client.post("/api/在线灯/拨灯", json={"device_id": device_id, "lamp": lamp})
    assert r.status_code == 200, r.text
    assert r.json()["lamp"] == lamp


def test_lamp_toggle_during_inflight_rotate_then_commit(client, joined_device):
    set_policy(client, "旧证即废")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]

    # 开轮换进入在途半截态
    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    assert r.status_code == 200
    job = r.json()
    new_id = job["new_cred_id"]

    # 半截途中拨灯：先熄后亮
    _toggle_lamp(client, did, "熄")
    assert lamp_of(client, did) == "熄"
    _toggle_lamp(client, did, "亮")
    assert lamp_of(client, did) == "亮"

    # 提交轮换
    r2 = client.post("/api/轮换口/提交", json={"job_id": job["id"]})
    assert r2.status_code == 200, r2.text

    # 灯保持最后一次拨灯结果，轮换不抢灯
    assert lamp_of(client, did) == "亮"
    # 凭证分叉照旧成立
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is False
    assert client.get(f"/api/凭证匣/{new_id}/复核").json()["可连网"] is True


def test_lamp_toggle_during_inflight_then_abort(client, joined_device):
    set_policy(client, "双证宽限")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]

    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    job = r.json()
    new_id = job["new_cred_id"]

    _toggle_lamp(client, did, "熄")

    # 半截打断回滚
    r2 = client.post("/api/轮换口/打断", json={"job_id": job["id"]})
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "已回滚"

    # 回滚不替用户拨灯：仍是人为拨出的熄；旧证仍有效；待挂新证已删
    assert lamp_of(client, did) == "熄"
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is True
    assert client.get(f"/api/凭证匣/{new_id}/复核").status_code == 404
