"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function SalesWorkflow() {
  const [customers, setCustomers] = useState<Row[]>([]);
  const [designs, setDesigns] = useState<Row[]>([]);
  const [enquiries, setEnquiries] = useState<Row[]>([]);
  const [orders, setOrders] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    const [customerRows, designRows, enquiryRows, orderRows] = await Promise.all([
      apiFetch<Row[]>("customers"), apiFetch<Row[]>("catalogue/designs"),
      apiFetch<Row[]>("internal/sales/enquiries"), apiFetch<Row[]>("sales/orders"),
    ]);
    setCustomers(customerRows); setDesigns(designRows);
    setEnquiries(enquiryRows); setOrders(orderRows);
  }

  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, []);

  async function createEnquiry(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<Row>("internal/sales/enquiries", {
        method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ customer_account_id: String(form.get("customer_account_id")),
          design_id: String(form.get("design_id")), quantity: Number(form.get("quantity")),
          unit: String(form.get("unit")), note: String(form.get("note")) }),
      });
      setMessage(`Enquiry ${String(result.enquiry_id)} saved.`); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not save enquiry"); }
    finally { setBusy(false); }
  }

  async function createOrder(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    const enquiryId = String(form.get("enquiry_id") || "");
    const enquiry = enquiries.find((row) => String(row.enquiry_id) === enquiryId);
    const source = enquiry?.source_reference as Row | undefined;
    const unit = String(source?.unit || form.get("unit"));
    const quantity = Number(source?.quantity || form.get("quantity"));
    const line: Row = { design_id: String(source?.design_id || form.get("design_id")), shade_id: null,
      rate: Number(form.get("rate")), rate_unit: "PER_METRE" };
    if (unit === "TAKA") line.ordered_taka_count = quantity;
    else if (unit === "ROLL") line.ordered_roll_count = quantity;
    else line.ordered_metres = quantity;
    try {
      const result = await apiFetch<Row>("sales/orders", {
        method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ ...(enquiry ? { enquiry_id: enquiryId } :
          { customer_account_id: String(form.get("customer_account_id")) }), lines: [line] }),
      });
      setMessage(`Draft order ${String(result.sales_order_id)} created.`); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not create order"); }
    finally { setBusy(false); }
  }

  async function approve(orderId: string) {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<Row>(`sales/orders/${orderId}/approve`, {
        method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }, body: "{}",
      });
      setMessage(`Order ${orderId} ${String(result.status).toLowerCase()}; ${String(result.backordered_takas ?? 0)} takas and ${String(result.backordered_rolls ?? 0)} rolls backordered.`);
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Approval failed"); }
    finally { setBusy(false); }
  }

  return <div className="workflow-grid">
    <section className="panel"><h2>Customer enquiry</h2>
      <form className="create-form" action={(form) => createEnquiry(form)}>
        <label>Customer<select name="customer_account_id" required defaultValue=""><option value="">Select customer</option>{customers.map((row) => <option key={String(row.customer_account_id)} value={String(row.customer_account_id)}>{String(row.display_name)}</option>)}</select></label>
        <label>Fabric<select name="design_id" required defaultValue=""><option value="">Select fabric</option>{designs.map((row) => <option key={String(row.design_id)} value={String(row.design_id)}>{String(row.design_number || row.design_name)} · {String(row.quality_name || "")}</option>)}</select></label>
        <label>Quantity basis<select name="unit"><option>METRE</option><option>TAKA</option><option>ROLL</option></select></label>
        <label>Quantity<input name="quantity" type="number" min="0.01" step="0.01" required /></label>
        <label>Notes<input name="note" /></label><button className="button" disabled={busy}>Save enquiry</button>
      </form>
      <h3>Open and recent enquiries</h3><ul>{enquiries.map((row) => <li key={String(row.enquiry_id)}>{String(row.customer_name)} · {String(row.status)} · {JSON.stringify(row.source_reference)}</li>)}</ul>
    </section>
    <section className="panel"><h2>Create sales order</h2>
      <form className="create-form" action={(form) => createOrder(form)}>
        <label>Convert enquiry<select name="enquiry_id" defaultValue=""><option value="">Create standalone order</option>{enquiries.filter((row) => row.status === "OPEN").map((row) => <option key={String(row.enquiry_id)} value={String(row.enquiry_id)}>{String(row.customer_name)} · {String(row.enquiry_id)}</option>)}</select></label>
        <label>Customer<select name="customer_account_id" defaultValue=""><option value="">Select customer (standalone)</option>{customers.map((row) => <option key={String(row.customer_account_id)} value={String(row.customer_account_id)}>{String(row.display_name)}</option>)}</select></label>
        <label>Fabric<select name="design_id" defaultValue=""><option value="">Select fabric (standalone)</option>{designs.map((row) => <option key={String(row.design_id)} value={String(row.design_id)}>{String(row.design_number || row.design_name)}</option>)}</select></label>
        <label>Quantity basis<select name="unit"><option>METRE</option><option>TAKA</option><option>ROLL</option></select></label>
        <label>Quantity<input name="quantity" type="number" min="0.01" step="0.01" /></label>
        <label>Rate per metre<input name="rate" type="number" min="0" step="0.01" defaultValue="0" /></label>
        <button className="button" disabled={busy}>Save draft order</button>
      </form>
      <h3>Orders and reservations</h3><ul>{orders.map((row) => <li key={String(row.sales_order_id)}>{String(row.customer_account_id)} · {String(row.status)} · <code>{String(row.sales_order_id)}</code>{row.status === "DRAFT" && <button className="button secondary" disabled={busy} onClick={() => approve(String(row.sales_order_id))}>Approve and reserve</button>}</li>)}</ul>
    </section>
    {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
  </div>;
}
