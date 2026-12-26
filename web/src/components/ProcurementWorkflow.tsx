"use client";

import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;
type OrderDetail = { order: Row; lines: Row[] };

export function ProcurementWorkflow() {
  const [mills, setMills] = useState<Row[]>([]);
  const [suppliers, setSuppliers] = useState<Row[]>([]);
  const [designs, setDesigns] = useState<Row[]>([]);
  const [orders, setOrders] = useState<Row[]>([]);
  const [selectedOrder, setSelectedOrder] = useState("");
  const [detail, setDetail] = useState<OrderDetail | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [receiptId, setReceiptId] = useState("");

  useEffect(() => {
    Promise.all([
      apiFetch<Row[]>("mills"),
      apiFetch<Row[]>("suppliers"),
      apiFetch<Row[]>("catalogue/designs"),
      apiFetch<Row[]>("procurement/orders"),
    ]).then(([m, s, d, o]) => {
      setMills(m); setSuppliers(s); setDesigns(d); setOrders(o);
    }).catch((cause: Error) => setError(cause.message));
  }, []);

  useEffect(() => {
    if (!selectedOrder) { setDetail(null); return; }
    apiFetch<OrderDetail>(`procurement/orders/${selectedOrder}`)
      .then(setDetail).catch((cause: Error) => setError(cause.message));
  }, [selectedOrder]);

  const availableDesigns = useMemo(() => designs, [designs]);
  async function createOrder(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    const millId = String(form.get("mill_id"));
    const designId = String(form.get("design_id"));
    const unit = String(form.get("unit_code"));
    const quantity = Number(form.get("quantity"));
    const line: Row = {
      design_id: designId,
      raw_description: String(form.get("raw_description")),
      unit_code: unit,
      rate: Number(form.get("rate")),
    };
    if (unit === "TAKA") line.requested_taka_count = quantity;
    if (unit === "ROLL") line.requested_roll_count = quantity;
    if (unit === "METRE") line.requested_metres = quantity;
    try {
      const created = await apiFetch<Row>("procurement/orders", {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          mill_id: millId,
          supplier_id: String(form.get("supplier_id")),
          po_number: String(form.get("po_number")),
          expected_delivery_date: String(form.get("expected_delivery_date")) || null,
          lines: [line],
        }),
      });
      setMessage(`Purchase order ${String(created.po_number)} saved as ${String(created.status)}.`);
      const refreshed = await apiFetch<Row[]>("procurement/orders");
      setOrders(refreshed);
      if (created.po_id) setSelectedOrder(String(created.po_id));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not create order"); }
    finally { setBusy(false); }
  }

  async function approveOrder() {
    if (!selectedOrder) return;
    setBusy(true); setError("");
    try {
      await apiFetch(`procurement/orders/${selectedOrder}/approve`, { method: "POST", body: "{}" });
      setMessage("Purchase order approved.");
      const refreshed = await apiFetch<Row[]>("procurement/orders"); setOrders(refreshed);
      const updated = await apiFetch<OrderDetail>(`procurement/orders/${selectedOrder}`); setDetail(updated);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Approval failed"); }
    finally { setBusy(false); }
  }

  async function receive(form: FormData) {
    if (!detail) return;
    const line = detail.lines.find((candidate) => String(candidate.po_line_id) === String(form.get("po_line_id")));
    if (!line) return;
    const acceptedTakas = Number(form.get("accepted_taka_count"));
    const acceptedRolls = Number(form.get("accepted_roll_count"));
    const rejectedTakas = Number(form.get("rejected_taka_count"));
    const rejectedRolls = Number(form.get("rejected_roll_count"));
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<Row>("receipts", {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          po_id: selectedOrder,
          notes: String(form.get("notes")),
          lines: [{
            po_line_id: line.po_line_id,
            design_id: line.design_id,
            physical_taka_count: acceptedTakas + rejectedTakas,
            physical_roll_count: acceptedRolls + rejectedRolls,
            accepted_taka_count: acceptedTakas,
            accepted_roll_count: acceptedRolls,
            rejected_taka_count: rejectedTakas,
            rejected_roll_count: rejectedRolls,
            accepted_metres: acceptedTakas * 1.6 + acceptedRolls * 2.5,
            discrepancy_reason: String(form.get("notes")),
          }],
        }),
      });
      setReceiptId(String(result.receipt_id));
      setMessage(`Receipt ${String(result.receipt_id)} is pending independent verification.`);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Receipt failed"); }
    finally { setBusy(false); }
  }

  async function verifyReceipt() {
    setBusy(true); setError("");
    try {
      await apiFetch(`receipts/${receiptId}/verify`, { method: "POST", body: JSON.stringify({ reason: "Human receiving review" }) });
      setMessage(`Receipt ${receiptId} verified; accepted units are now available.`);
      setReceiptId("");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Verification failed"); }
    finally { setBusy(false); }
  }

  return <div className="workflow-grid">
    <section className="panel">
      <h2>Create mill purchase order</h2>
      <form className="create-form" action={(form) => createOrder(form)}>
        <label>Mill<select name="mill_id" required defaultValue=""><option value="">Select mill</option>
          {mills.map((mill) => <option key={String(mill.mill_id)} value={String(mill.mill_id)} disabled={mill.procurement_status === "NO_NEW_PURCHASE"}>{String(mill.mill_name)}{mill.procurement_status === "NO_NEW_PURCHASE" ? " (existing stock only)" : ""}</option>)}
        </select></label>
        <label>Supplier<select name="supplier_id" required defaultValue=""><option value="">Select supplier</option>
          {suppliers.map((supplier) => <option key={String(supplier.supplier_id)} value={String(supplier.supplier_id)}>{String(supplier.supplier_name)}</option>)}
        </select></label>
        <label>PO number<input name="po_number" required /></label>
        <label>Expected delivery<input name="expected_delivery_date" type="date" /></label>
        <label>Fabric design<select name="design_id" required defaultValue=""><option value="">Select canonical design</option>
          {availableDesigns.map((design) => <option key={String(design.design_id)} value={String(design.design_id)}>{String(design.mill_name)} · {String(design.design_number || design.design_name)} · {String(design.quality_name)} · {String(design.grade)}</option>)}
        </select></label>
        <label>Fabric description<input name="raw_description" required /></label>
        <label>Quantity basis<select name="unit_code"><option>TAKA</option><option>ROLL</option><option>METRE</option></select></label>
        <label>Quantity<input name="quantity" type="number" min="0.001" step="0.001" required /></label>
        <label>Rate<input name="rate" type="number" min="0" step="0.0001" defaultValue="0" /></label>
        <button className="button" disabled={busy}>Save purchase order</button>
      </form>
    </section>
    <section className="panel">
      <h2>Approve purchase order</h2>
      <label>Purchase order<select value={selectedOrder} onChange={(event) => setSelectedOrder(event.target.value)}><option value="">Select order</option>
        {orders.map((order) => <option key={String(order.po_id)} value={String(order.po_id)}>{String(order.po_number)} · {String(order.mill_name)} · {String(order.status)}</option>)}
      </select></label>
      {detail && <ul>{detail.lines.map((line) => <li key={String(line.po_line_id)}>{String(line.design_number || line.design_name)} — {String(line.requested_taka_count || 0)} takas, {String(line.requested_roll_count || 0)} rolls, {String(line.requested_metres || 0)} metres</li>)}</ul>}
      <button className="button" disabled={busy || !detail || detail.order.status !== "DRAFT"} onClick={approveOrder}>Approve selected PO</button>
    </section>
    <section className="panel">
      <h2>Record goods receiving</h2>
      <p>Select an approved purchase order above. Goods stay quarantined until a separate human verification.</p>
      {detail && <form className="create-form" action={(form) => receive(form)}>
        <label>PO line<select name="po_line_id">{detail.lines.map((line) => <option key={String(line.po_line_id)} value={String(line.po_line_id)}>{String(line.design_number || line.design_name)} · {String(line.raw_description)}</option>)}</select></label>
        <label>Accepted takas<input name="accepted_taka_count" type="number" min="0" defaultValue="0" /></label>
        <label>Accepted rolls<input name="accepted_roll_count" type="number" min="0" defaultValue="0" /></label>
        <label>Rejected/damaged takas<input name="rejected_taka_count" type="number" min="0" defaultValue="0" /></label>
        <label>Rejected/damaged rolls<input name="rejected_roll_count" type="number" min="0" defaultValue="0" /></label>
        <label>Challan / discrepancy notes<input name="notes" /></label>
        <button className="button" disabled={busy || detail.order.status !== "APPROVED"}>Record receipt for review</button>
      </form>}
      {receiptId && <button className="button secondary" disabled={busy} onClick={verifyReceipt}>Verify receipt and post accepted stock</button>}
    </section>
    {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
  </div>;
}
