"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function BillingWorkflow() {
  const [orders, setOrders] = useState<Row[]>([]);
  const [invoices, setInvoices] = useState<Row[]>([]);
  const [customers, setCustomers] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function refresh() {
    const [o, i, c] = await Promise.all([apiFetch<Row[]>("sales/orders"), apiFetch<Row[]>("sales/invoices"), apiFetch<Row[]>("customers")]);
    setOrders(o); setInvoices(i); setCustomers(c);
  }
  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, []);

  async function issue(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<Row>("sales/invoices", {
        method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ sales_order_id: String(form.get("sales_order_id")),
          issue_date: String(form.get("issue_date")), gst_rate_percent: Number(form.get("gst_rate_percent")),
          tax_policy_confirmed: form.get("tax_policy_confirmed") === "on", hsn: String(form.get("hsn")),
          seller_state_code: String(form.get("seller_state_code")),
          place_of_supply_state_code: String(form.get("place_of_supply_state_code")) }),
      });
      setMessage(`Invoice ${String(result.invoice_number)} issued for ₹${String(result.grand_total)}.`); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not issue invoice"); }
    finally { setBusy(false); }
  }

  async function pay(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<Row>("payments", {
        method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ customer_account_id: String(form.get("customer_account_id")),
          amount: Number(form.get("amount")), payment_mode: String(form.get("payment_mode")),
          reference: String(form.get("reference")), allocations: [{ invoice_id: String(form.get("invoice_id")), amount: Number(form.get("allocation")) }] }),
      });
      setMessage(`Payment ${String(result.payment_receipt_id)} recorded; ₹${String(result.allocated)} allocated.`); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not record payment"); }
    finally { setBusy(false); }
  }

  return <div className="workflow-grid">
    <section className="panel"><h2>Issue invoice</h2><p>Tax and HSN policy must be supplied and confirmed by billing staff. Rates are not assumed by the application.</p>
      <form className="create-form" action={(form) => issue(form)}>
        <label>Approved order<select name="sales_order_id" required defaultValue=""><option value="">Select order</option>{orders.filter((row) => row.status === "APPROVED").map((row) => <option key={String(row.sales_order_id)} value={String(row.sales_order_id)}>{String(row.sales_order_id)} · {String(row.customer_account_id)}</option>)}</select></label>
        <label>Issue date<input name="issue_date" type="date" defaultValue={new Date().toISOString().slice(0, 10)} required /></label>
        <label>Verified GST rate (%)<input name="gst_rate_percent" type="number" min="0" step="0.01" required /></label>
        <label>Verified HSN<input name="hsn" required /></label>
        <label>Seller state code<input name="seller_state_code" inputMode="numeric" required /></label>
        <label>Place of supply state code<input name="place_of_supply_state_code" inputMode="numeric" required /></label>
        <label><input name="tax_policy_confirmed" type="checkbox" required /> Tax policy and HSN reviewed</label>
        <button className="button" disabled={busy}>Issue invoice</button>
      </form>
    </section>
    <section className="panel"><h2>Allocate customer payment</h2>
      <form className="create-form" action={(form) => pay(form)}>
        <label>Customer<select name="customer_account_id" required defaultValue=""><option value="">Select customer</option>{customers.map((row) => <option key={String(row.customer_account_id)} value={String(row.customer_account_id)}>{String(row.display_name)}</option>)}</select></label>
        <label>Invoice<select name="invoice_id" required defaultValue=""><option value="">Select invoice</option>{invoices.map((row) => <option key={String(row.invoice_id)} value={String(row.invoice_id)}>{String(row.invoice_number)} · ₹{String(row.grand_total)}</option>)}</select></label>
        <label>Receipt amount<input name="amount" type="number" min="0.01" step="0.01" required /></label>
        <label>Allocate to selected invoice<input name="allocation" type="number" min="0.01" step="0.01" required /></label>
        <label>Payment method<select name="payment_mode"><option>BANK</option><option>UPI</option><option>CASH</option><option>CHEQUE</option></select></label>
        <label>Reference<input name="reference" /></label><button className="button" disabled={busy}>Record payment</button>
      </form>
    </section>
    <section className="panel"><h2>Invoices</h2><ul>{invoices.map((row) => <li key={String(row.invoice_id)}>{String(row.invoice_number)} · ₹{String(row.grand_total)} · due {String(row.due_date || "30 day terms")} <a href={`/api/loomstack/sales/invoices/${String(row.invoice_id)}/pdf`} target="_blank" rel="noreferrer">PDF</a></li>)}</ul></section>
    {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
  </div>;
}
