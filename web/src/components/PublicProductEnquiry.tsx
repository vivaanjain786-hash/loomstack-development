"use client";

import { Button } from "@astryxdesign/core/Button";
import { useState } from "react";

type Props = {
  slug: string;
  catalogueProductId: string;
  designId: string;
  shadeId: string | null;
};

export function PublicProductEnquiry({
  slug,
  catalogueProductId,
  designId,
  shadeId,
}: Props) {
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function submitEnquiry(form: FormData) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const response = await fetch(`/api/loomstack/public/catalogue/${slug}/enquiries`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: JSON.stringify({
          catalogue_product_id: catalogueProductId,
          design_id: designId,
          shade_id: shadeId,
          business_name: String(form.get("business_name")),
          gstin: String(form.get("gstin")),
          office_location: String(form.get("office_location")),
          contact_name: String(form.get("contact_name")),
          phone: String(form.get("phone")),
          email: String(form.get("email")),
          quantity: Number(form.get("quantity")),
          quantity_unit: String(form.get("quantity_unit")),
          message: String(form.get("message")),
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error?.message ?? "Could not submit enquiry.");
      setMessage(`Enquiry ${String(data.catalogue_enquiry_id)} submitted.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not submit enquiry.");
    } finally {
      setBusy(false);
    }
  }

  async function shareLink() {
    const url = `${window.location.origin}/catalogue/${slug}/${catalogueProductId}`;
    try {
      if (navigator.share) {
        await navigator.share({ title: "LoomStack fabric", url });
      } else {
        await navigator.clipboard.writeText(url);
        setMessage("Product link copied.");
      }
    } catch {
      setError("Could not share product link.");
    }
  }

  return (
    <section className="panel" style={{ marginTop: 16 }}>
      <h2>Request a quotation</h2>
      <form className="create-form" action={submitEnquiry}>
        <label>Business name<input name="business_name" required /></label>
        <label>GSTIN<input name="gstin" pattern="[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]" required /></label>
        <label>Office location<input name="office_location" required /></label>
        <label>Contact name<input name="contact_name" required /></label>
        <label>Phone<input name="phone" required /></label>
        <label>Email<input name="email" type="email" /></label>
        <label>Quantity<input name="quantity" type="number" min="0.01" step="0.01" required /></label>
        <label>Quantity basis<select name="quantity_unit"><option>METRE</option><option>TAKA</option><option>ROLL</option></select></label>
        <label>Message<textarea name="message" /></label>
        <Button label="Send enquiry" variant="primary" type="submit" isLoading={busy} />
        <Button label="Share product link" variant="secondary" onClick={shareLink} />
      </form>
      {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
    </section>
  );
}
