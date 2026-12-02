import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Handshake() {
  const [rows, setRows] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [sessionId, setSessionId] = useState("");
  const [pinVer, setPinVer] = useState("");
  const [err, setErr] = useState("");
  const load = () => Promise.all([api("/握手轨"), api("/配网闸")]).then(([h, s]) => { setRows(h); setSessions(s); if (!sessionId && s[0]) setSessionId(String(s[0].id)); }).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);

  const step = (ok) => {
    setErr("");
    const payload = { session_id: Number(sessionId), ok };
    // 显式带版本：这一步按 (设备, 版本) 钉唯一行；留空则由后端取会话/最新行版本
    if (pinVer.trim() !== "") payload.token_ver = Number(pinVer);
    api("/握手轨/推进一步", { method: "POST", body: JSON.stringify(payload) })
      .then(load)
      .catch((e) => setErr(String(e.message || e)));
  };

  return (
    <div className="panel">
      <h2>握手轨</h2>
      <div className="row">
        <select value={sessionId} onChange={(e) => setSessionId(e.target.value)}>
          {sessions.map((s) => <option key={s.id} value={s.id}>会话{s.id} · {s.status}</option>)}
        </select>
        <input
          value={pinVer}
          onChange={(e) => setPinVer(e.target.value)}
          placeholder="钉选版本号（留空取最新）"
          style={{ width: 190 }}
        />
        <button onClick={() => step(true)}>推进一步</button>
        <button className="warn" onClick={() => step(false)}>故意失败</button>
      </div>
      <p className="mono dim">一个设备上一个版本号只能指向一行：带版本走步时回执会钉住命中凭证行；同号两行会被硬拒（409·这一步没有主）。</p>
      {err && <div className="err">{err}</div>}
      <table>
        <thead><tr><th>编号</th><th>会话</th><th>步号</th><th>版本</th><th>命中行</th><th>结果</th><th>时间</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="mono">{r.id}</td>
              <td className="mono">{r.session_id}</td>
              <td className="mono">{r.step_no}</td>
              <td className="mono">{r.token_ver ?? "—"}</td>
              <td className="mono">{r.cred_id ?? "—"}</td>
              <td><span className={"pill" + (r.result === "失败" ? " bad" : "")}>{r.result}</span></td>
              <td className="mono">{r.at}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
