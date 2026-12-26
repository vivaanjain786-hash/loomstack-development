"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, unknown>;

export function CatalogueAdminWorkflow() {
  const [settings, setSettings] = useState<Row | null>(null);
  const [products, setProducts] = useState<Row[]>([]);
  const [enquiries, setEnquiries] = useState<Row[]>([]);
  const [designs, setDesigns] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    const [setting, productRows, enquiryRows, designRows] = await Promise.all([
      apiFetch<Row>("catalogue/settings"),
      apiFetch<Row[]>("catalogue/products"),
      apiFetch<Row[]>("catalogue/enquiries"),
      apiFetch<Row[]>("catalogue/designs"),
    ]);
    setSettings(setting);
    setProducts(productRows);
    setEnquiries(enquiryRows);
    setDesigns(designRows);
  }

  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, []);

  async function saveSettings(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch("catalogue/settings", {
        method: "PATCH",
        body: JSON.stringify({
          slug: String(form.get("slug")),
          business_name: String(form.get("business_name")),
          contact_phone: String(form.get("contact_phone")),
          contact_email: String(form.get("contact_email")),
          display_prices: form.has("display_prices"),
          display_stock: form.has("display_stock"),
          display_availability: form.has("display_availability"),
          allow_enquiries: form.has("allow_enquiries"),
          allow_customer_accounts: form.has("allow_customer_accounts"),
        }),
      });
      setMessage("Catalogue settings saved.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not save settings."); }
    finally { setBusy(false); }
  }

  async function publish(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch("catalogue/products/publish", {
        method: "POST",
        body: JSON.stringify({
          design_id: String(form.get("design_id")),
          description: String(form.get("description")),
          search_tags: String(form.get("search_tags")).split(",").map((value) => value.trim()).filter(Boolean),
          featured: form.has("featured"),
          display_price: form.has("display_price"),
          display_stock: form.has("display_stock"),
          wholesale_price: form.get("wholesale_price") ? Number(form.get("wholesale_price")) : null,
        }),
      });
      setMessage("Product published.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not publish product."); }
    finally { setBusy(false); }
  }

  async function bulkUnpublish() {
    const selected = window.prompt("Catalogue product UUID(s), comma-separated");
    if (!selected) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch("catalogue/products/bulk-unpublish", {
        method: "POST",
        body: JSON.stringify({
          catalogue_product_ids: selected.split(",").map((value) => value.trim()).filter(Boolean),
        }),
      });
      setMessage("Selected products unpublished.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not unpublish products."); }
    finally { setBusy(false); }
  }

  async function updateEnquiry(enquiryId: string, status: string) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`catalogue/enquiries/${enquiryId}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      setMessage("Enquiry updated.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not update enquiry."); }
    finally { setBusy(false); }
  }

  async function addNote(enquiryId: string) {
    const note = window.prompt("Internal enquiry note");
    if (!note?.trim()) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`catalogue/enquiries/${enquiryId}/notes`, {
        method: "POST",
        body: JSON.stringify({ note: note.trim() }),
      });
      setMessage("Internal note added.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not add note."); }
    finally { setBusy(false); }
  }

  async function createQuotation(enquiryId: string) {
    setBusy(true); setError(""); setMessage("");
    try {
      await apiFetch(`catalogue/enquiries/${enquiryId}/quotation`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      setMessage("Quotation created.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not create quotation."); }
    finally { setBusy(false); }
  }

  async function convert(enquiryId: string) {
    const rate = window.prompt("Confirmed rate per metre", "0");
    if (rate === null) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await apiFetch<Row>(`catalogue/enquiries/${enquiryId}/convert`, {
        method: "POST",
        body: JSON.stringify({ rate: Number(rate), rate_unit: "PER_METRE" }),
      });
      setMessage(`Draft sales order ${String(result.sales_order_id)} created.`);
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not convert enquiry."); }
    finally { setBusy(false); }
  }

  async function uploadImage(form: FormData) {
    setBusy(true); setError(""); setMessage("");
    try {
      const file = form.get("image") as File | null;
      const productId = String(form.get("product_id"));
      if (!file || !productId) throw new Error("Product and image are required.");
      if (file.size > 25 * 1024 * 1024) throw new Error("Image exceeds 25 MiB.");
      const bytes = await file.arrayBuffer();
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const checksum = Array.from(new Uint8Array(digest))
        .map((value) => value.toString(16).padStart(2, "0"))
        .join("");
      const mimeType = file.type;
      if (!["image/jpeg", "image/png", "image/webp"].includes(mimeType)) {
        throw new Error("Only JPEG, PNG and WebP images are supported.");
      }
      const grant = await apiFetch<Row>("documents/upload-url", {
        method: "POST",
        body: JSON.stringify({
          mime_type: mimeType,
          checksum_sha256: checksum,
          byte_size: file.size,
          original_filename: file.name,
        }),
        headers: { "Idempotency-Key": crypto.randomUUID() },
      });
      const uploadResponse = await fetch(String(grant.upload_url), {
        method: "PUT",
        headers: grant.headers as HeadersInit,
        body: file,
      });
      if (!uploadResponse.ok) throw new Error("Image upload failed.");
      const confirmed = await apiFetch<Row>("documents/confirm-upload", {
        method: "POST",
        body: JSON.stringify({
          storage_key: grant.storage_key,
          checksum_sha256: checksum,
          mime_type: mimeType,
          original_filename: file.name,
        }),
        headers: { "Idempotency-Key": crypto.randomUUID() },
      });
      await apiFetch(`catalogue/products/${productId}/images`, {
        method: "POST",
        body: JSON.stringify({
          document_id: confirmed.document_id,
          sort_order: Number(form.get("sort_order") || 0),
          cover: form.has("cover"),
        }),
      });
      setMessage("Product image uploaded and attached.");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not upload image."); }
    finally { setBusy(false); }
  }

  return (
    <div className="workflow-grid">
      <section className="panel">
        <h2>Catalogue settings</h2>
        <form className="create-form" action={saveSettings}>
          <label>Catalogue slug<input name="slug" defaultValue={String(settings?.slug ?? "")} required /></label>
          <label>Business name<input name="business_name" defaultValue={String(settings?.business_name ?? "")} required /></label>
          <label>Phone<input name="contact_phone" defaultValue={String(settings?.contact_phone ?? "")} /></label>
          <label>Email<input name="contact_email" type="email" defaultValue={String(settings?.contact_email ?? "")} /></label>
          <label><input type="checkbox" name="display_prices" defaultChecked={Boolean(settings?.display_prices)} /> Display prices</label>
          <label><input type="checkbox" name="display_stock" defaultChecked={settings?.display_stock !== false} /> Display stock</label>
          <label><input type="checkbox" name="display_availability" defaultChecked={settings?.display_availability !== false} /> Display availability</label>
          <label><input type="checkbox" name="allow_enquiries" defaultChecked={settings?.allow_enquiries !== false} /> Allow enquiries</label>
          <label><input type="checkbox" name="allow_customer_accounts" defaultChecked={settings?.allow_customer_accounts !== false} /> Allow customer accounts</label>
          <button className="button" disabled={busy}>Save settings</button>
        </form>
      </section>
      <section className="panel">
        <h2>Publish canonical fabric</h2>
        <form className="create-form" action={publish}>
          <label>Fabric<select name="design_id" required defaultValue=""><option value="">Select fabric</option>{designs.map((row) => <option key={String(row.design_id)} value={String(row.design_id)}>{String(row.mill_name)} · {String(row.design_number)} · {String(row.quality_name)}</option>)}</select></label>
          <label>Description<textarea name="description" /></label>
          <label>Search tags<input name="search_tags" placeholder="cotton, shirting" /></label>
          <label>Wholesale price<input name="wholesale_price" type="number" min="0" step="0.01" /></label>
          <label><input type="checkbox" name="featured" /> Featured</label>
          <label><input type="checkbox" name="display_price" /> Display this price</label>
          <label><input type="checkbox" name="display_stock" defaultChecked /> Display stock</label>
          <button className="button" disabled={busy}>Publish product</button>
        </form>
        <button className="button secondary" disabled={busy} onClick={bulkUnpublish}>Bulk unpublish</button>
      </section>
      <section className="panel">
        <h2>Published catalogue products</h2>
        <ul>{products.map((row) => {
          const snapshot = row.published_snapshot as Row | undefined;
          return (
            <li key={String(row.catalogue_product_id)}>
              <b>{String(snapshot?.design_number ?? row.design_id)}</b> · {String(row.status)}
              {row.status === "PUBLISHED" && (
                <button className="button secondary" disabled={busy} onClick={async () => {
                  setBusy(true); setError(""); setMessage("");
                  try {
                    await apiFetch("catalogue/products/bulk-unpublish", {
                      method: "POST",
                      body: JSON.stringify({ catalogue_product_ids: [String(row.catalogue_product_id)] }),
                    });
                    setMessage("Product unpublished.");
                    await refresh();
                  } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not unpublish."); }
                  finally { setBusy(false); }
                }}>Unpublish</button>
              )}
            </li>
          );
        })}</ul>
      </section>
      <section className="panel">
        <h2>Product photographs</h2>
        <form className="create-form" action={uploadImage}>
          <label>Catalogue product ID<input name="product_id" required /></label>
          <label>Image<input name="image" type="file" accept="image/jpeg,image/png,image/webp" required /></label>
          <label>Sort order<input name="sort_order" type="number" min="0" defaultValue="0" /></label>
          <label><input type="checkbox" name="cover" /> Cover photograph</label>
          <button className="button" disabled={busy}>Upload photograph</button>
        </form>
      </section>
      <section className="panel">
        <h2>Enquiry inbox</h2>
        <ul>{enquiries.map((row) => (
          <li key={String(row.catalogue_enquiry_id)}>
            <b>{String(row.business_name)}</b> · {String(row.status)} · {String(row.quantity)} {String(row.quantity_unit)}
            <div>
              <button className="button secondary" disabled={busy} onClick={() => updateEnquiry(String(row.catalogue_enquiry_id), "CONTACTED")}>Contacted</button>
              <button className="button secondary" disabled={busy} onClick={() => addNote(String(row.catalogue_enquiry_id))}>Add note</button>
              <button className="button secondary" disabled={busy} onClick={() => createQuotation(String(row.catalogue_enquiry_id))}>Create quotation</button>
              {row.status !== "CONVERTED" && <button className="button" disabled={busy} onClick={() => convert(String(row.catalogue_enquiry_id))}>Convert to draft sales order</button>}
            </div>
          </li>
        ))}</ul>
      </section>
      {(error || message) && <p className={error ? "state error" : "state"}>{error || message}</p>}
    </div>
  );
}
