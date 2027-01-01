"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { AstryxMetric, AstryxSectionHeader, AstryxStatusBadge } from "@/components/AstryxUI";
import { apiFetch } from "@/lib/api";

type ExecSummary = {
  company_id: string;
  policy_status: string;
  pending_accounting_docs: number | null;
  receivables_outstanding: string | null;
  payables_outstanding: string | null;
  revenue_total: string | null;
  expense_total: string | null;
  open_sales_orders: number | null;
  open_purchase_orders: number | null;
  available_inventory_units: number | null;
  reserved_inventory_units: number | null;
  customers_count: number | null;
  suppliers_count: number | null;
};

function fmtMoney(val: string | null | undefined): string {
  if (val === null || val === undefined || val === "") return "—";
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  return `₹${num.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtCount(val: number | null | undefined): string {
  if (val === null || val === undefined) return "—";
  return val.toLocaleString("en-IN");
}

export default function DashboardPage() {
  const [summary, setSummary] = useState<ExecSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    setLoading(true);
    apiFetch<ExecSummary>("dashboard/executive-summary")
      .then((data) => setSummary(data))
      .catch((cause: Error) => setError(cause.message))
      .finally(() => setLoading(false));
  }, []);

  const netProfit =
    summary?.revenue_total != null && summary?.expense_total != null
      ? (Number(summary.revenue_total) - Number(summary.expense_total)).toFixed(2)
      : null;

  return (
    <AppShell title="Executive Overview">
      <section className="hero-banner">
        <div>
          <p className="hero-eyebrow">LOOMSTACK TEXTILE ERP</p>
          <h2>Live Operational &amp; Financial Pulse</h2>
          <p className="hero-sub">
            Queried directly from canonical posted ledgers and operational tables.
            {summary?.policy_status === "PROVISIONAL_PENDING_CA_REVIEW" &&
              " Provisional accounting policies active."}
          </p>
        </div>
        <div className="hero-actions">
          <Link className="button hero-btn" href="/accounting">
            Open accounting
          </Link>
          <Link className="button secondary" href="/catalogue">
            Catalogue
          </Link>
        </div>
      </section>

      {error && <p className="state error">{error}</p>}
      {loading && <p className="state">Loading live business metrics…</p>}

      {!loading && summary && (
        <>
          <AstryxSectionHeader
            eyebrow="Finance"
            title="Key balances"
            action={
              <AstryxStatusBadge label="Provisional — CA review pending" tone="warning" />
            }
          />
          <section className="metric-grid">
            <AstryxMetric label="Receivables" value={fmtMoney(summary.receivables_outstanding)} />
            <AstryxMetric label="Payables" value={fmtMoney(summary.payables_outstanding)} />
            <AstryxMetric label="Revenue" value={fmtMoney(summary.revenue_total)} />
            <AstryxMetric label="Expenses" value={fmtMoney(summary.expense_total)} />
            <AstryxMetric label="Net profit" value={fmtMoney(netProfit)} caption="Accrual basis" />
            <AstryxMetric label="Pending docs" value={fmtCount(summary.pending_accounting_docs)} />
          </section>

          <section className="workflow-grid" style={{ marginTop: 22 }}>
            <article className="panel">
              <h2>Operations Snapshot</h2>
              <ul>
                <li>Open sales orders: <strong>{fmtCount(summary.open_sales_orders)}</strong></li>
                <li>Open purchase orders: <strong>{fmtCount(summary.open_purchase_orders)}</strong></li>
                <li>Available inventory units: <strong>{fmtCount(summary.available_inventory_units)}</strong></li>
                <li>Reserved inventory units: <strong>{fmtCount(summary.reserved_inventory_units)}</strong></li>
                <li>Company customers: <strong>{fmtCount(summary.customers_count)}</strong></li>
                <li>Active suppliers: <strong>{fmtCount(summary.suppliers_count)}</strong></li>
              </ul>
            </article>

            <article className="panel">
              <h2>Quick Workspaces</h2>
              <div className="acct-row-actions" style={{ marginTop: 14 }}>
                <Link className="button" href="/accounting">Accounting</Link>
                <Link className="button secondary" href="/procurement">Procurement</Link>
                <Link className="button secondary" href="/inventory">Inventory</Link>
                <Link className="button secondary" href="/billing">Billing &amp; GST</Link>
                <Link className="button secondary" href="/dispatch">Dispatch</Link>
                <Link className="button secondary" href="/customers">Customers</Link>
              </div>
            </article>
          </section>
        </>
      )}
    </AppShell>
  );
}
