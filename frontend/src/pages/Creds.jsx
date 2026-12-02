import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Creds() {
  const [rows, setRows] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [sessionId, setSessionId] = useState("");
  const [ssid, setSsid] = useState("home-edge");
  const [checks, setChecks] = useState({});
  const [counts, setCounts] = useState({});
  const [err, setErr] = useState("");

  const load = () =>
    Promise.all([api("/凭证匣"), api("/配网闸")])
      .then(([c, s]) => { setRows(c); setSessions(s); if (!sessionId && s[0]) setSessionId(String(s[0].id)); })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => { load(); }, []);

  const devices = [...new Set(rows.map((r) => r.device_id))];

  const recheck = (id) =>
    api(`/凭证匣/${id}/复核`)
      .then((d) => setChecks((m) => ({ ...m, [id]: d })))
      .catch((e) => setErr(String(e.message || e)));

  const loadCounts = (deviceId) =>
    api(`/凭证匣/设备/${deviceId}/有效计数`)
      .then((d) => setCounts((m) => ({ ...m, [deviceId]: d })))
      .catch((e) => setErr(String(e.message || e)));

  const cur = sessions.find((s) => String(s.id) === String(sessionId));

  return (
    <div className="panel">
      <h2>凭证匣</h2>
      <div className="row">
        <select value={sessionId} onChange={(e) => setSessionId(e.target.value)}>
          {sessions.map((s) => <option key={s.id} value={s.id}>会话{s.id} · 设备{s.device_id} · {s.status}</option>)}
        </select>
        <input value={ssid} onChange={(e) => setSsid(e.target.value)} />
        <button
          disabled={!cur}
          onClick={() => api("/凭证匣/下发", { method: "POST", body: JSON.stringify({ device_id: cur?.device_id, session_id: Number(sessionId), ssid }) }).then(load).catch((e) => setErr(String(e.message || e)))}
        >
          下发
        </button>
      </div>
      {err && <div className="err">{err}</div>}

      <div className="row">
        {devices.map((did) => (
          <button key={did} className="ghost" onClick={() => loadCounts(did)}>核设备{did}有效计数</button>
        ))}
      </div>
      {Object.entries(counts).map(([did, c]) => (
        <div key={did} className="ok mono">
          设备{did}：有效计数 {c.有效计数} · 有效凭证id [{c.有效凭证id.join(", ")}]
          <div className="dim">
            {c.逐行.map((l) => `证${l.凭证id}(v${l.版本},${l.库内状态})=${l.可连网 ? "可连网" : "不可"}`).join(" ｜ ")}
          </div>
        </div>
      ))}

      <table>
        <thead><tr><th>编号(证id)</th><th>设备</th><th>会话</th><th>SSID</th><th>版本</th><th>库内状态</th><th>宽限至</th><th>复核</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="mono">{r.id}</td>
              <td className="mono">{r.device_id}</td>
              <td className="mono">{r.session_id ?? "-"}</td>
              <td>{r.ssid}</td>
              <td className="mono">v{r.token_ver}</td>
              <td><span className={"pill" + (r.status !== "有效" ? " bad" : "")}>{r.status}</span></td>
              <td className="mono dim">{r.grace_until ?? "-"}</td>
              <td>
                <button className="ghost" onClick={() => recheck(r.id)}>按id再读</button>
                {checks[r.id] && (
                  <div className={"mono " + (checks[r.id].可连网 ? "ok" : "bad")}>
                    {checks[r.id].可连网 ? "可连网" : "不可连网"} · {checks[r.id].口径}
                  </div>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
