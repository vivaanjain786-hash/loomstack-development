"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

type CapabilitiesResponse = {
  user_id: string;
  company_id: string;
  tenant_id: string | null;
  capabilities: string[];
};

type GstBucket = { CGST: string; SGST: string; IGST: string; total: string };
type GstSummary = {
  configured: boolean;
  output_gst: GstBucket;
  note_adjustments: GstBucket;
  input_gst_eligible_itc: GstBucket;
  input_gst_ineligible_itc: string;
  input_gst_pending_review: string;
  net_gst_payable: string;
  source_of_truth: string;
};

type AgeingReport = {
  as_of: string;
  total_outstanding: string;
  buckets: Record<string, string>;
  items: Row[];
};

type TabId =
  | "overview"
  | "accounts"
  | "journals"
  | "pending"
  | "balances"
  | "gst"
  | "statements"
  | "ledger"
  | "periods";

const TABS: { id: TabId; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "accounts", label: "Chart of Accounts" },
  { id: "journals", label: "Journals" },
  { id: "pending", label: "Pending Queue" },
  { id: "balances", label: "Receivables & Payables" },
  { id: "gst", label: "GST & ITC" },
  { id: "statements", label: "Statements" },
  { id: "ledger", label: "General Ledger" },
  { id: "periods", label: "Periods" },
];

const SOURCE_ROLE_OPTIONS: Record<string, string[]> = {
  SALES_INVOICE: [
    "receivables",
    "revenue",
    "cgst_payable",
    "sgst_payable",
    "igst_payable",
    "rounding_gain",
    "rounding_loss",
  ],
  SUPPLIER_INVOICE: [
    "payables",
    "purchase",
    "cgst_input_itc",
    "sgst_input_itc",
    "igst_input_itc",
    "ineligible_itc",
    "pending_itc_review",
    "rounding_gain",
    "rounding_loss",
  ],
  PAYMENT_RECEIPT: ["bank", "receivables", "unapplied_receipts"],
  CREDIT_DEBIT_NOTE: [
    "receivables",
    "credit_note_adjustment",
    "debit_note_adjustment",
    "cgst_payable",
    "sgst_payable",
    "igst_payable",
    "rounding_gain",
    "rounding_loss",
  ],
};

function fmt(val: unknown): string {
  if (val === null || val === undefined || val === "") return "—";
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  return num.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function qs(params: Record<string, string>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v.trim()) sp.set(k, v.trim());
  });
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export function AccountingWorkflow() {
  const [tab, setTab] = useState<TabId>("overview");
  const [capInfo, setCapInfo] = useState<CapabilitiesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  // Filters
  const [financialYears, setFinancialYears] = useState<Row[]>([]);
  const [selectedYearId, setSelectedYearId] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [asOfDate, setAsOfDate] = useState("");
  const [ledgerAccountCode, setLedgerAccountCode] = useState("");
  const [journalStatusFilter, setJournalStatusFilter] = useState("");
  const [sourceTypeFilter, setSourceTypeFilter] = useState("");

  // Canonical data
  const [groups, setGroups] = useState<Row[]>([]);
  const [accounts, setAccounts] = useState<Row[]>([]);
  const [periods, setPeriods] = useState<Row[]>([]);
  const [mappings, setMappings] = useState<Row[]>([]);
  const [journals, setJournals] = useState<Row[]>([]);
  const [selectedJournal, setSelectedJournal] = useState<Row | null>(null);
  const [sources, setSources] = useState<Row[]>([]);
  const [trialBalance, setTrialBalance] = useState<Row | null>(null);
  const [profitAndLoss, setProfitAndLoss] = useState<Row | null>(null);
  const [balanceSheet, setBalanceSheet] = useState<Row | null>(null);
  const [cashFlow, setCashFlow] = useState<Row | null>(null);
  const [gstSummary, setGstSummary] = useState<GstSummary | null>(null);
  const [arAgeing, setArAgeing] = useState<AgeingReport | null>(null);
  const [apAgeing, setApAgeing] = useState<AgeingReport | null>(null);
  const [customerBalances, setCustomerBalances] = useState<Row[]>([]);
  const [generalLedger, setGeneralLedger] = useState<Row[]>([]);
  const [mappingSourceType, setMappingSourceType] = useState("SALES_INVOICE");

  const caps = useMemo(() => new Set(capInfo?.capabilities ?? []), [capInfo]);
  const can = useCallback((cap: string) => caps.has(cap), [caps]);

  const dateQuery = useMemo(
    () => qs({ from_date: fromDate, to_date: toDate }),
    [fromDate, toDate],
  );
  const asOfQuery = useMemo(() => qs({ as_of: asOfDate }), [asOfDate]);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const capRes = await apiFetch<CapabilitiesResponse>("accounting/v2/capabilities");
      setCapInfo(capRes);
      if (!capRes.capabilities.includes("READ")) {
        setLoading(false);
        setError("You do not have accounting READ capability for this company.");
        return;
      }

      const [
        groupRows,
        accountRows,
        fyRows,
        periodRows,
        mappingRows,
        journalRows,
        sourceRows,
        tb,
        pl,
        bs,
        cf,
        gst,
        ar,
        ap,
        custBal,
        gl,
      ] = await Promise.all([
        apiFetch<Row[]>("accounting/v2/account-groups"),
        apiFetch<Row[]>("accounting/v2/accounts"),
        apiFetch<Row[]>("accounting/v2/financial-years"),
        apiFetch<Row[]>("accounting/v2/periods"),
        apiFetch<Row[]>("accounting/v2/mappings"),
        apiFetch<Row[]>(
          `accounting/v2/journals${qs({ from_date: fromDate, to_date: toDate, status: journalStatusFilter })}`,
        ),
        apiFetch<Row[]>(
          `accounting/v2/sources${qs({ status: "pending", source_type: sourceTypeFilter })}`,
        ),
        apiFetch<Row>(`accounting/v2/trial-balance${dateQuery}`),
        apiFetch<Row>(`accounting/v2/profit-and-loss${dateQuery}`),
        apiFetch<Row>(`accounting/v2/balance-sheet${asOfQuery}`),
        apiFetch<Row>(`accounting/v2/cash-flow${dateQuery}`),
        apiFetch<GstSummary>(`accounting/v2/gst-summary${dateQuery}`),
        apiFetch<AgeingReport>(`accounting/v2/ageing/receivables${asOfQuery}`),
        apiFetch<AgeingReport>(`accounting/v2/ageing/payables${asOfQuery}`),
        apiFetch<Row[]>("accounting/v2/customer-balances"),
        apiFetch<Row[]>(
          `accounting/v2/general-ledger${qs({ from_date: fromDate, to_date: toDate, account_code: ledgerAccountCode })}`,
        ),
      ]);

      setGroups(groupRows);
      setAccounts(accountRows);
      setFinancialYears(fyRows);
      setPeriods(periodRows);
      setMappings(mappingRows);
      setJournals(journalRows);
      setSources(sourceRows);
      setTrialBalance(tb);
      setProfitAndLoss(pl);
      setBalanceSheet(bs);
      setCashFlow(cf);
      setGstSummary(gst);
      setArAgeing(ar);
      setApAgeing(ap);
      setCustomerBalances(custBal);
      setGeneralLedger(gl);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load canonical accounting data");
    } finally {
      setLoading(false);
    }
  }, [asOfQuery, dateQuery, fromDate, journalStatusFilter, ledgerAccountCode, sourceTypeFilter, toDate]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  function onSelectFinancialYear(yearId: string) {
    setSelectedYearId(yearId);
    const fy = financialYears.find((row) => String(row.year_id) === yearId);
    if (fy) {
      setFromDate(String(fy.starts_on ?? ""));
      setToDate(String(fy.ends_on ?? ""));
      setAsOfDate(String(fy.ends_on ?? ""));
    } else {
      setFromDate("");
      setToDate("");
      setAsOfDate("");
    }
  }

  async function runAction(label: string, fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await fn();
      setMessage(label);
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Operation failed");
    } finally {
      setBusy(false);
    }
  }

  async function viewJournalDetail(journalId: string) {
    setBusy(true);
    setError("");
    try {
      const detail = await apiFetch<Row>(`accounting/v2/journals/${journalId}`);
      setSelectedJournal(detail);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load journal detail");
    } finally {
      setBusy(false);
    }
  }

  async function downloadCsv() {
    setBusy(true);
    setError("");
    try {
      const resp = await fetch(`/api/loomstack/accounting/v2/export${dateQuery}`);
      if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "loomstack-accounting.csv";
      a.click();
      URL.revokeObjectURL(url);
      setMessage("Canonical accounting CSV export downloaded.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Export failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="acct-root">
      <div className="acct-toolbar">
        <div className="acct-filters">
          <label>
            Financial year
            <select value={selectedYearId} onChange={(e) => onSelectFinancialYear(e.target.value)}>
              <option value="">All dates</option>
              {financialYears.map((fy) => (
                <option key={String(fy.year_id)} value={String(fy.year_id)}>
                  {String(fy.starts_on)} to {String(fy.ends_on)}
                </option>
              ))}
            </select>
          </label>
          <label>
            From
            <input type="date" value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
          </label>
          <label>
            To
            <input type="date" value={toDate} onChange={(e) => setToDate(e.target.value)} />
          </label>
          <label>
            As of
            <input type="date" value={asOfDate} onChange={(e) => setAsOfDate(e.target.value)} />
          </label>
        </div>
        <div className="acct-actions">
          <button className="button secondary" disabled={busy || loading} onClick={() => refresh()}>
            Refresh
          </button>
          <button className="button" disabled={busy || !can("READ")} onClick={downloadCsv}>
            Export CSV
          </button>
        </div>
      </div>

      {capInfo && (
        <p className="acct-meta">
          Company: <strong>{capInfo.company_id}</strong> · Capabilities:{" "}
          {capInfo.capabilities.length ? capInfo.capabilities.join(", ") : "None"}
        </p>
      )}

      {(error || message) && (
        <p className={error ? "state error" : "state acct-success"}>{error || message}</p>
      )}

      <div className="acct-tabs" role="tablist">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            className={tab === t.id ? "acct-tab active" : "acct-tab"}
            onClick={() => setTab(t.id)}
          >
            {t.label}
            {t.id === "pending" && sources.length > 0 ? ` (${sources.length})` : ""}
          </button>
        ))}
      </div>

      {loading && <p className="state">Loading canonical accounting data…</p>}

      {!loading && tab === "overview" && (
        <div className="acct-section">
          <section className="metric-grid">
            <article className="metric">
              <strong>₹{fmt(arAgeing?.total_outstanding)}</strong>
              <span>Receivables outstanding</span>
            </article>
            <article className="metric">
              <strong>₹{fmt(apAgeing?.total_outstanding)}</strong>
              <span>Payables outstanding</span>
            </article>
            <article className="metric">
              <strong>₹{fmt(profitAndLoss?.net_profit)}</strong>
              <span>Net profit</span>
            </article>
            <article className="metric">
              <strong>₹{fmt(cashFlow?.net)}</strong>
              <span>Net cash movement</span>
            </article>
            <article className="metric">
              <strong>₹{fmt(gstSummary?.net_gst_payable)}</strong>
              <span>Net GST payable</span>
            </article>
            <article className="metric">
              <strong>{sources.length}</strong>
              <span>Pending accounting docs</span>
            </article>
          </section>

          <div className="workflow-grid">
            <section className="panel">
              <h2>Ledger integrity</h2>
              <p>
                Trial balance:{" "}
                <strong>{trialBalance?.balanced ? "Balanced" : "Out of balance"}</strong> (Dr{" "}
                {fmt(trialBalance?.debit_total)} / Cr {fmt(trialBalance?.credit_total)})
              </p>
              <p>
                Balance sheet:{" "}
                <strong>{balanceSheet?.balanced ? "Balanced" : "Out of balance"}</strong> (Assets{" "}
                {fmt(balanceSheet?.asset_total)} / Liabilities {fmt(balanceSheet?.liability_total)}{" "}
                / Equity {fmt(balanceSheet?.equity_total)})
              </p>
              <p>
                Source of truth: <code>CANONICAL_POSTED_JOURNALS</code>
              </p>
            </section>
            <section className="panel">
              <h2>ITC review status</h2>
              <p>Eligible ITC: ₹{fmt(gstSummary?.input_gst_eligible_itc?.total)}</p>
              <p>Ineligible ITC: ₹{fmt(gstSummary?.input_gst_ineligible_itc)}</p>
              <p>Pending review: ₹{fmt(gstSummary?.input_gst_pending_review)}</p>
            </section>
          </div>
        </div>
      )}

      {!loading && tab === "accounts" && (
        <div className="workflow-grid">
          <section className="panel">
            <h2>Account groups ({groups.length})</h2>
            {can("CONFIGURE") && (
              <form
                className="create-form"
                action={(form) =>
                  runAction("Account group created.", async () => {
                    await apiFetch("accounting/v2/account-groups", {
                      method: "POST",
                      body: JSON.stringify({
                        code: String(form.get("code")),
                        name: String(form.get("name")),
                        classification: String(form.get("classification")),
                      }),
                    });
                  })
                }
              >
                <label>Code<input name="code" required /></label>
                <label>Name<input name="name" required /></label>
                <label>
                  Classification
                  <select name="classification">
                    <option value="ASSET">ASSET</option>
                    <option value="CONTRA_ASSET">CONTRA_ASSET</option>
                    <option value="LIABILITY">LIABILITY</option>
                    <option value="EQUITY">EQUITY</option>
                    <option value="INCOME">INCOME</option>
                    <option value="EXPENSE">EXPENSE</option>
                  </select>
                </label>
                <button className="button" disabled={busy}>Add group</button>
              </form>
            )}
            <div className="table-wrap">
              <table>
                <thead><tr><th>Code</th><th>Name</th><th>Classification</th></tr></thead>
                <tbody>
                  {groups.map((g) => (
                    <tr key={String(g.group_id)}>
                      <td>{String(g.code)}</td>
                      <td>{String(g.name)}</td>
                      <td>{String(g.classification)}</td>
                    </tr>
                  ))}
                  {groups.length === 0 && (
                    <tr><td colSpan={3}>No account groups configured.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section className="panel">
            <h2>Chart of accounts ({accounts.length})</h2>
            {can("CONFIGURE") && (
              <form
                className="create-form"
                action={(form) =>
                  runAction("Ledger account created.", async () => {
                    await apiFetch("accounting/v2/accounts", {
                      method: "POST",
                      body: JSON.stringify({
                        group_id: String(form.get("group_id")),
                        code: String(form.get("code")),
                        name: String(form.get("name")),
                        normal_side: String(form.get("normal_side")),
                      }),
                    });
                  })
                }
              >
                <label>
                  Group
                  <select name="group_id" required>
                    <option value="">Select group</option>
                    {groups.map((g) => (
                      <option key={String(g.group_id)} value={String(g.group_id)}>
                        {String(g.code)} · {String(g.name)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>Code<input name="code" required /></label>
                <label>Name<input name="name" required /></label>
                <label>
                  Normal side
                  <select name="normal_side">
                    <option value="DEBIT">DEBIT</option>
                    <option value="CREDIT">CREDIT</option>
                  </select>
                </label>
                <button className="button" disabled={busy}>Add account</button>
              </form>
            )}
            <div className="table-wrap">
              <table>
                <thead><tr><th>Code</th><th>Name</th><th>Type</th><th>Normal</th><th>Active</th></tr></thead>
                <tbody>
                  {accounts.map((a) => (
                    <tr key={String(a.account_id)}>
                      <td><b>{String(a.account_code)}</b></td>
                      <td>{String(a.account_name)}</td>
                      <td>{String(a.account_type)}</td>
                      <td>{String(a.balance_nature)}</td>
                      <td>{a.active ? "Yes" : "No"}</td>
                    </tr>
                  ))}
                  {accounts.length === 0 && (
                    <tr><td colSpan={5}>No ledger accounts configured.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section className="panel">
            <h2>Source-to-ledger mappings ({mappings.length})</h2>
            {can("CONFIGURE") && (
              <form
                className="create-form"
                action={(form) =>
                  runAction("Account mapping saved.", async () => {
                    await apiFetch("accounting/v2/mappings", {
                      method: "POST",
                      body: JSON.stringify({
                        source_type: String(form.get("source_type")),
                        account_role: String(form.get("account_role")),
                        account_id: String(form.get("account_id")),
                      }),
                    });
                  })
                }
              >
                <label>
                  Source type
                  <select
                    name="source_type"
                    value={mappingSourceType}
                    onChange={(e) => setMappingSourceType(e.target.value)}
                  >
                    {Object.keys(SOURCE_ROLE_OPTIONS).map((st) => (
                      <option key={st} value={st}>{st}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Role
                  <select name="account_role">
                    {(SOURCE_ROLE_OPTIONS[mappingSourceType] ?? []).map((r) => (
                      <option key={r} value={r}>{r}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Ledger account
                  <select name="account_id" required>
                    <option value="">Select account</option>
                    {accounts.map((a) => (
                      <option key={String(a.account_id)} value={String(a.account_id)}>
                        {String(a.account_code)} · {String(a.account_name)}
                      </option>
                    ))}
                  </select>
                </label>
                <button className="button" disabled={busy}>Save mapping</button>
              </form>
            )}
            <div className="table-wrap">
              <table>
                <thead><tr><th>Source</th><th>Role</th><th>Account</th></tr></thead>
                <tbody>
                  {mappings.map((m) => (
                    <tr key={`${m.source_type}-${m.account_role}`}>
                      <td>{String(m.source_type)}</td>
                      <td>{String(m.account_role)}</td>
                      <td>{String(m.account_code)} · {String(m.account_name)}</td>
                    </tr>
                  ))}
                  {mappings.length === 0 && (
                    <tr><td colSpan={3}>No mappings configured.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {!loading && tab === "journals" && (
        <div className="acct-section">
          <div className="acct-filters">
            <label>
              Status filter
              <select
                value={journalStatusFilter}
                onChange={(e) => setJournalStatusFilter(e.target.value)}
              >
                <option value="">All</option>
                <option value="DRAFT">DRAFT</option>
                <option value="SUBMITTED">SUBMITTED</option>
                <option value="APPROVED">APPROVED</option>
                <option value="POSTED">POSTED</option>
              </select>
            </label>
          </div>

          {can("DRAFT") && (
            <section className="panel">
              <h2>Create manual draft journal</h2>
              <form
                className="create-form"
                action={(form) =>
                  runAction("Manual draft journal created.", async () => {
                    const lines = JSON.parse(String(form.get("lines")));
                    await apiFetch("accounting/v2/journals", {
                      method: "POST",
                      body: JSON.stringify({
                        period_id: String(form.get("period_id")),
                        accounting_date: String(form.get("accounting_date")),
                        idempotency_key: String(form.get("idempotency_key")),
                        narration: String(form.get("narration")),
                        lines,
                      }),
                    });
                  })
                }
              >
                <label>
                  Open period
                  <select name="period_id" required>
                    <option value="">Select period</option>
                    {periods.filter((p) => p.status === "OPEN").map((p) => (
                      <option key={String(p.period_id)} value={String(p.period_id)}>
                        {String(p.starts_on)} to {String(p.ends_on)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>Accounting date<input name="accounting_date" type="date" required /></label>
                <label>Idempotency key<input name="idempotency_key" required /></label>
                <label>Narration<input name="narration" required /></label>
                <label>
                  Lines JSON (account_id, debit, credit)
                  <input name="lines" placeholder='[{"account_id":"...","debit":"100.00","credit":"0.00"},...]' required />
                </label>
                <button className="button" disabled={busy}>Save draft</button>
              </form>
            </section>
          )}

          <section className="panel">
            <h2>Journals ({journals.length})</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Date</th><th>Voucher</th><th>Source Key</th><th>Status</th><th>Actions</th></tr>
                </thead>
                <tbody>
                  {journals.map((j) => {
                    const jid = String(j.journal_id);
                    const status = String(j.status);
                    return (
                      <tr key={jid}>
                        <td>{String(j.accounting_date)}</td>
                        <td>{String(j.voucher_type)}</td>
                        <td><code>{String(j.source_key)}</code></td>
                        <td><span className="acct-badge">{status}</span></td>
                        <td className="acct-row-actions">
                          <button className="button secondary" disabled={busy} onClick={() => viewJournalDetail(jid)}>
                            View
                          </button>
                          {status === "DRAFT" && (can("DRAFT") || can("REVERSE")) && (
                            <button
                              className="button secondary"
                              disabled={busy}
                              onClick={() =>
                                runAction("Journal submitted for approval.", async () => {
                                  await apiFetch(`accounting/v2/journals/${jid}/submit`, { method: "POST", body: "{}" });
                                })
                              }
                            >
                              Submit
                            </button>
                          )}
                          {status === "SUBMITTED" && can("APPROVE") && (
                            <button
                              className="button"
                              disabled={busy}
                              onClick={() =>
                                runAction("Journal approved.", async () => {
                                  await apiFetch(`accounting/v2/journals/${jid}/approve`, { method: "POST", body: "{}" });
                                })
                              }
                            >
                              Approve
                            </button>
                          )}
                          {status === "APPROVED" && can("POST") && (
                            <button
                              className="button"
                              disabled={busy}
                              onClick={() =>
                                runAction("Journal posted.", async () => {
                                  await apiFetch(`accounting/v2/journals/${jid}/post`, { method: "POST", body: "{}" });
                                })
                              }
                            >
                              Post
                            </button>
                          )}
                          {status === "POSTED" && can("REVERSE") && (
                            <button
                              className="button secondary"
                              disabled={busy}
                              onClick={() => {
                                const periodId = periods.find((p) => p.status === "OPEN")?.period_id;
                                const reason = window.prompt("Reason for reversal:");
                                if (!reason?.trim() || !periodId) return;
                                runAction("Reversal draft requested.", async () => {
                                  await apiFetch(`accounting/v2/journals/${jid}/request-reversal`, {
                                    method: "POST",
                                    body: JSON.stringify({
                                      period_id: String(periodId),
                                      accounting_date: new Date().toISOString().slice(0, 10),
                                      reason: reason.trim(),
                                    }),
                                  });
                                });
                              }}
                            >
                              Reverse
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {journals.length === 0 && (
                    <tr><td colSpan={5}>No journals match the current filter.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {selectedJournal && (
            <section className="panel">
              <div className="panel-header">
                <h2>Journal detail: {String(selectedJournal.source_key)}</h2>
                <button className="button secondary" onClick={() => setSelectedJournal(null)}>Close</button>
              </div>
              <p>
                Status: <strong>{String(selectedJournal.status)}</strong> · Date:{" "}
                {String(selectedJournal.accounting_date)} · Narration:{" "}
                {String(selectedJournal.narration || "—")}
              </p>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>#</th><th>Account</th><th>Debit</th><th>Credit</th></tr></thead>
                  <tbody>
                    {((selectedJournal.lines as Row[]) ?? []).map((l) => (
                      <tr key={String(l.line_no)}>
                        <td>{String(l.line_no)}</td>
                        <td>{String(l.account_code)} · {String(l.account_name)}</td>
                        <td>{fmt(l.debit)}</td>
                        <td>{fmt(l.credit)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </div>
      )}

      {!loading && tab === "pending" && (
        <section className="panel">
          <div className="panel-header">
            <h2>Pending accounting documents ({sources.length})</h2>
            <div className="acct-actions">
              <select value={sourceTypeFilter} onChange={(e) => setSourceTypeFilter(e.target.value)}>
                <option value="">All source types</option>
                <option value="SALES_INVOICE">SALES_INVOICE</option>
                <option value="SUPPLIER_INVOICE">SUPPLIER_INVOICE</option>
                <option value="PAYMENT_RECEIPT">PAYMENT_RECEIPT</option>
                <option value="CREDIT_DEBIT_NOTE">CREDIT_DEBIT_NOTE</option>
              </select>
              {can("DRAFT") && (
                <button
                  className="button"
                  disabled={busy}
                  onClick={() =>
                    runAction("Pending sources retry completed.", async () => {
                      const res = await apiFetch<{ generated_count: number; pending_count: number }>(
                        "accounting/v2/sources/retry",
                        {
                          method: "POST",
                          body: JSON.stringify(sourceTypeFilter ? { source_type: sourceTypeFilter } : {}),
                        },
                      );
                      setMessage(
                        `Generated ${res.generated_count}, still pending ${res.pending_count}.`,
                      );
                    })
                  }
                >
                  Retry all pending
                </button>
              )}
            </div>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Source type</th><th>Source ID</th><th>Queued at</th><th>Action</th></tr></thead>
              <tbody>
                {sources.map((s) => (
                  <tr key={`${s.source_type}-${s.source_id}`}>
                    <td>{String(s.source_type)}</td>
                    <td><code>{String(s.source_id)}</code></td>
                    <td>{String(s.queued_at)}</td>
                    <td>
                      {can("DRAFT") && (
                        <button
                          className="button secondary"
                          disabled={busy}
                          onClick={() =>
                            runAction("Draft journal generated.", async () => {
                              await apiFetch(
                                `accounting/v2/sources/${String(s.source_type)}/${String(s.source_id)}/generate`,
                                { method: "POST", body: "{}" },
                              );
                            })
                          }
                        >
                          Generate draft
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
                {sources.length === 0 && (
                  <tr><td colSpan={4}>No pending accounting documents.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!loading && tab === "balances" && (
        <div className="acct-section">
          <div className="workflow-grid">
            <section className="panel">
              <h2>Receivables ageing (as of {arAgeing?.as_of ?? "today"})</h2>
              <p>Total outstanding: <strong>₹{fmt(arAgeing?.total_outstanding)}</strong></p>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Bucket</th><th>Amount</th></tr></thead>
                  <tbody>
                    {Object.entries(arAgeing?.buckets ?? {}).map(([bucket, amt]) => (
                      <tr key={bucket}><td>{bucket.replace("_", "–")}</td><td>₹{fmt(amt)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
            <section className="panel">
              <h2>Payables ageing (as of {apAgeing?.as_of ?? "today"})</h2>
              <p>Total outstanding: <strong>₹{fmt(apAgeing?.total_outstanding)}</strong></p>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Bucket</th><th>Amount</th></tr></thead>
                  <tbody>
                    {Object.entries(apAgeing?.buckets ?? {}).map(([bucket, amt]) => (
                      <tr key={bucket}><td>{bucket.replace("_", "–")}</td><td>₹{fmt(amt)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
          <section className="panel">
            <h2>Customer outstanding balances ({customerBalances.length})</h2>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Customer</th><th>Open invoices</th><th>Posted outstanding</th><th>Unapplied advance</th></tr></thead>
                <tbody>
                  {customerBalances.map((cb) => (
                    <tr key={String(cb.customer_account_id)}>
                      <td>{String(cb.customer_name)}</td>
                      <td>{String(cb.open_invoices)}</td>
                      <td>₹{fmt(cb.outstanding_amount)}</td>
                      <td>₹{fmt(cb.unapplied_advance)}</td>
                    </tr>
                  ))}
                  {customerBalances.length === 0 && (
                    <tr><td colSpan={4}>No open customer balances or unapplied advances.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {!loading && tab === "gst" && (
        <section className="panel">
          <h2>GST &amp; Input Tax Credit summary</h2>
          {!gstSummary?.configured ? (
            <p className="state">GST ledger mappings are not configured for this company yet.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Category</th><th>CGST</th><th>SGST</th><th>IGST</th><th>Total</th></tr></thead>
                <tbody>
                  <tr>
                    <td>Output GST (Sales)</td>
                    <td>₹{fmt(gstSummary.output_gst.CGST)}</td>
                    <td>₹{fmt(gstSummary.output_gst.SGST)}</td>
                    <td>₹{fmt(gstSummary.output_gst.IGST)}</td>
                    <td><strong>₹{fmt(gstSummary.output_gst.total)}</strong></td>
                  </tr>
                  <tr>
                    <td>Credit / Debit Note Adjustments</td>
                    <td>₹{fmt(gstSummary.note_adjustments.CGST)}</td>
                    <td>₹{fmt(gstSummary.note_adjustments.SGST)}</td>
                    <td>₹{fmt(gstSummary.note_adjustments.IGST)}</td>
                    <td><strong>₹{fmt(gstSummary.note_adjustments.total)}</strong></td>
                  </tr>
                  <tr>
                    <td>Eligible Input GST (ITC)</td>
                    <td>₹{fmt(gstSummary.input_gst_eligible_itc.CGST)}</td>
                    <td>₹{fmt(gstSummary.input_gst_eligible_itc.SGST)}</td>
                    <td>₹{fmt(gstSummary.input_gst_eligible_itc.IGST)}</td>
                    <td><strong>₹{fmt(gstSummary.input_gst_eligible_itc.total)}</strong></td>
                  </tr>
                  <tr>
                    <td>Ineligible ITC</td><td colSpan={3}>—</td><td>₹{fmt(gstSummary.input_gst_ineligible_itc)}</td>
                  </tr>
                  <tr>
                    <td>Pending ITC Review</td><td colSpan={3}>—</td><td>₹{fmt(gstSummary.input_gst_pending_review)}</td>
                  </tr>
                  <tr>
                    <td><strong>Net GST Payable</strong></td><td colSpan={3}>—</td>
                    <td><strong>₹{fmt(gstSummary.net_gst_payable)}</strong></td>
                  </tr>
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {!loading && tab === "statements" && (
        <div className="workflow-grid">
          <section className="panel">
            <h2>Trial balance</h2>
            <p>
              Dr ₹{fmt(trialBalance?.debit_total)} / Cr ₹{fmt(trialBalance?.credit_total)} ·{" "}
              <strong>{trialBalance?.balanced ? "Balanced" : "Out of balance"}</strong>
            </p>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Code</th><th>Account</th><th>Debit</th><th>Credit</th></tr></thead>
                <tbody>
                  {((trialBalance?.accounts as Row[]) ?? []).map((a) => (
                    <tr key={String(a.account_code)}>
                      <td>{String(a.account_code)}</td>
                      <td>{String(a.account_name)}</td>
                      <td>₹{fmt(a.debit)}</td>
                      <td>₹{fmt(a.credit)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="panel">
            <h2>Profit &amp; loss</h2>
            <p>
              Income ₹{fmt(profitAndLoss?.income_total)} · Expenses ₹{fmt(profitAndLoss?.expense_total)} ·{" "}
              <strong>Net profit ₹{fmt(profitAndLoss?.net_profit)}</strong>
            </p>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Type</th><th>Account</th><th>Net</th></tr></thead>
                <tbody>
                  {((profitAndLoss?.income as Row[]) ?? []).map((i) => (
                    <tr key={String(i.account_id)}><td>Income</td><td>{String(i.account_code)} · {String(i.account_name)}</td><td>₹{fmt(i.net)}</td></tr>
                  ))}
                  {((profitAndLoss?.expenses as Row[]) ?? []).map((e) => (
                    <tr key={String(e.account_id)}><td>Expense</td><td>{String(e.account_code)} · {String(e.account_name)}</td><td>₹{fmt(e.net)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="panel">
            <h2>Balance sheet</h2>
            <p>
              Assets ₹{fmt(balanceSheet?.asset_total)} · Liabilities ₹{fmt(balanceSheet?.liability_total)} ·{" "}
              Equity ₹{fmt(balanceSheet?.equity_total)} · Unclosed P&amp;L ₹{fmt(balanceSheet?.unclosed_net_profit)} ·{" "}
              <strong>{balanceSheet?.balanced ? "Balanced" : "Out of balance"}</strong>
            </p>
          </section>
          <section className="panel">
            <h2>Cash flow</h2>
            {cashFlow?.configured ? (
              <p>
                Inflows ₹{fmt(cashFlow.inflows)} · Outflows ₹{fmt(cashFlow.outflows)} ·{" "}
                <strong>Net ₹{fmt(cashFlow.net)}</strong>
              </p>
            ) : (
              <p className="state">No cash/bank account is mapped yet.</p>
            )}
          </section>
        </div>
      )}

      {!loading && tab === "ledger" && (
        <section className="panel">
          <div className="panel-header">
            <h2>General ledger ({generalLedger.length} lines)</h2>
            <div className="acct-actions">
              <input
                className="search"
                placeholder="Filter by account code"
                value={ledgerAccountCode}
                onChange={(e) => setLedgerAccountCode(e.target.value)}
              />
              <button className="button secondary" disabled={busy} onClick={downloadCsv}>
                Download CSV
              </button>
            </div>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Date</th><th>Voucher</th><th>Account</th><th>Debit</th><th>Credit</th><th>Balance</th></tr></thead>
              <tbody>
                {generalLedger.map((r, idx) => (
                  <tr key={`${r.journal_id}-${r.line_no}-${idx}`}>
                    <td>{String(r.accounting_date)}</td>
                    <td>{String(r.voucher_type)}</td>
                    <td>{String(r.account_code)} · {String(r.account_name)}</td>
                    <td>₹{fmt(r.debit)}</td>
                    <td>₹{fmt(r.credit)}</td>
                    <td>₹{fmt(r.running_balance)}</td>
                  </tr>
                ))}
                {generalLedger.length === 0 && (
                  <tr><td colSpan={6}>No posted ledger entries for the selected filters.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!loading && tab === "periods" && (
        <div className="workflow-grid">
          <section className="panel">
            <h2>Financial years ({financialYears.length})</h2>
            {can("CONFIGURE") && (
              <form
                className="create-form"
                action={(form) =>
                  runAction("Financial year opened.", async () => {
                    await apiFetch("accounting/v2/financial-years", {
                      method: "POST",
                      body: JSON.stringify({
                        starts_on: String(form.get("starts_on")),
                        ends_on: String(form.get("ends_on")),
                      }),
                    });
                  })
                }
              >
                <label>Starts on<input name="starts_on" type="date" required /></label>
                <label>Ends on<input name="ends_on" type="date" required /></label>
                <button className="button" disabled={busy}>Create financial year</button>
              </form>
            )}
            <ul>
              {financialYears.map((fy) => (
                <li key={String(fy.year_id)}>
                  {String(fy.starts_on)} to {String(fy.ends_on)}
                </li>
              ))}
            </ul>
          </section>
          <section className="panel">
            <h2>Accounting periods ({periods.length})</h2>
            {can("CONFIGURE") && (
              <form
                className="create-form"
                action={(form) =>
                  runAction("Accounting period created.", async () => {
                    await apiFetch("accounting/v2/periods", {
                      method: "POST",
                      body: JSON.stringify({
                        year_id: String(form.get("year_id")),
                        starts_on: String(form.get("starts_on")),
                        ends_on: String(form.get("ends_on")),
                      }),
                    });
                  })
                }
              >
                <label>
                  Financial year
                  <select name="year_id" required>
                    <option value="">Select year</option>
                    {financialYears.map((fy) => (
                      <option key={String(fy.year_id)} value={String(fy.year_id)}>
                        {String(fy.starts_on)} to {String(fy.ends_on)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>Starts on<input name="starts_on" type="date" required /></label>
                <label>Ends on<input name="ends_on" type="date" required /></label>
                <button className="button" disabled={busy}>Open period</button>
              </form>
            )}
            <div className="table-wrap">
              <table>
                <thead><tr><th>Range</th><th>Status</th><th>Actions</th></tr></thead>
                <tbody>
                  {periods.map((p) => {
                    const pid = String(p.period_id);
                    const status = String(p.status);
                    return (
                      <tr key={pid}>
                        <td>{String(p.starts_on)} to {String(p.ends_on)}</td>
                        <td><span className="acct-badge">{status}</span></td>
                        <td className="acct-row-actions">
                          {can("CONFIGURE") && status === "OPEN" && (
                            <button
                              className="button secondary"
                              disabled={busy}
                              onClick={() =>
                                runAction("Period soft-closed.", async () => {
                                  await apiFetch(`accounting/v2/periods/${pid}/status`, {
                                    method: "POST",
                                    body: JSON.stringify({ status: "SOFT_CLOSED" }),
                                  });
                                })
                              }
                            >
                              Soft close
                            </button>
                          )}
                          {can("CONFIGURE") && status === "SOFT_CLOSED" && (
                            <button
                              className="button"
                              disabled={busy}
                              onClick={() =>
                                runAction("Period locked.", async () => {
                                  await apiFetch(`accounting/v2/periods/${pid}/status`, {
                                    method: "POST",
                                    body: JSON.stringify({ status: "LOCKED" }),
                                  });
                                })
                              }
                            >
                              Lock
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {periods.length === 0 && (
                    <tr><td colSpan={3}>No accounting periods created.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
