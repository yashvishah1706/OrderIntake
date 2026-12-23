"use client";
import { useState } from "react";

export default function Page() {
  const [token, setToken] = useState("");
  const [data, setData] = useState(null);
  const [message, setMessage] = useState("");

  async function call(path, options = {}) {
    const r = await fetch(`/api${path}`, { ...options, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" } });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.detail || "Something went wrong");
    return body;
  }
  async function load() {
    try { setData(await call("/orders")); } catch (e) { setMessage(e.message); }
  }
  async function upload(file) {
    try {
      const o = await call(`/documents?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
      setMessage(`${file.name}: ${o.status}`);
      await load();
    } catch (e) { setMessage(e.message); }
  }
  return (
    <main>
      <h1>Orders waiting for review</h1>
      <p>
        <input aria-label="Access token" type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="Access token" />{" "}
        <button onClick={load}>Open queue</button>{" "}
        <input aria-label="Upload order" type="file" accept=".pdf,.eml" onChange={(e) => e.target.files[0] && upload(e.target.files[0])} />
      </p>
      <p role="status">{message}</p>
      {data && data.orders.length === 0 && <p>Nothing to review.</p>}
      {data?.orders.map((o) => <Order key={o.id} order={o} parts={data.parts} token={token} call={call} done={(m) => { setMessage(m); load(); }} fail={setMessage} />)}
    </main>
  );
}

function Order({ order, parts, token, call, done, fail }) {
  const [customer, setCustomer] = useState(order.customer || "");
  const [po, setPo] = useState(order.po || "");
  const [lines, setLines] = useState(order.lines.map((l) => ({ ...l, part: l.part || "" })));
  const edit = (i, key, value) => setLines(lines.map((l, j) => (j === i ? { ...l, [key]: value } : l)));

  async function original() {
    try {
      const r = await fetch(`/api/orders/${order.id}/original`, { headers: { Authorization: `Bearer ${token}` } });
      if (!r.ok) throw new Error((await r.json()).detail);
      window.open(URL.createObjectURL(await r.blob()), "_blank");
    } catch (e) { fail(e.message); }
  }

  async function send(action, body) {
    try {
      const o = await call(`/orders/${order.id}/${action}`, { method: "POST", body: body && JSON.stringify(body) });
      done(`Order ${order.id}: ${o.status}${o.erp_id ? " as " + o.erp_id : ""}`);
    } catch (e) { fail(e.message); }
  }
  return (
    <section aria-label={`Order ${order.id}`} style={{ border: "1px solid #ccc", borderRadius: 8, padding: 16, marginBottom: 16 }}>
      <p><strong>Why it stopped:</strong> {order.reasons.join("; ")}</p>
      <label>Customer <input value={customer} onChange={(e) => setCustomer(e.target.value)} /></label>{" "}
      <label>PO <input value={po} onChange={(e) => setPo(e.target.value)} /></label>
      <p><button onClick={original}>See original</button></p>
      {order.suggestions?.length > 0 && <p><strong>Suggested by the model, please check:</strong> {order.suggestions.map((s) => `${s.qty} x ${s.item}`).join("; ")}</p>}
      <table>
        <thead><tr><th>As written</th><th>Part</th><th>Qty</th><th></th></tr></thead>
        <tbody>
          {lines.map((l, i) => (
            <tr key={i}>
              <td>{l.raw}</td>
              <td><select aria-label={`Part ${i + 1}`} value={l.part} onChange={(e) => edit(i, "part", e.target.value)}>
                <option value="">Choose a part</option>{parts.map((p) => <option key={p}>{p}</option>)}</select></td>
              <td><input aria-label={`Quantity ${i + 1}`} type="number" min="1" value={l.qty} style={{ width: 80 }} onChange={(e) => edit(i, "qty", Number(e.target.value))} /></td>
              <td><button onClick={() => setLines(lines.filter((_, j) => j !== i))}>Remove</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <button onClick={() => setLines([...lines, { n: null, raw: "added by you", part: "", qty: 1 }])}>Add line</button>{" "}
      <button onClick={() => send("approve", { customer, po, lines: lines.map((l) => ({ n: l.n, part: l.part, qty: l.qty })) })}>Approve and send to ERP</button>{" "}
      <button onClick={() => send("reject")}>Reject</button>
    </section>
  );
}
