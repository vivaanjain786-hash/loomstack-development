"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;
type Detail = { order: Row; lines: Row[] };

export function DispatchWorkflow() {
  const [orders, setOrders] = useState<Row[]>([]);
  const [invoices, setInvoices] = useState<Row[]>([]);
  const [transporters, setTransporters] = useState<Row[]>([]);
  const [dispatches, setDispatches] = useState<Row[]>([]);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [orderId, setOrderId] = useState("");
  const [invoiceId, setInvoiceId] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    const [o, i, t, d] = await Promise.all([apiFetch<Row[]>("sales/orders"), apiFetch<Row[]>("sales/invoices"), apiFetch<Row[]>("transporters"), apiFetch<Row[]>("dispatches")]);
    setOrders(o); setInvoices(i); setTransporters(t); setDispatches(d);
  }
  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, []);
  useEffect(() => {
    if (!orderId) { setDetail(null); return; }
    apiFetch<Detail>(`sales/orders/${orderId}`).then(setDetail).catch((cause: Error) => setError(cause.message));
  }, [orderId]);

  async function create(form: FormData) {
    if (!detail || !invoiceId) return;
    setBusy(true); setError(""); setMessage("");
    const lines = detail.lines.flatMap((line) => {
      const id = String(line.order_line_id);
      const takas = Number(form.get(`taka_${id}`) || 0);
      const rolls = Number(form.get(`roll_${id}`) || 0);
      const metres = Number(form.get(`metres_${id}`) || 0);
      return takas || rolls || metres ? [{ order_line_id: id, dispatched_taka_count: takas,
        dispatched_roll_count: rolls, dispatched_metres: metres }] : [];
    });
    if (!lines.length) { setError("Enter a positive quantity on at least one line."); setBusy(false); return; }
    try {
      const result = await apiFetch<Row>("dispatches", { method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({
          sales_order_id: orderId, invoice_id: invoiceId,
          transporter_id: String(form.get("transporter_id")) || null,
          destination: { address: String(form.get("destination")) }, lines,
        }) });
      setMessage(`Partial dispatch ${String(result.dispatch_id)} saved as a draft.`); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not create dispatch"); }
    finally { setBusy(false); }
  }

  async function finalize(dispatchId: string) {
    setBusy(true); setError("");
    try {
      const result = await apiFetch<Row>(`dispatches/${dispatchId}/finalize`, {
        method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }, body: "{}",
      });
      setMessage(`Dispatch finalised with challan ${String(result.challan_number)}.`); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not finalise dispatch"); }
    finally { setBusy(false); }
  }

  async function tracking(dispatchId: string, form: FormData) {
    setBusy(true); setError("");
    try {
      await apiFetch(`dispatches/${dispatchId}/tracking`, { method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({
          transporter_id: String(form.get("transporter_id")), lr_number: String(form.get("lr_number")),
          lr_date: String(form.get("lr_date")) || null,
        }) });
      setMessage("Transport LR recorded; dispatch marked in transit."); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not record LR"); }
    finally { setBusy(false); }
  }

  async function uploadAndAttach(dispatchId: string, file: File, kind: string) {
    const key = crypto.randomUUID();
    const checksum = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", await file.arrayBuffer())))
      .map((value) => value.toString(16).padStart(2, "0")).join("");
    const grant = await apiFetch<Row>("documents/upload-url", { method: "POST",
      headers: { "Idempotency-Key": key }, body: JSON.stringify({ mime_type: file.type,
        checksum_sha256: checksum, byte_size: file.size, original_filename: file.name }) });
    const upload = await fetch(String(grant.upload_url), { method: "PUT", headers: grant.headers as HeadersInit, body: file });
    if (!upload.ok) throw new Error(`Document upload failed (${upload.status})`);
    const saved = await apiFetch<Row>("documents/confirm-upload", { method: "POST",
      headers: { "Idempotency-Key": key }, body: JSON.stringify({ storage_key: grant.storage_key,
        checksum_sha256: checksum, mime_type: file.type, original_filename: file.name, byte_size: file.size }) });
    await apiFetch(`dispatches/${dispatchId}/documents`, { method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({
        document_id: saved.document_id, document_kind: kind,
      }) });
    return String(saved.document_id);
  }

  async function deliver(dispatchId: string, file: File) {
    setBusy(true); setError("");
    try {
      const proofId = await uploadAndAttach(dispatchId, file, "PROOF_OF_DELIVERY");
      await apiFetch(`dispatches/${dispatchId}/delivery-status`, { method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({
          status: "DELIVERED", proof_document_id: proofId,
        }) });
      setMessage("Delivery acknowledged and proof stored in company cloud storage."); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not record delivery proof"); }
    finally { setBusy(false); }
  }

  const orderInvoices = invoices.filter((row) => String(row.sales_order_id) === orderId && row.status === "ISSUED");
  return <div className="workflow-grid">
    <section className="panel"><h2>Create partial dispatch</h2>
      <label>Approved order<select value={orderId} onChange={(event) => { setOrderId(event.target.value); setInvoiceId(""); }}><option value="">Select order</option>{orders.filter((row) => row.status === "APPROVED").map((row) => <option key={String(row.sales_order_id)} value={String(row.sales_order_id)}>{String(row.sales_order_id)} · {String(row.customer_account_id)}</option>)}</select></label>
      <label>Invoice<select value={invoiceId} onChange={(event) => setInvoiceId(event.target.value)}><option value="">Select issued invoice</option>{orderInvoices.map((row) => <option key={String(row.invoice_id)} value={String(row.invoice_id)}>{String(row.invoice_number)}</option>)}</select></label>
      {detail && <form className="create-form" action={(form) => create(form)}>
        {detail.lines.map((line) => { const id = String(line.order_line_id); return <fieldset key={id}><legend>{String(line.design_number || line.design_name || line.design_id)}</legend>
          <label>Dispatch takas (ordered {String(line.ordered_taka_count || 0)})<input name={`taka_${id}`} type="number" min="0" max={Number(line.ordered_taka_count || 0)} defaultValue="0" /></label>
          <label>Dispatch rolls (ordered {String(line.ordered_roll_count || 0)})<input name={`roll_${id}`} type="number" min="0" max={Number(line.ordered_roll_count || 0)} defaultValue="0" /></label>
          {Number(line.ordered_taka_count || 0) === 0 && Number(line.ordered_roll_count || 0) === 0 && <label>Dispatch metres<input name={`metres_${id}`} type="number" min="0.01" step="0.01" /></label>}
        </fieldset>; })}
        <label>Transporter<select name="transporter_id" defaultValue=""><option value="">Choose transporter</option>{transporters.map((row) => <option key={String(row.transporter_id)} value={String(row.transporter_id)}>{String(row.name)}</option>)}</select></label>
        <label>Destination<input name="destination" /></label><button className="button" disabled={busy || !invoiceId}>Save dispatch draft</button>
      </form>}
    </section>
    <section className="panel"><h2>Dispatch status and delivery</h2><ul>{dispatches.map((row) => { const id = String(row.dispatch_id); return <li key={id}><b>{id}</b> · {String(row.status)} · {String(row.delivery_status)} · {String(row.challan_number || "No challan")}
      {row.status === "DRAFT" && <button className="button secondary" disabled={busy} onClick={() => finalize(id)}>Finalise and post stock out</button>}
      {row.status === "FINAL" && <form className="create-form" action={(form) => tracking(id, form)}><label>Transporter<select name="transporter_id" required defaultValue=""><option value="">Choose transporter</option>{transporters.map((item) => <option key={String(item.transporter_id)} value={String(item.transporter_id)}>{String(item.name)}</option>)}</select></label><label>LR number<input name="lr_number" required /></label><label>LR date<input name="lr_date" type="date" /></label><button className="button secondary" disabled={busy}>Save transport details</button><label>Delivery proof file<input type="file" accept="application/pdf,image/jpeg,image/png,image/webp" onChange={(event) => { const file = event.target.files?.[0]; if (file) void deliver(id, file); }} /></label></form>}
    </li>; })}</ul></section>
    {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
  </div>;
}
