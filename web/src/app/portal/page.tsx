"use client";

import { useEffect, useState } from "react";
import { AstryxStatusBadge, AstryxWeavePlaceholder } from "@/components/AstryxUI";
import { apiFetch } from "@/lib/api";

type CatalogueRow = Record<string, unknown>;

export default function PortalPage() {
  const [rows, setRows] = useState<CatalogueRow[]>([]);
  const [enquiries, setEnquiries] = useState<CatalogueRow[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const [linkedAccount, setLinkedAccount] = useState(true);

  async function submitEnquiry(form: FormData, row: CatalogueRow) {
    setError("");
    setMessage("");
    try {
      const endpoint = linkedAccount ? "sales/enquiries" : "auth/portal/enquiries";
      const result = await apiFetch<CatalogueRow>(endpoint, {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          design_id: String(row.design_id),
          design_number: String(row.design_number ?? ""),
          mill_name: String(row.mill_name ?? ""),
          company_slug: String(row.company_slug ?? ""),
          quantity: Number(form.get("quantity")),
          unit: String(form.get("unit")),
        }),
      });
      setMessage(`Quotation enquiry ${String(result.enquiry_id)} submitted.`);
      setEnquiries(await apiFetch<CatalogueRow[]>(endpoint));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not submit enquiry");
    }
  }

  useEffect(() => {
    Promise.all([
      apiFetch<CatalogueRow[]>("portal/catalogue"),
      apiFetch<CatalogueRow[]>("sales/enquiries"),
    ])
      .then(([catalogue, history]) => {
        setLinkedAccount(true);
        setRows(catalogue);
        setEnquiries(history);
      })
      .catch(() => {
        setLinkedAccount(false);
        Promise.all([
          apiFetch<CatalogueRow[]>("auth/portal/catalogue"),
          apiFetch<CatalogueRow[]>("auth/portal/enquiries"),
        ])
          .then(([catalogue, history]) => {
            setRows(catalogue);
            setEnquiries(history);
          })
          .catch((cause: Error) => setError(cause.message));
      });
  }, []);

  const filtered = rows.filter((row) =>
    JSON.stringify(row).toLowerCase().includes(query.toLowerCase()),
  );

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <div>
          <p className="eyebrow">LOOMSTACK SHOWROOM</p>
          <h1>Fabric lookbook</h1>
        </div>
        <a className="button secondary" href="/portal/login">
          Switch account
        </a>
      </header>
      {error && <p className="state error">{error}</p>}
      {message && (
        <p className="state">
          <AstryxStatusBadge label={message} tone="success" />
        </p>
      )}
      <input
        className="search portal-search"
        placeholder="Search mill, design or quality…"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />
      <section className="catalogue-grid">
        {filtered.map((row) => (
          <article className="catalogue-card" key={String(row.design_id)}>
            <AstryxWeavePlaceholder
              title={String(row.design_number)}
              mill={String(row.mill_name)}
            />
            <div className="catalogue-card-body">
              <p className="catalogue-mill">{String(row.mill_name)}</p>
              <h2>{String(row.design_number)}</h2>
              <p>
                {String(row.quality_name)} · {row.grade ? String(row.grade) : "Standard"}
              </p>
              <span>{String(row.available_units)} units available</span>
              <form
                className="create-form"
                action={(form) => submitEnquiry(form, row)}
              >
                <label>
                  Quantity
                  <input name="quantity" type="number" min="0.01" step="0.01" required />
                </label>
                <label>
                  Unit
                  <select name="unit">
                    <option>METRE</option>
                    <option>TAKA</option>
                    <option>ROLL</option>
                  </select>
                </label>
                <button className="button accent">Request quote</button>
              </form>
            </div>
          </article>
        ))}
        {filtered.length === 0 && !error && (
          <p className="state">No published fabrics available yet.</p>
        )}
      </section>
      <section className="panel">
        <h2>Quotation history</h2>
        {enquiries.length === 0 ? (
          <p className="state">No enquiries submitted yet.</p>
        ) : (
          <ul className="history-list">
            {enquiries.map((row) => (
              <li key={String(row.enquiry_id)}>
                <strong>{String(row.source_reference ?? "Enquiry")}</strong>
                <AstryxStatusBadge label={String(row.status)} />
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
