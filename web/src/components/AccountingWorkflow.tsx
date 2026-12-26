"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function AccountingWorkflow() {
  const [journals, setJournals] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function refresh() { setJournals(await apiFetch<Row[]>("accounting/journals")); }
  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, []);
  async function savePolicy(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    const eventType = String(form.get("event_type"));
    const roles = eventType === "SALES_INVOICE"
      ? ["receivables", "revenue", "cgst_payable", "sgst_payable", "igst_payable", "rounding_gain"]
      : ["bank", "receivables", "unapplied_receipts"];
    const account_mapping = Object.fromEntries(roles.map((role) => [role, String(form.get(role))]));
    try {
      await apiFetch(`accounting/policies/${eventType}`, { method: "POST", body: JSON.stringify({ account_mapping }) });
      setMessage(`${eventType} account mapping recorded for this company.`);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not save mapping"); }
    finally { setBusy(false); }
  }
  async function postPending() {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<{ updated: Row[] }>("accounting/post-pending", { method: "POST", body: "{}" });
      setMessage(`${result.updated.length} pending journal(s) checked.`); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not post pending journals"); }
    finally { setBusy(false); }
  }
  return <div className="workflow-grid">
    <section className="panel"><h2>Approve company account mapping</h2><p>Mappings are entered by the company accounting role. No ledger account names or inventory valuation rules are assumed.</p>
      <form className="create-form" action={(form) => savePolicy(form)}>
        <label>Event type<select name="event_type"><option value="SALES_INVOICE">Sales invoice</option><option value="CUSTOMER_PAYMENT">Customer payment</option></select></label>
        {["receivables", "revenue", "cgst_payable", "sgst_payable", "igst_payable", "rounding_gain", "bank", "unapplied_receipts"].map((role) => <label key={role}>{role.replaceAll("_", " ")}<input name={role} /></label>)}
        <button className="button" disabled={busy}>Save confirmed mapping</button>
      </form>
      <button className="button secondary" disabled={busy} onClick={postPending}>Post eligible pending journals</button>
    </section>
    <section className="panel"><h2>Journal status</h2><ul>{journals.map((row) => <li key={String(row.journal_id)}><b>{String(row.source_type)}</b> · {String(row.status)} · Dr {String(row.debit_total)} / Cr {String(row.credit_total)}<ul>{((row.lines as Row[]) || []).map((line) => <li key={String(line.line_no)}>{String(line.account_code)} · Dr {String(line.debit)} / Cr {String(line.credit)}</li>)}</ul></li>)}</ul></section>
    {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
  </div>;
}
