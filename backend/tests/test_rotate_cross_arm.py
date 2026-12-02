"""旧证命运分叉断言：同一「已入网轮换成功」场景，两臂对旧证是否仍有效须相反可核。

两台种子已入网设备各走一条策略臂，成功后按各自旧证 id 再读对拍，
新证有效性分开验；并核在线灯、待入网册、配网规、核读廊全程一致。
"""
from conftest import lamp_of, rotate_to_done, set_policy


def _two_joined_devices(client):
    devs = [d for d in client.get("/api/待入网册").json() if d["join_state"] == "已入网"]
    assert len(devs) >= 2, "种子应至少提供两台已入网设备供两臂独立验证"
    return devs[0]["id"], devs[1]["id"]


def _old_cred(client, device_id):
    creds = [c for c in client.get("/api/凭证匣").json() if c["device_id"] == device_id]
    return max(creds, key=lambda c: c["id"])["id"]


def test_two_arms_opposite_old_cred_fate(client):
    rev_dev, grace_dev = _two_joined_devices(client)
    rev_old = _old_cred(client, rev_dev)
    grace_old = _old_cred(client, grace_dev)

    # 即废臂
    set_policy(client, "旧证即废")
    rev_job = rotate_to_done(client, rev_dev)
    # 宽限臂（全局策略切换，互不影响已完成的即废结果）
    set_policy(client, "双证宽限")
    grace_job = rotate_to_done(client, grace_dev, grace_minutes=60)

    rev_old_check = client.get(f"/api/凭证匣/{rev_old}/复核").json()
    grace_old_check = client.get(f"/api/凭证匣/{grace_old}/复核").json()

    # 核心分叉断言：两边答案相反可核
    assert rev_old_check["可连网"] is False
    assert grace_old_check["可连网"] is True
    assert rev_old_check["可连网"] != grace_old_check["可连网"]

    # 新证有效性分开验：两臂新证都独立有效
    assert client.get(f"/api/凭证匣/{rev_job['new_cred_id']}/复核").json()["可连网"] is True
    assert client.get(f"/api/凭证匣/{grace_job['new_cred_id']}/复核").json()["可连网"] is True


def test_full_walkthrough_all_observables_after_success(client):
    """轮换成功后立刻读旧证、新证、在线灯、待入网册，再翻配网规与核读廊。"""
    dev_id, _ = _two_joined_devices(client)
    old_id = _old_cred(client, dev_id)
    set_policy(client, "旧证即废")
    job = rotate_to_done(client, dev_id)

    # 旧证 / 新证两行
    old_check = client.get(f"/api/凭证匣/{old_id}/复核").json()
    new_check = client.get(f"/api/凭证匣/{job['new_cred_id']}/复核").json()
    assert old_check["可连网"] is False and new_check["可连网"] is True

    # 在线灯旁读：不熄灯
    assert lamp_of(client, dev_id) == "亮"

    # 待入网册：仍为已入网
    devs = {d["id"]: d for d in client.get("/api/待入网册").json()}
    assert devs[dev_id]["join_state"] == "已入网"

    # 配网规现读
    rules = client.get("/api/配网规").json()
    assert rules["rotate_policy"] == "旧证即废"

    # 核读廊轮换行同步翻
    proj = client.get("/api/核读廊/轮换行").json()
    assert any(r["ref_id"] == job["id"] and "完成" in r["projection"] for r in proj)


def test_strategy_rejects_unknown_policy(client):
    """站规硬钉：轮换策略只能一种听法，集合外的值拒写。"""
    cur = client.get("/api/配网规").json()
    cur["rotate_policy"] = "随便都有效"
    r = client.post("/api/配网规", json=cur)
    assert r.status_code == 400
    # 现读未被污染
    assert client.get("/api/配网规").json()["rotate_policy"] == "旧证即废"
