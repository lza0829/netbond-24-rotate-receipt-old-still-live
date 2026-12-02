"""版本钉选对拍：同一台设备上，一个版本号只能指向一行。

对应轮换续篇站规（题述口径）：
- 轮换提交不得把旧行版本号回抄成新行的数；旧行留「改写前版本」，新行带「插入时版本」。
- 握手下一步按 (设备, 版本) 钉唯一行；两个版本各走一步，留成两条回执；
  两行同版本都能被命中时这一步没有主，后端 409 硬拒且不落假成功。
- 轮换当时的半步回执把版本/行钉死，轮换不改写历史回执；隔几秒再走命中行不换。
- 匣里两行、核读廊版本账、步回执三处指向同一行；跨设备同版本号互不命中。
- 提交中途切断整体回退、打断退到轮换前；重启后版本还在，启动绝不改写版本假装分开。
- 在线灯全程不动；旧证即废/双证宽限两种命运本次都不改变。
"""
from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import lamp_of, set_policy


BACKEND = Path(__file__).resolve().parents[1]


def _joined_devices(client):
    devs = [d for d in client.get("/api/待入网册").json() if d["join_state"] == "已入网"]
    assert len(devs) >= 2, "种子应提供两台已入网设备"
    return devs[0]["id"], devs[1]["id"]


def _cred_map(client, device_id):
    rows = [c for c in client.get("/api/凭证匣").json() if c["device_id"] == device_id]
    return {c["id"]: c for c in rows}, rows


def _ledger_lines(client, device_id):
    led = client.get(f"/api/核读廊/版本钉选?device_id={device_id}").json()["设备"][0]
    return led


def _open_session(client, device_id):
    r = client.post("/api/配网闸/开闸", json={"device_id": device_id})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _step(client, session_id, version=None, ok=True, raw_key="token_ver"):
    payload = {"session_id": session_id, "ok": ok}
    if version is not None:
        payload[raw_key] = version
    r = client.post("/api/握手轨/推进一步", json=payload)
    return r


def _steps_of(client, session_id):
    return [s for s in client.get("/api/握手轨").json() if s["session_id"] == session_id]


def _forge_same_version(db_path: Path, cred_id: int, version: int) -> None:
    """绕过服务层直接把某行版本改成目标数，伪造「写到一半两行同版本」的库态。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("UPDATE credentials SET token_ver=? WHERE id=?", (version, cred_id))
        conn.commit()
    finally:
        conn.close()


def _boot(db_path: Path) -> TestClient:
    """以同一库文件重新拉起应用（模拟服务重启），模块态干净。"""
    import os
    os.environ["NETBOND_DB"] = str(db_path)
    for name in list(sys.modules):
        if name.startswith("app"):
            del sys.modules[name]
    sys.path.insert(0, str(BACKEND))
    import app.main as main_mod  # noqa: E402
    return TestClient(main_mod.app)


# ---------------------------------------------------------------------------
# 1. 轮换成功后：两行版本各自唯一，回抄病灶消除；两臂命运都不受影响
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("policy", ["旧证即废", "双证宽限"])
def test_rotation_leaves_one_version_per_row(client, joined_device, policy):
    set_policy(client, policy)
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]
    old_ver = client.get(f"/api/凭证匣/{old_id}/复核").json()["版本"]

    r = client.post("/api/轮换口/开轮换", json={"device_id": did})
    assert r.status_code == 200, r.text
    job = r.json()
    new_id = job["new_cred_id"]
    new_ver_at_insert = client.get(f"/api/凭证匣/{new_id}/复核").json()["版本"]
    assert new_ver_at_insert == old_ver + 1

    r2 = client.post("/api/轮换口/提交", json={"job_id": job["id"]})
    assert r2.status_code == 200, r2.text

    box, rows = _cred_map(client, did)
    assert set(box) == {old_id, new_id}
    # 旧行保留改写前版本，新行带插入时版本：没有被改成同一个数
    assert box[old_id]["token_ver"] == old_ver
    assert box[new_id]["token_ver"] == new_ver_at_insert
    assert box[old_id]["token_ver"] != box[new_id]["token_ver"]

    # 版本账：每个版本只指向一行
    led = _ledger_lines(client, did)
    assert led["一号一行"] is True and led["同号冲突"] == []
    ver_to_ids = {}
    for line in led["逐行版本"]:
        ver_to_ids.setdefault(line["版本"], []).append(line["凭证id"])
        assert line["唯一指向"] is True
    assert ver_to_ids == {old_ver: [old_id], new_ver_at_insert: [new_id]}

    # 轮换口扫描不到同号冲突；核读廊轮换行有版本钉选投影
    assert client.get("/api/轮换口").status_code == 200
    hall = client.get("/api/核读廊/轮换行").json()
    pin_proj = [p for p in hall if p["ref_id"] == job["id"] and "版本钉选" in p["projection"]]
    assert len(pin_proj) == 1
    assert f"旧行{old_id}留v{old_ver}" in pin_proj[0]["projection"]
    assert f"新行{new_id}带v{new_ver_at_insert}" in pin_proj[0]["projection"]

    # 灯不动
    assert lamp_of(client, did) == "亮"


# ---------------------------------------------------------------------------
# 2. 旗舰对拍：半步回执 → 轮换 → 隔几秒 → 两个版本各走一步留两条回执，
#    匣里两行 / 核读廊账 / 回执三处指向同一行，历史回执不被撕贴
# ---------------------------------------------------------------------------

def test_two_version_keys_pin_two_rows_three_places_agree(client):
    rev_dev, grace_dev = _joined_devices(client)
    did = grace_dev  # 宽限臂：换完两行都还在，便于同屏对抄
    set_policy(client, "双证宽限")

    box_before, _ = _cred_map(client, did)
    old_id = max(box_before)  # 种子该设备唯一旧证
    old_ver = box_before[old_id]["token_ver"]

    sid = _open_session(client, did)

    # 轮换当时旧证正握在半步上：第一步就按改写前版本钉在旧行
    pre = _step(client, sid, version=old_ver)
    assert pre.status_code == 200, pre.text
    pre_receipt = pre.json()
    pre_step_id = pre_receipt["id"]
    assert pre_receipt["token_ver"] == old_ver
    assert pre_receipt["cred_id"] == old_id
    assert pre_receipt["版本"] == old_ver
    assert pre_receipt["命中凭证id"] == old_id

    # 从轮换口按下去：开轮换 -> 提交
    r = client.post("/api/轮换口/开轮换", json={"device_id": did, "grace_minutes": 60})
    assert r.status_code == 200, r.text
    job = r.json()
    new_id = job["new_cred_id"]
    box_mid, _ = _cred_map(client, did)
    new_ver = box_mid[new_id]["token_ver"]
    assert new_ver == old_ver + 1
    assert box_mid[old_id]["token_ver"] == old_ver  # 在途半截旧行原样

    r2 = client.post("/api/轮换口/提交", json={"job_id": job["id"]})
    assert r2.status_code == 200, r2.text

    # 轮换口按下与握手轨下一步隔开几秒：命中行不得换成另一种版本
    time.sleep(2)

    box_after, _ = _cred_map(client, did)
    assert box_after[old_id]["token_ver"] == old_ver
    assert box_after[new_id]["token_ver"] == new_ver

    # 只拿改写前的版本走一步：只落旧行，新行不能被同一个版本命中
    r_old = _step(client, sid, version=old_ver)
    assert r_old.status_code == 200, r_old.text
    receipt_old = r_old.json()
    assert receipt_old["token_ver"] == old_ver
    assert receipt_old["cred_id"] == old_id
    assert receipt_old["result"] == "通过"

    # 只拿插入时的版本走一步：只落新行，旧行不能带着同一个数再被命中
    r_new = _step(client, sid, version=new_ver)
    assert r_new.status_code == 200, r_new.text
    receipt_new = r_new.json()
    assert receipt_new["token_ver"] == new_ver
    assert receipt_new["cred_id"] == new_id
    assert receipt_new["result"] == "通过"

    # 分成两次留：两条不同的步记录，且与轮换前的半步回执共三条
    steps = _steps_of(client, sid)
    by_id = {s["id"]: s for s in steps}
    assert {receipt_old["id"], receipt_new["id"], pre_step_id} <= set(by_id)
    assert by_id[receipt_old["id"]]["cred_id"] == old_id
    assert by_id[receipt_new["id"]]["cred_id"] == new_id

    # 历史半步回执原样：版本仍对得上改写前那一行，没有被贴到新行凑数
    hist = by_id[pre_step_id]
    assert hist["token_ver"] == old_ver and hist["cred_id"] == old_id
    assert hist["版本"] == old_ver and hist["命中行"] == old_id
    box_now, _ = _cred_map(client, did)
    assert box_now[hist["cred_id"]]["token_ver"] == hist["token_ver"]

    # 三处对拍：回执版本 == 匣里该行版本 == 核读廊版本账该行版本
    ledger = _ledger_lines(client, did)
    ledger_by_cred = {l["凭证id"]: l for l in ledger["逐行版本"]}
    for receipt in (pre_receipt, receipt_old, receipt_new):
        cid = receipt["cred_id"]
        ver = receipt["token_ver"]
        assert box_now[cid]["token_ver"] == ver
        assert ledger_by_cred[cid]["版本"] == ver
        assert ledger_by_cred[cid]["唯一指向"] is True
        assert f"版本{ver}·命中行{cid}" in receipt["detail"]

    # 核读廊廊面：没有把同号冲突当成分开；轮换行里有两行两版本的钉选投影
    hall_all = client.get("/api/核读廊").json()
    assert not any(p.get("kind") == "版本" and "同号多行" in p.get("projection", "") for p in hall_all)
    rot_rows = client.get("/api/核读廊/轮换行").json()
    pin_lines = [p["projection"] for p in rot_rows if p["ref_id"] == job["id"] and "版本钉选" in p["projection"]]
    assert any(f"旧行{old_id}留v{old_ver}" in p and f"新行{new_id}带v{new_ver}" in p for p in pin_lines)

    # 灯始终没被这套版本动作碰过
    assert lamp_of(client, did) == "亮"


# ---------------------------------------------------------------------------
# 3. 跨设备：没有轮换的那台版本数碰巧一样，不能被这台的下一步命中
# ---------------------------------------------------------------------------

def test_cross_device_same_version_hits_own_row_only(client):
    rot_dev, plain_dev = _joined_devices(client)

    rot_box_before, _ = _cred_map(client, rot_dev)
    rot_old_id = max(rot_box_before)
    shared_ver = rot_box_before[rot_old_id]["token_ver"]  # 种子两台都是 v1

    plain_box, plain_rows = _cred_map(client, plain_dev)
    assert len(plain_rows) == 1
    plain_id = plain_rows[0]["id"]
    assert plain_box[plain_id]["token_ver"] == shared_ver  # 版本数碰巧一样

    # rot_dev 轮换一把（即废臂即可，命运不判）
    set_policy(client, "旧证即废")
    job = client.post("/api/轮换口/开轮换", json={"device_id": rot_dev}).json()
    assert client.post("/api/轮换口/提交", json={"job_id": job["id"]}).status_code == 200

    # 轮换这台拿共享版本走一步：只能落它自己的旧行
    sid_rot = _open_session(client, rot_dev)
    r = _step(client, sid_rot, version=shared_ver)
    assert r.status_code == 200, r.text
    assert r.json()["cred_id"] == rot_old_id
    assert r.json()["token_ver"] == shared_ver

    # 没轮换的那台再握一步：回执版本仍是它自己的行
    sid_plain = _open_session(client, plain_dev)
    rp = _step(client, sid_plain, version=shared_ver)
    assert rp.status_code == 200, rp.text
    receipt = rp.json()
    assert receipt["token_ver"] == shared_ver
    assert receipt["cred_id"] == plain_id
    assert receipt["命中凭证id"] == plain_id

    # 它每一行的版本都不变；再走一步还是它自己的行
    rp2 = _step(client, sid_plain, version=shared_ver)
    assert rp2.status_code == 200, rp2.text
    assert rp2.json()["cred_id"] == plain_id
    plain_after, plain_rows_after = _cred_map(client, plain_dev)
    assert [c["id"] for c in plain_rows_after] == [plain_id]
    assert plain_after[plain_id]["token_ver"] == shared_ver

    # 版本账按设备隔离：两台的 v1 各自只指自己那一行，互不串
    rot_led = _ledger_lines(client, rot_dev)
    plain_led = _ledger_lines(client, plain_dev)
    rot_v1 = [l["凭证id"] for l in rot_led["逐行版本"] if l["版本"] == shared_ver]
    plain_v1 = [l["凭证id"] for l in plain_led["逐行版本"] if l["版本"] == shared_ver]
    assert rot_v1 == [rot_old_id]
    assert plain_v1 == [plain_id]


# ---------------------------------------------------------------------------
# 4. 两行同版本且都能被命中：这一步没有主——409 硬拒、不落步、廊上亮冲突
# ---------------------------------------------------------------------------

def test_duplicate_version_step_has_no_master_and_hall_flags_it(client, joined_device):
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]
    set_policy(client, "旧证即废")
    job = client.post("/api/轮换口/开轮换", json={"device_id": did}).json()
    new_id = job["new_cred_id"]
    assert client.post("/api/轮换口/提交", json={"job_id": job["id"]}).status_code == 200

    # 模拟「写到一半，旧行版本被改成和新证同一个数」的库态
    dup_ver = client.get(f"/api/凭证匣/{new_id}/复核").json()["版本"]
    _forge_same_version(Path(client._tmp.name) / "test.db", old_id, dup_ver)

    sid = _open_session(client, did)

    # 显式按同号版本走成功步：两行一起命中 → 没有主，409
    r = _step(client, sid, version=dup_ver)
    assert r.status_code == 409
    assert "没有主" in r.json()["detail"]
    assert str(old_id) in r.json()["detail"] and str(new_id) in r.json()["detail"]

    # 不带版本（默认取最新行版本=同号数）同样硬拒，不再伪造「版本命中x」通过
    r_default = _step(client, sid)
    assert r_default.status_code == 409
    assert "没有主" in r_default.json()["detail"]

    # 改写前的旧版本号在两行都被改成同数后已无行可指 → 无主
    r_missing = _step(client, sid, version=dup_ver - 1)
    assert r_missing.status_code == 409
    assert "无主" in r_missing.json()["detail"]

    # 三次被拒都没有留下任何握手步
    assert _steps_of(client, sid) == []

    # 核读廊版本账如实报冲突，不把一个数当成已分开
    led = client.get(f"/api/核读廊/版本钉选?device_id={did}").json()
    assert led["全部唯一"] is False
    dev_led = led["设备"][0]
    assert any(c["版本"] == dup_ver and sorted(c["凭证id"]) == sorted([old_id, new_id])
               for c in dev_led["同号冲突"])

    # 廊面有「版本」冲突投影，把同一个数和两行 id 一起抄出来
    hall = client.get("/api/核读廊").json()
    conflict_rows = [p for p in hall if p.get("kind") == "版本" and "同号多行" in p.get("projection", "")]
    assert conflict_rows, "核读廊必须投影同号多行冲突"
    proj = conflict_rows[0]["projection"]
    assert f"版本{dup_ver}" in proj and str(old_id) in proj and str(new_id) in proj and "无主" in proj

    # 灯依旧不动
    assert lamp_of(client, did) == "亮"


# ---------------------------------------------------------------------------
# 5. 切断/打断的原子性：回退后两行版本回到按下之前；他台不受影响
# ---------------------------------------------------------------------------

def test_abort_and_commit_fault_restore_versions(client, joined_device):
    import unittest.mock as mock
    import app.services.rotation as rot_svc

    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]
    set_policy(client, "双证宽限")
    old_ver = client.get(f"/api/凭证匣/{old_id}/复核").json()["版本"]

    # 5a. 设计内的「打断」：整体退到点轮换前，版本原样
    job1 = client.post("/api/轮换口/开轮换", json={"device_id": did}).json()
    new1 = job1["new_cred_id"]
    new1_ver = client.get(f"/api/凭证匣/{new1}/复核").json()["版本"]
    assert new1_ver == old_ver + 1
    ra = client.post("/api/轮换口/打断", json={"job_id": job1["id"]})
    assert ra.status_code == 200, ra.text
    assert ra.json()["status"] == "已回滚"

    box, rows = _cred_map(client, did)
    assert [c["id"] for c in rows] == [old_id]  # 待挂新证删除
    assert box[old_id]["token_ver"] == old_ver  # 旧行版本回到按下之前

    # 5b. 提交途中「切断」（投影写入点故障）：整笔事务回退，回执不会假在
    job2 = client.post("/api/轮换口/开轮换", json={"device_id": did}).json()
    new2 = job2["new_cred_id"]
    new2_ver = client.get(f"/api/凭证匣/{new2}/复核").json()["版本"]
    assert new2_ver == old_ver + 1

    with mock.patch.object(rot_svc, "_proj", side_effect=RuntimeError("cut during commit")):
        rc = client.post("/api/轮换口/提交", json={"job_id": job2["id"]})
    assert rc.status_code == 500

    # job 仍在途；新证行还在但退回「待挂」（新证转有效的 UPDATE 一并回退）
    job_now = client.get(f"/api/轮换口/{job2['id']}").json()
    assert job_now["status"] == "在途"
    new_check = client.get(f"/api/凭证匣/{new2}/复核").json()
    assert new_check["库内状态"] == "待挂" and new_check["可连网"] is False
    # 两行版本都回到按下提交之前：旧行仍是改写前版本，新行仍是插入时版本
    old_check = client.get(f"/api/凭证匣/{old_id}/复核").json()
    assert old_check["版本"] == old_ver
    assert new_check["版本"] == new2_ver

    # 故障解除后同一 job 可正常提交，版本仍各自唯一
    rc2 = client.post("/api/轮换口/提交", json={"job_id": job2["id"]})
    assert rc2.status_code == 200, rc2.text
    assert rc2.json()["status"] == "已完成"
    box2, _ = _cred_map(client, did)
    assert box2[old_id]["token_ver"] == old_ver
    assert box2[new2]["token_ver"] == new2_ver

    # 5c. 没轮换的那台全程不受影响，握一步回执仍是自己的行
    _, plain_dev = _joined_devices(client)
    plain_rows = [c for c in client.get("/api/凭证匣").json() if c["device_id"] == plain_dev]
    plain_id = plain_rows[0]["id"]
    plain_ver = plain_rows[0]["token_ver"]
    sid = _open_session(client, plain_dev)
    rp = _step(client, sid, version=plain_ver)
    assert rp.status_code == 200, rp.text
    assert rp.json()["cred_id"] == plain_id and rp.json()["token_ver"] == plain_ver


# ---------------------------------------------------------------------------
# 6. 拉起 persistence：重启后两行版本还在；启动不改写版本假装分开
# ---------------------------------------------------------------------------

def test_restart_persists_versions_and_startup_never_rewrites(tmp_path):
    db_path = tmp_path / "restart.db"

    # 第一次拉起：种子 + 一轮宽限轮换，留下两行两版本
    c1 = _boot(db_path)
    with c1:
        devs = [d for d in c1.get("/api/待入网册").json() if d["join_state"] == "已入网"]
        did = devs[0]["id"]
        creds = [c for c in c1.get("/api/凭证匣").json() if c["device_id"] == did]
        old_id = max(c["id"] for c in creds)
        old_ver = next(c["token_ver"] for c in creds if c["id"] == old_id)
        r = c1.post("/api/轮换口/开轮换", json={"device_id": did, "grace_minutes": 60})
        assert r.status_code == 200, r.text
        job = r.json()
        new_id = job["new_cred_id"]
        assert c1.post("/api/轮换口/提交", json={"job_id": job["id"]}).status_code == 200
        snapshot = {c["id"]: c["token_ver"]
                     for c in c1.get("/api/凭证匣").json() if c["device_id"] == did}
        assert snapshot[old_id] == old_ver and snapshot[new_id] == old_ver + 1

    # 第二次拉起（同库文件）：先读两行版本，必须与重启前完全一致
    c2 = _boot(db_path)
    with c2:
        after = {c["id"]: c["token_ver"]
                 for c in c2.get("/api/凭证匣").json() if c["device_id"] == did}
        assert after == snapshot, "重启不得改写凭证版本"
        led = c2.get(f"/api/核读廊/版本钉选?device_id={did}").json()
        assert led["全部唯一"] is True

        # 重启后再按下一步：旧版本仍命中旧行
        sid = c2.post("/api/配网闸/开闸", json={"device_id": did}).json()["id"]
        rs = c2.post("/api/握手轨/推进一步",
                     json={"session_id": sid, "token_ver": old_ver})
        assert rs.status_code == 200, rs.text
        assert rs.json()["cred_id"] == old_id and rs.json()["token_ver"] == old_ver
        c2.post(f"/api/配网闸/{sid}/关闸")

    # 人为制造同号两行后第三次拉起：启动迁移不得把版本改成不同数来假装分开
    _forge_same_version(db_path, old_id, snapshot[new_id])
    c3 = _boot(db_path)
    with c3:
        forged = {c["id"]: c["token_ver"]
                  for c in c3.get("/api/凭证匣").json() if c["device_id"] == did}
        assert forged[old_id] == forged[new_id], "启动不得自行修复同号版本"
        led = c3.get(f"/api/核读廊/版本钉选?device_id={did}").json()
        assert led["全部唯一"] is False
        sid2 = c3.post("/api/配网闸/开闸", json={"device_id": did}).json()["id"]
        rg = c3.post("/api/握手轨/推进一步",
                     json={"session_id": sid2, "token_ver": forged[new_id]})
        assert rg.status_code == 409 and "没有主" in rg.json()["detail"]


# ---------------------------------------------------------------------------
# 7. 回执版本字段的多种写法都能钉到同一行（token_ver / version / 版本）
# ---------------------------------------------------------------------------

def test_step_accepts_version_aliases(client, joined_device):
    did, old_id = joined_device["device_id"], joined_device["old_cred_id"]
    old_ver = client.get(f"/api/凭证匣/{old_id}/复核").json()["版本"]
    sid = _open_session(client, did)

    # 写法一：标准列名 token_ver（helper 默认键）
    r1 = _step(client, sid, version=old_ver)
    assert r1.status_code == 200, r1.text
    assert r1.json()["cred_id"] == old_id and r1.json()["token_ver"] == old_ver

    # 写法二：中文键「版本」
    r_cn = client.post("/api/握手轨/推进一步",
                       json={"session_id": sid, "版本": old_ver})
    assert r_cn.status_code == 200, r_cn.text
    assert r_cn.json()["cred_id"] == old_id and r_cn.json()["版本"] == old_ver

    # 写法三：英文别名 version（第三步，会话满三步收口，仍须钉同一行）
    r_alias = client.post("/api/握手轨/推进一步",
                          json={"session_id": sid, "version": old_ver})
    assert r_alias.status_code == 200, r_alias.text
    assert r_alias.json()["cred_id"] == old_id
