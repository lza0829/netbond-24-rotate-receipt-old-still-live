import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Verify() {
  const [rows, setRows] = useState([]);
  const [rotateOnly, setRotateOnly] = useState(false);
  const [sum, setSum] = useState(null);
  const [err, setErr] = useState("");

  const load = () =>
    Promise.all([api(rotateOnly ? "/核读廊/轮换行" : "/核读廊"), api("/核读廊/摘要")])
      .then(([r, s]) => { setRows(r); setSum(s); })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => { load(); }, [rotateOnly]);

  return (
    <div className="panel">
      <h2>核读廊</h2>
      <div className="row">
        <button className={"ghost" + (rotateOnly ? " on" : "")} onClick={() => setRotateOnly((v) => !v)}>
          {rotateOnly ? "只看轮换行（点击显示全部）" : "只看轮换行"}
        </button>
      </div>
      {sum && (
        <div className="stats">
          {Object.entries(sum).map(([k, v]) => (
            <div className="stat" key={k}><span>{k}</span><b>{v}</b></div>
          ))}
        </div>
      )}
      {err && <div className="err">{err}</div>}
      <table>
        <thead><tr><th>编号</th><th>种类</th><th>引用</th><th>投影</th><th>时间</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className={r.kind === "轮换" ? "row-rotate" : ""}>
              <td className="mono">{r.id}</td>
              <td><span className="pill">{r.kind}</span></td>
              <td className="mono">{r.ref_id}</td>
              <td>{r.projection}</td>
              <td className="mono">{r.at}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mono dim">轮换行随在途/提交/打断同步翻；投影含旧证 id、新证 id 与即废/宽限口径。</p>
    </div>
  );
}
