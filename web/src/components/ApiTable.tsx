"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type ApiRow = Record<string, unknown>;

export function ApiTable({
  endpoint,
  columns,
  title,
}: {
  endpoint: string;
  columns: { key: string; label: string }[];
  title: string;
}) {
  const [rows, setRows] = useState<ApiRow[]>([]);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");

  useEffect(() => {
    apiFetch<ApiRow[]>(endpoint)
      .then(setRows)
      .then(() => setStatus("ready"))
      .catch((cause: Error) => {
        setError(cause.message);
        setStatus("error");
      });
  }, [endpoint]);

  const filtered = rows.filter((row) =>
    JSON.stringify(row).toLowerCase().includes(query.toLowerCase()),
  );

  return (
    <section className="panel">
      <div className="panel-header">
        <h2>{title}</h2>
        <input
          className="search"
          placeholder="Search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      </div>
      {status === "loading" && <p className="state">Loading…</p>}
      {status === "error" && <p className="state error">{error}</p>}
      {status === "ready" && filtered.length === 0 && (
        <p className="state">No records found.</p>
      )}
      {status === "ready" && filtered.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                {columns.map((column) => (
                  <th key={column.key}>{column.label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filtered.map((row, rowIndex) => (
                <tr key={String(row[columns[0]?.key] ?? rowIndex)}>
                  {columns.map((column) => (
                    <td key={column.key}>
                      {row[column.key] == null ? "—" : String(row[column.key])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
