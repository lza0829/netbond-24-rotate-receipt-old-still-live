import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Rotate() {
  const [rows, setRows] = useState([]);
  const [devices, setDevices] = useState([]);
  const [rules, setRules] = useState(null);
  const [deviceId, setDeviceId] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const load = () =>
    Promise.all([api("/轮换口"), api("/待入网册"), api("/配网规")])
      .then(([r, d, rule]) => {
        setRows(r);
        const joined = d.filter((x) => x.join_state === "已入网");
        setDevices(joined);
        setRules(rule);
        if (!deviceId && joined[0]) setDeviceId(String(joined[0].id));
      })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => { load(); }, []);

  const inflight = rows.some((r) => r.status === "在途");
  const noJoined = devices.length === 0;
  // 灰态：无已入网设备，或当前有在途轮换（互斥拒开）
  const startDisabled = busy || noJoined || inflight;

  const act = (path, payload, okMsg) => {
    setBusy(true);
    setMsg(""); setErr("");
    return api(path, { method: "POST", body: JSON.stringify(payload) })
      .then(() => { setMsg(okMsg); load(); })
      .catch((e) => setErr(String(e.message || e)))
      .finally(() => setBusy(false));
  };

  return (
    <div className="panel">
      <h2>轮换口</h2>
      <p className="mono dim">
        现读轮换策略：{rules ? rules.rotate_policy : "…"}
        {rules && rules.rotate_policy === "旧证即废"
          ? "（成功即旧证当场收回）"
          : "（成功后新旧两证宽限并行，关闭宽限即收回旧证）"}
      </p>
      <div className="row">
        <select value={deviceId} onChange={(e) => setDeviceId(e.target.value)} disabled={noJoined}>
          {devices.map((d) => <option key={d.id} value={d.id}>{d.id} · {d.name}</option>)}
        </select>
        <button
          disabled={startDisabled}
          title={noJoined ? "无已入网设备" : inflight ? "有在途轮换，互斥拒开" : "开轮换（在途态，旧证不动）"}
          onClick={() => act("/轮换口/开轮换", { device_id: Number(deviceId) }, "已开轮换：在途半截态，待提交或打断")}
        >
          开轮换
        </button>
        <button className="ghost" onClick={() => act("/轮换口/关闭宽限", {}, "宽限关闭：到期旧证已收回")}>
          关闭到期宽限
        </button>
      </div>
      {noJoined && <div className="err">无已入网设备，轮换按钮不可用（未入网误走轮换后端硬拒）。</div>}
      {inflight && <div className="warn">存在在途轮换：先提交或打断，开轮换按钮已置灰。</div>}
      {msg && <div className="ok">{msg}</div>}
      {err && <div className="err">{err}</div>}

      <table>
        <thead><tr><th>编号</th><th>设备</th><th>旧证id</th><th>新证id</th><th>状态</th><th>说明</th><th>动作</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="mono">{r.id}</td>
              <td className="mono">{r.device_id}</td>
              <td className="mono">{r.old_cred_id ?? "-"}</td>
              <td className="mono">{r.new_cred_id ?? "-"}</td>
              <td><span className={"pill" + (r.status === "在途" ? " warn" : r.status === "已回滚" ? " bad" : "")}>{r.status}</span></td>
              <td>{r.detail}</td>
              <td>
                {r.status === "在途" && (
                  <>
                    <button onClick={() => act("/轮换口/提交", { job_id: r.id }, "轮换已提交成功")}>提交</button>
                    <button className="warn" onClick={() => act("/轮换口/打断", { job_id: r.id }, "已打断并回滚到点轮换前")}>打断回滚</button>
                  </>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mono dim">旧证id 与新证id 同屏可见；半截在途时新证为「待挂」不算有效，旧证不动，可去凭证匣按 id 复核。</p>
    </div>
  );
}
