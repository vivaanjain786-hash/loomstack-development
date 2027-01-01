"use client";

import { useEffect, useState } from "react";
import { Card } from "@astryxdesign/core/Card";
import { AppShell } from "@/components/AppShell";
import { apiFetch } from "@/lib/api";

export default function DashboardPage() {
  const [status, setStatus] = useState("Loading…");
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [error, setError] = useState("");

  useEffect(() => {
    Promise.all([
      apiFetch<unknown[]>("mills"),
      apiFetch<unknown[]>("suppliers"),
      apiFetch<unknown[]>("customers"),
      apiFetch<unknown[]>("procurement/orders"),
      apiFetch<unknown[]>("inventory/availability"),
    ])
      .then(([mills, suppliers, customers, orders, inventory]) =>
        setCounts({
          Mills: mills.length,
          Suppliers: suppliers.length,
          Customers: customers.length,
          "Purchase orders": orders.length,
          "Inventory designs": inventory.length,
        }),
      )
      .then(() => setStatus("Connected"))
      .catch((cause: Error) => setError(cause.message));
  }, []);

  return (
    <AppShell title="Operations dashboard">
      {error && <p className="state error">{error}</p>}
      <div className="dashboard-hero"><div><h2>Textile operations, in focus.</h2><p>Track procurement, customers and fabric inventory from one workspace.</p></div><p className="status">API status: <strong>{status}</strong></p></div>
      <section className="metric-grid">
        {Object.entries(counts).map(([label, value]) => (
          <Card className="metric" key={label}>
            <strong>{value}</strong>
            <span>{label}</span>
          </Card>
        ))}
      </section>
    </AppShell>
  );
}
