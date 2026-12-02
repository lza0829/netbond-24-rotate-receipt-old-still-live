import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Verify() {
  const [rows, setRows] = useState([]);
  const [rotateOnly, setRotateOnly] = useState(false);
  const [sum, setSum] = useState(null);
  const [ledger, setLedger] = useState(null);
  const [err, setErr] = useState("");

  const load = () =>
    Promise.all([api(rotateOnly ? "/核读廊/轮换行" : "/核读廊"), api("/核读廊/摘要"), api("/核读廊/版本钉选")])
      .then(([r, s, l]) => { setRows(r); setSum(s); setLedger(l); })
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
      {ledger && (
        <div className={ledger.全部唯一 ? "ok" : "err"}>
          版本钉选对拍：{ledger.全部唯一 ? "每台设备一个版本号只指向一行" : "存在同号多行冲突，相关版本的握手步没有主"}
          {ledger.设备.map((d) => (
            <div key={d.设备id} className="mono" style={{ marginTop: 4 }}>
              设备{d.设备id}·{d.设备名}：
              {d.逐行版本.map((l) => ` 证${l.凭证id}(v${l.版本}${l.唯一指向 ? "" : "·同号冲突"})`).join("｜")}
              {!d.一号一行 && d.同号冲突.map((c) => `  ⚠ v${c.版本}→行[${c.凭证id.join(",")}]`).join("")}
            </div>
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
      <p className="mono dim">轮换行随在途/提交/打断同步翻；投影含旧证 id、新证 id 与即废/宽限口径；「版本钉选」投影把旧行改写前版本与新行插入时版本抄在一起，三处须指向同一行。</p>
    </div>
  );
}
