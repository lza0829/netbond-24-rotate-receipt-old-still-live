"""半截轮换回滚：打断必须退到点轮换前，新旧证有效关系可核；回滚后能再开用证。"""
from conftest import cred_rows, rotate_to_done, set_policy


def test_abort_rolls_back_to_before_rotate(client, joined_device):
    set_policy(client, "旧证即废")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]

    before = cred_rows(client, did)
    before_ids = sorted(c["id"] for c in before)

    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    job = r.json()
    assert job["status"] == "在途"
    new_id = job["new_cred_id"]

    # 半截态：待挂新证不算有效，旧证仍有效
    assert client.get(f"/api/凭证匣/{new_id}/复核").json()["可连网"] is False
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is True

    # 打断
    r2 = client.post("/api/轮换口/打断", json={"job_id": job["id"]})
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "已回滚"

    # 退到点轮换前：新证删除，凭证 id 集合与轮换前完全一致
    after = cred_rows(client, did)
    assert sorted(c["id"] for c in after) == before_ids
    assert client.get(f"/api/凭证匣/{new_id}/复核").status_code == 404

    # 旧证有效关系可核：仍可连网
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is True
    counts = client.get(f"/api/凭证匣/设备/{did}/有效计数").json()
    assert counts["有效计数"] == 1 and counts["有效凭证id"] == [old_id]

    # 回退痕有水（回退痕水位旁读）
    marks = client.get("/api/回退痕").json()
    assert any(m["rotate_job_id"] == job["id"] and m["device_id"] == did for m in marks)


def test_rollback_then_start_again_succeeds(client, joined_device):
    set_policy(client, "双证宽限")
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]

    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    first = r.json()
    client.post("/api/轮换口/打断", json={"job_id": first["id"]})

    # 失败后再开用证另题：新的一把轮换能成功
    job = rotate_to_done(client, did, grace_minutes=60)
    assert job["status"] == "已完成"
    assert job["id"] != first["id"]
    # 宽限臂：旧证与新证皆有效
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is True
    assert client.get(f"/api/凭证匣/{job['new_cred_id']}/复核").json()["可连网"] is True


def test_commit_or_abort_twice_is_rejected(client, joined_device):
    set_policy(client, "旧证即废")
    did = joined_device["device_id"]
    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    job = r.json()

    assert client.post("/api/轮换口/提交", json={"job_id": job["id"]}).status_code == 200
    # 已收口任务不可重复提交/回滚
    assert client.post("/api/轮换口/提交", json={"job_id": job["id"]}).status_code == 409
    assert client.post("/api/轮换口/打断", json={"job_id": job["id"]}).status_code == 409


def test_inflight_blocks_second_rotate(client, joined_device):
    did = joined_device["device_id"]
    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    assert r.status_code == 200
    # 同一设备在途轮换互斥拒开
    r2 = client.post("/api/轮换口/开轮换", json={"device_id": did})
    assert r2.status_code == 409


def test_policy_switched_midflight_does_not_change_job_fate(client, joined_device):
    """拧完策略先读再点轮换：开轮换时钉住即废，中途拧成宽限，提交仍按即废执行。"""
    from conftest import set_policy

    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]
    set_policy(client, "旧证即废")
    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    job = r.json()

    # 在途途中把全局策略拧成宽限
    set_policy(client, "双证宽限")

    r2 = client.post("/api/轮换口/提交", json={"job_id": job["id"]})
    assert r2.status_code == 200, r2.text
    # 仍按钉住的即废执行：旧证当场失效
    assert client.get(f"/api/凭证匣/{old_id}/复核").json()["可连网"] is False
    assert client.get(f"/api/凭证匣/{job['new_cred_id']}/复核").json()["可连网"] is True
