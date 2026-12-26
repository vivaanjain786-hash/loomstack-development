"use client";

import { FormEvent, useState } from "react";
import { apiFetch } from "@/lib/api";

export function CreateMasterForm({ kind }: { kind: "mill" | "supplier" | "customer" }) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setSuccess("");
    const form = new FormData(event.currentTarget);
    const values: Record<string, string | number> = {};
    form.forEach((value, key) => {
      if (typeof value === "string") values[key] = value;
    });
    if (kind === "customer" && values.credit_days) {
      values.credit_days = Number(values.credit_days);
    }
    if (kind === "supplier" && values.credit_days) {
      values.credit_days = Number(values.credit_days);
    }
    try {
      await apiFetch(kind === "mill" ? "mills" : kind === "supplier" ? "suppliers" : "customers", {
        method: "POST",
        body: JSON.stringify(values),
      });
      setSuccess(`${kind[0].toUpperCase()}${kind.slice(1)} created.`);
      event.currentTarget.reset();
      window.setTimeout(() => window.location.reload(), 500);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Create failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="panel create-panel">
      <button className="button" type="button" onClick={() => setOpen((value) => !value)}>
        {open ? "Close form" : `Create ${kind}`}
      </button>
      {open && (
        <form onSubmit={submit} className="create-form">
          {kind === "mill" && (
            <>
              <label>Mill code<input name="mill_code" required /></label>
              <label>
                Mill
                <select name="mill_name" required>
                  <option value="">Select</option>
                  <option>Valiant</option>
                  <option>Cadini</option>
                  <option>Jtex</option>
                  <option>Raymond</option>
                  <option>Grado</option>
                </select>
              </label>
            </>
          )}
          {kind === "supplier" && (
            <>
              <label>Supplier code<input name="supplier_code" required /></label>
              <label>Supplier name<input name="supplier_name" required /></label>
              <label>Supplier type<input name="supplier_type" required /></label>
              <label>Phone<input name="primary_phone" required /></label>
              <label>Email<input name="email" type="email" required /></label>
              <label>GSTIN<input name="gstin" required /></label>
              <label>Address<input name="address_line_1" required /></label>
              <label>City<input name="city" required /></label>
              <label>Credit days<input name="credit_days" type="number" min="0" defaultValue="30" /></label>
            </>
          )}
          {kind === "customer" && (
            <>
              <label>Display name<input name="display_name" required /></label>
              <label>Legal name<input name="legal_name" /></label>
              <label>PAN<input name="pan" /></label>
              <label>GSTIN<input name="gstin" /></label>
              <label>Credit days<input name="credit_days" type="number" min="0" defaultValue="30" /></label>
              <label>Credit limit<input name="credit_limit" type="number" min="0" step="0.01" /></label>
            </>
          )}
          {error && <p className="state error">{error}</p>}
          {success && <p className="state">{success}</p>}
          <button className="button" disabled={loading} type="submit">
            {loading ? "Saving…" : "Save"}
          </button>
        </form>
      )}
    </section>
  );
}
