"use client";

import { FormEvent, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function InventoryWorkflow() {
  const [designs, setDesigns] = useState<Row[]>([]);
  const [locations, setLocations] = useState<Row[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function refresh() {
    const [d, l] = await Promise.all([
      apiFetch<Row[]>("catalogue/designs"), apiFetch<Row[]>("inventory/locations"),
    ]);
    setDesigns(d); setLocations(l);
  }
  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, []);

  async function adjust(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setMessage("");
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      const result = await apiFetch<Row>("inventory/adjustments", {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          design_id: form.get("design_id"),
          shade_id: form.get("shade_id") || null,
          location_id: form.get("location_id") || null,
          unit_type: form.get("unit_type"), direction: form.get("direction"),
          quantity_units: Number(form.get("quantity_units")), reason: form.get("reason"),
        }),
      });
      setMessage(`Posted ${String(result.direction).toLowerCase()} adjustment: ${String(result.quantity_units)} ${String(form.get("unit_type"))}.`);
      formElement.reset(); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Adjustment failed"); }
    finally { setBusy(false); }
  }

  async function createLocation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setMessage("");
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      await apiFetch("inventory/locations", { method: "POST", body: JSON.stringify({
        location_code: form.get("location_code"), location_name: form.get("location_name"),
        parent_location_id: form.get("parent_location_id") || null,
      }) });
      setMessage("Inventory location created."); formElement.reset(); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Location create failed"); }
    finally { setBusy(false); }
  }

  return <section className="workflow-grid">
    <div className="panel"><h2>Post inventory adjustment</h2>
      <p>Every adjustment is recorded as a stock ledger movement. Removals cannot consume reserved stock.</p>
      <form className="create-form" onSubmit={adjust}>
        <label>Design<select name="design_id" required defaultValue=""><option value="">Select fabric</option>
          {designs.map((d) => <option key={String(d.design_id)} value={String(d.design_id)}>{String(d.mill_name)} · {String(d.design_number || d.design_name)} · {String(d.quality_name)} {String(d.grade)}</option>)}
        </select></label>
        <label>Unit<select name="unit_type"><option>TAKA</option><option>ROLL</option></select></label>
        <label>Action<select name="direction"><option value="ADD">Add verified stock</option><option value="REMOVE">Write off available stock</option></select></label>
        <label>Units<input type="number" name="quantity_units" min="1" step="1" required /></label>
        <label>Location<select name="location_id" defaultValue=""><option value="">Unassigned</option>{locations.map((l) => <option key={String(l.location_id)} value={String(l.location_id)}>{String(l.location_code)} · {String(l.location_name)}</option>)}</select></label>
        <label>Reason<input name="reason" required /></label>
        <button className="button" disabled={busy}>Post adjustment</button>
      </form>
    </div>
    <div className="panel"><h2>Inventory locations</h2>
      <form className="create-form" onSubmit={createLocation}>
        <label>Location code<input name="location_code" required /></label>
        <label>Location name<input name="location_name" required /></label>
        <label>Parent location<select name="parent_location_id" defaultValue=""><option value="">No parent</option>{locations.map((l) => <option key={String(l.location_id)} value={String(l.location_id)}>{String(l.location_name)}</option>)}</select></label>
        <button className="button" disabled={busy}>Create location</button>
      </form>
    </div>
    {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
  </section>;
}
