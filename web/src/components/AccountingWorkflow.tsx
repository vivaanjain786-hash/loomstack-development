"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function AccountingWorkflow() {
  const [journals, setJournals] = useState<Row[]>([]);
  const [accounts, setAccounts] = useState<Row[]>([]);
  const [trialBalance, setTrialBalance] = useState<Row | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function refresh() {
    const [journalRows, accountRows, balance] = await Promise.all([
      apiFetch<Row[]>("accounting/journals"),
      apiFetch<Row[]>("accounting/accounts"),
      apiFetch<Row>("accounting/trial-balance"),
    ]);
    setJournals(journalRows);
    setAccounts(accountRows);
    setTrialBalance(balance);
  }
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
  async function createAccount(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      const body = {
        account_code: String(form.get("account_code")),
        account_name: String(form.get("account_name")),
        account_type: String(form.get("account_type")),
        balance_nature: String(form.get("balance_nature")),
      };
      await apiFetch("accounting/accounts", { method: "POST", body: JSON.stringify(body) });
      setMessage("Chart-of-accounts entry recorded.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not create account"); }
    finally { setBusy(false); }
  }
  async function reverseJournal(journalId: string) {
    const reason = window.prompt("Reason for reversal");
    if (!reason?.trim()) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`accounting/journals/${journalId}/reverse`, {
        method: "POST",
        body: JSON.stringify({ reason: reason.trim() }),
      });
      setMessage("Journal reversed successfully.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not reverse journal"); }
    finally { setBusy(false); }
  }
  return <div className="workflow-grid">
    <section className="panel"><h2>Chart of accounts</h2>
      <form className="create-form" action={(form) => createAccount(form)}>
        <label>Account code<input name="account_code" required /></label>
        <label>Account name<input name="account_name" required /></label>
        <label>Account type<select name="account_type">
          <option value="ASSET">Asset</option><option value="LIABILITY">Liability</option>
          <option value="EQUITY">Equity</option><option value="INCOME">Income</option>
          <option value="EXPENSE">Expense</option>
        </select></label>
        <label>Balance nature<select name="balance_nature">
          <option value="DEBIT">Debit</option><option value="CREDIT">Credit</option>
        </select></label>
        <button className="button" disabled={busy}>Add account</button>
      </form>
      <ul>{accounts.map((account) => <li key={String(account.account_id)}>
        <b>{String(account.account_code)}</b> · {String(account.account_name)} · {String(account.account_type)}
      </li>)}</ul>
    </section>
    <section className="panel"><h2>Trial balance</h2>
      {trialBalance ? <>
        <p>Dr {String(trialBalance.debit_total)} / Cr {String(trialBalance.credit_total)} ·
          {trialBalance.balanced ? " Balanced" : " Out of balance"}</p>
        <ul>{((trialBalance.accounts as Row[]) || []).map((account) =>
          <li key={String(account.account_code)}>
            {String(account.account_code)} · Dr {String(account.debit)} / Cr {String(account.credit)}
          </li>)}</ul>
      </> : <p>Loading trial balance…</p>}
    </section>
    <section className="panel"><h2>Approve company account mapping</h2><p>Mappings are entered by the company accounting role. No ledger account names or inventory valuation rules are assumed.</p>
      <form className="create-form" action={(form) => savePolicy(form)}>
        <label>Event type<select name="event_type"><option value="SALES_INVOICE">Sales invoice</option><option value="CUSTOMER_PAYMENT">Customer payment</option></select></label>
        {["receivables", "revenue", "cgst_payable", "sgst_payable", "igst_payable", "rounding_gain", "bank", "unapplied_receipts"].map((role) => <label key={role}>{role.replaceAll("_", " ")}<input name={role} /></label>)}
        <button className="button" disabled={busy}>Save confirmed mapping</button>
      </form>
      <button className="button secondary" disabled={busy} onClick={postPending}>Post eligible pending journals</button>
    </section>
    <section className="panel"><h2>Journal status</h2><ul>{journals.map((row) => <li key={String(row.journal_id)}>
      <b>{String(row.source_type)}</b> · {String(row.status)} · Dr {String(row.debit_total)} / Cr {String(row.credit_total)}
      {row.status === "POSTED" && <button className="button secondary" disabled={busy}
        onClick={() => reverseJournal(String(row.journal_id))}>Reverse</button>}
      <ul>{((row.lines as Row[]) || []).map((line) => <li key={String(line.line_no)}>{String(line.account_code)} · Dr {String(line.debit)} / Cr {String(line.credit)}</li>)}</ul>
    </li>)}</ul></section>
    {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
  </div>;
}
