"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type CatalogueRow = Record<string, unknown>;

export default function PortalPage() {
  const [rows, setRows] = useState<CatalogueRow[]>([]);
  const [enquiries, setEnquiries] = useState<CatalogueRow[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function submitEnquiry(form: FormData, designId: string) {
    setError(""); setMessage("");
    try {
      const result = await apiFetch<CatalogueRow>("sales/enquiries", {
        method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ design_id: designId, quantity: Number(form.get("quantity")), unit: String(form.get("unit")) }),
      });
      setMessage(`Enquiry ${String(result.enquiry_id)} sent.`);
      setEnquiries(await apiFetch<CatalogueRow[]>("sales/enquiries"));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not send enquiry"); }
  }

  useEffect(() => {
    Promise.all([
      apiFetch<CatalogueRow[]>("portal/catalogue"),
      apiFetch<CatalogueRow[]>("sales/enquiries"),
    ])
      .then(([catalogue, history]) => {
        setRows(catalogue);
        setEnquiries(history);
      })
      .catch((cause: Error) => setError(cause.message));
  }, []);

  const filtered = rows.filter((row) =>
    JSON.stringify(row).toLowerCase().includes(query.toLowerCase()),
  );

  return (
    <main className="portal-shell">
      <header className="portal-header">
        <div>
          <p className="eyebrow">CUSTOMER PORTAL</p>
          <h1>Fabric catalogue</h1>
        </div>
        <a className="button secondary" href="/portal/login">Switch account</a>
      </header>
      {error && <p className="state error">{error}</p>}
      {message && <p className="state">{message}</p>}
      <input
        className="search portal-search"
        placeholder="Search mill, design or quality"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />
      <section className="catalogue-grid">
        {filtered.map((row) => (
          <article className="catalogue-card" key={String(row.design_id)}>
            <p className="catalogue-mill">{String(row.mill_name)}</p>
            <h2>{String(row.design_number)}</h2>
            <p>{String(row.quality_name)} · {row.grade ? String(row.grade) : "Standard"}</p>
            <span>{String(row.available_units)} units available</span>
            <form className="create-form" action={(form) => submitEnquiry(form, String(row.design_id))}>
              <label>Enquiry quantity<input name="quantity" type="number" min="0.01" step="0.01" required /></label>
              <label>Quantity basis<select name="unit"><option>METRE</option><option>TAKA</option><option>ROLL</option></select></label>
              <button className="button">Send enquiry</button>
            </form>
          </article>
        ))}
        {filtered.length === 0 && !error && <p className="state">No catalogue items available.</p>}
      </section>
      <section className="panel">
        <h2>Enquiry history</h2>
        {enquiries.length === 0 ? (
          <p className="state">No enquiries submitted.</p>
        ) : (
          <ul className="history-list">
            {enquiries.map((row) => (
              <li key={String(row.enquiry_id)}>
                <strong>{String(row.status)}</strong>
                <span>{String(row.source_reference ?? "")}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
