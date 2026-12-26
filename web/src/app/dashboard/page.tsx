"use client";

import { useEffect, useState } from "react";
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
      <p className="status">API status: <strong>{status}</strong></p>
      <section className="metric-grid">
        {Object.entries(counts).map(([label, value]) => (
          <article className="metric" key={label}>
            <strong>{value}</strong>
            <span>{label}</span>
          </article>
        ))}
      </section>
    </AppShell>
  );
}
