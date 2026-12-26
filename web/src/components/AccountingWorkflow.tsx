"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function AccountingWorkflow() {
  const [journals, setJournals] = useState<Row[]>([]);
  const [accounts, setAccounts] = useState<Row[]>([]);
  const [trialBalance, setTrialBalance] = useState<Row | null>(null);
  const [profitAndLoss, setProfitAndLoss] = useState<Row | null>(null);
  const [balanceSheet, setBalanceSheet] = useState<Row | null>(null);
  const [cashFlow, setCashFlow] = useState<Row | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function refresh() {
    const [journalRows, accountRows, balance] = await Promise.all([
      apiFetch<Row[]>("accounting/journals"),
      apiFetch<Row[]>("accounting/accounts"),
      apiFetch<Row>("accounting/trial-balance"),
    ]);
    const [pAndL, sheet, cash] = await Promise.all([
      apiFetch<Row>("accounting/profit-and-loss"),
      apiFetch<Row>("accounting/balance-sheet"),
      apiFetch<Row>("accounting/cash-flow"),
    ]);
    setJournals(journalRows);
    setAccounts(accountRows);
    setTrialBalance(balance);
    setProfitAndLoss(pAndL);
    setBalanceSheet(sheet);
    setCashFlow(cash);
  }
  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, []);
  async function savePolicy(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    const eventType = String(form.get("event_type"));
    const roles = eventType === "SALES_INVOICE"
      ? ["receivables", "revenue", "cgst_payable", "sgst_payable", "igst_payable", "rounding_gain"]
      : eventType === "CUSTOMER_PAYMENT"
        ? ["bank", "receivables", "unapplied_receipts"]
        : ["revenue", "receivables"];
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
  async function postManualJournal(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      const lines = JSON.parse(String(form.get("lines")));
      await apiFetch("accounting/journals/manual", {
        method: "POST",
        body: JSON.stringify({
          description: String(form.get("description")),
          idempotency_key: String(form.get("idempotency_key")),
          lines,
        }),
      });
      setMessage("Manual journal posted.");
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not post manual journal");
    } finally { setBusy(false); }
  }
  async function closePeriod(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      const financialYear = String(form.get("financial_year"));
      await apiFetch(`accounting/periods/${encodeURIComponent(financialYear)}/close`, {
        method: "POST",
        body: "{}",
      });
      setMessage(`${financialYear} accounting period closed.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not close accounting period");
    } finally { setBusy(false); }
  }
  async function openPeriod(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch("accounting/periods", {
        method: "POST",
        body: JSON.stringify({
          financial_year: String(form.get("financial_year")),
          period_start: String(form.get("period_start")),
          period_end: String(form.get("period_end")),
        }),
      });
      setMessage("Accounting period opened.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not open accounting period");
    } finally { setBusy(false); }
  }
  async function downloadExport() {
    setBusy(true); setError(""); setMessage("");
    try {
      const response = await fetch("/api/loomstack/accounting/export");
      if (!response.ok) throw new Error(`Export failed (${response.status})`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "loomstack-accounting.csv";
      link.click();
      URL.revokeObjectURL(url);
      setMessage("Accounting CSV export downloaded.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not export accounting data");
    } finally { setBusy(false); }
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
    <section className="panel"><h2>Profit and loss</h2>
      {profitAndLoss ? <>
        <p>Income {String(profitAndLoss.income_total)} · Expenses {String(profitAndLoss.expense_total)}</p>
        <p><b>Net profit {String(profitAndLoss.net_profit)}</b></p>
      </> : <p>Loading profit and loss…</p>}
    </section>
    <section className="panel"><h2>Balance sheet</h2>
      {balanceSheet ? <>
        <p>Assets {String(balanceSheet.asset_total)} · Liabilities {String(balanceSheet.liability_total)} · Equity {String(balanceSheet.equity_total)}</p>
        <p>{balanceSheet.balanced ? "Balanced" : "Out of balance"}</p>
      </> : <p>Loading balance sheet…</p>}
    </section>
    <section className="panel"><h2>Cash flow</h2>
      {cashFlow ? <>
        <p>Inflows {String(cashFlow.inflows)} · Outflows {String(cashFlow.outflows)} · Net {String(cashFlow.net)}</p>
      </> : <p>Loading cash flow…</p>}
      <button className="button secondary" disabled={busy} onClick={downloadExport}>Export accounting CSV</button>
    </section>
    <section className="panel"><h2>Manual journal</h2>
      <form className="create-form" action={(form) => postManualJournal(form)}>
        <label>Description<input name="description" required /></label>
        <label>Idempotency key<input name="idempotency_key" required /></label>
        <label>Balanced lines JSON<textarea name="lines" required defaultValue={'[{"account_code":"CASH","debit":100,"credit":0},{"account_code":"REVENUE","debit":0,"credit":100}]'} /></label>
        <button className="button" disabled={busy}>Post manual journal</button>
      </form>
    </section>
    <section className="panel"><h2>Financial-year period</h2>
      <form className="create-form" action={(form) => openPeriod(form)}>
        <label>Financial year<input name="financial_year" placeholder="2026-27" required /></label>
        <label>Period start<input name="period_start" type="date" required /></label>
        <label>Period end<input name="period_end" type="date" required /></label>
        <button className="button" disabled={busy}>Open period</button>
      </form>
      <form className="create-form" action={(form) => closePeriod(form)}>
        <label>Close financial year<input name="financial_year" placeholder="2026-27" required /></label>
        <button className="button secondary" disabled={busy}>Close period</button>
      </form>
    </section>
    <section className="panel"><h2>Approve company account mapping</h2><p>Mappings are entered by the company accounting role. No ledger account names or inventory valuation rules are assumed.</p>
      <form className="create-form" action={(form) => savePolicy(form)}>
        <label>Event type<select name="event_type">
          <option value="SALES_INVOICE">Sales invoice</option>
          <option value="CUSTOMER_PAYMENT">Customer payment</option>
          <option value="CREDIT_NOTE">Credit note</option>
          <option value="DEBIT_NOTE">Debit note</option>
        </select></label>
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
