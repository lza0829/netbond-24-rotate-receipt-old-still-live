"""宽限臂：轮换成功后新旧两证皆有效，有效计数分开核且与匣面逐行一致。"""
from conftest import cred_rows, rotate_to_done, set_policy


def test_grace_arm_both_creds_valid(client, joined_device):
    set_policy(client, "双证宽限")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]

    job = rotate_to_done(client, did, grace_minutes=60)
    new_id = job["new_cred_id"]

    old_check = client.get(f"/api/凭证匣/{old_id}/复核").json()
    new_check = client.get(f"/api/凭证匣/{new_id}/复核").json()

    # 宽限臂：旧证仍有效（与即废臂相反），新证也有效
    assert old_check["可连网"] is True
    assert old_check["库内状态"] == "有效" and old_check["宽限至"]
    assert new_check["可连网"] is True


def test_grace_valid_counts_match_box_rows(client, joined_device):
    set_policy(client, "双证宽限")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]
    job = rotate_to_done(client, did, grace_minutes=60)
    new_id = job["new_cred_id"]

    counts = client.get(f"/api/凭证匣/设备/{did}/有效计数").json()
    # 两证有效计数分开核
    assert sorted(counts["有效凭证id"]) == sorted([old_id, new_id])
    assert counts["有效计数"] == 2

    # 相加须与匣面逐行一致：匣面该设备的有效行数 == 有效计数
    box_valid = [c for c in cred_rows(client, did) if c["status"] == "有效"]
    assert len(box_valid) == counts["有效计数"]
    per_line = {row["凭证id"]: row["可连网"] for row in counts["逐行"]}
    assert per_line[old_id] is True and per_line[new_id] is True
