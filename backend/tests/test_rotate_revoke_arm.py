"""即废臂：轮换成功后旧证立即失效，新证独立有效，且不无故熄灯。"""
from conftest import lamp_of, rotate_to_done, set_policy


def test_revoke_arm_old_cred_dead_new_cred_alive(client, joined_device):
    set_policy(client, "旧证即废")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]

    job = rotate_to_done(client, did)
    new_id = job["new_cred_id"]

    old_check = client.get(f"/api/凭证匣/{old_id}/复核").json()
    new_check = client.get(f"/api/凭证匣/{new_id}/复核").json()

    # 即废路下旧证再读须非有效
    assert old_check["可连网"] is False
    assert old_check["库内状态"] == "已收回"
    # 新证有效性分开验
    assert new_check["可连网"] is True
    assert new_check["库内状态"] == "有效"

    counts = client.get(f"/api/凭证匣/设备/{did}/有效计数").json()
    # 即废臂只剩新证一张可连网
    assert counts["有效计数"] == 1
    assert counts["有效凭证id"] == [new_id]


def test_revoke_arm_does_not_turn_off_lamp(client, joined_device):
    set_policy(client, "旧证即废")
    did = joined_device["device_id"]
    assert lamp_of(client, did) == "亮"

    rotate_to_done(client, did)

    # 即废不得因旧证作废无故熄灯：轮换全程不碰灯
    assert lamp_of(client, did) == "亮"


def test_revoke_job_records_fate_in_verify_hall(client, joined_device):
    set_policy(client, "旧证即废")
    job = rotate_to_done(client, joined_device["device_id"])

    rows = client.get("/api/核读廊/轮换行").json()
    proj = [r for r in rows if r["ref_id"] == job["id"]]
    assert any("完成" in r["projection"] and "旧证即废" in r["projection"] for r in proj)
