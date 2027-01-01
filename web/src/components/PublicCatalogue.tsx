"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import Link from "next/link";
import { FabricCatalogueTile } from "./FabricCatalogueTile";
import { FabricThemeControl } from "./FabricThemeControl";

type Row = Record<string, unknown>;

export function PublicCatalogue({ slug }: { slug: string }) {
  const [home, setHome] = useState<Row | null>(null);
  const [products, setProducts] = useState<Row[]>([]);
  const [search, setSearch] = useState("");
  const [mill, setMill] = useState("");
  const [grade, setGrade] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const refresh = useCallback(async () => {
    const params = new URLSearchParams({ limit: "100" });
    if (search) params.set("search", search);
    if (mill) params.set("mill", mill);
    if (grade) params.set("grade", grade);
    const [homeResponse, productResponse] = await Promise.all([
      fetch(`/api/loomstack/public/catalogue/${slug}`, { cache: "no-store" }),
      fetch(`/api/loomstack/public/catalogue/${slug}/products?${params}`, { cache: "no-store" }),
    ]);
    if (!homeResponse.ok) throw new Error("Catalogue is unavailable.");
    setHome(await homeResponse.json());
    if (!productResponse.ok) throw new Error("Products could not be loaded.");
    const data = await productResponse.json();
    setProducts(Array.isArray(data.items) ? data.items : []);
  }, [slug, search, mill, grade]);

  useEffect(() => { refresh().catch((cause: Error) => setError(cause.message)); }, [refresh]);

  async function submitEnquiry(form: FormData, product: Row) {
    setError(""); setMessage("");
    try {
      const response = await fetch(`/api/loomstack/public/catalogue/${slug}/enquiries`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: JSON.stringify({
          catalogue_product_id: product.catalogue_product_id,
          design_id: product.design_id,
          shade_id: product.shade_id,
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
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not submit enquiry."); }
  }

  async function shareProduct(product: Row) {
    const url = `${window.location.origin}/catalogue/${slug}/${String(product.catalogue_product_id)}`;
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

  const business = (home?.business as Row | undefined) ?? {};
  const settings = (home?.settings as Row | undefined) ?? {};
  const businessPhone = business.phone == null ? "" : String(business.phone);
  const businessEmail = business.email == null ? "" : String(business.email);
  return (
    <main className="portal-shell">
      <header className="portal-header">
        <div>
          <p className="eyebrow">DIGITAL CATALOGUE</p>
          <h1>{String(business.name ?? "LoomStack")}</h1>
          {(businessPhone || businessEmail) && (
            <p>{businessPhone} {businessEmail}</p>
          )}
        </div>
        <FabricThemeControl />
      </header>
      <section className="catalogue-hero"><h2>Discover the fabric collection.</h2><p>Select any fabric to make its colour your website theme.</p></section>
      {error && <p className="state error">{error}</p>}
      {message && <p className="state">{message}</p>}
      <div className="create-form catalogue-filters">
        <label>Search<input value={search} onChange={(event) => setSearch(event.target.value)} /></label>
        <label>Mill<input value={mill} onChange={(event) => setMill(event.target.value)} /></label>
        <label>Grade<input value={grade} onChange={(event) => setGrade(event.target.value)} /></label>
      </div>
      <section className="catalogue-grid">
        {products.map((product) => {
          const snapshot = (product.snapshot as Row) ?? {};
          const availability = product.availability as Row | null;
          const shadeNumber = snapshot.shade_number == null ? "" : String(snapshot.shade_number);
          const description = product.description == null ? "" : String(product.description);
          const canDisplayPrice = settings.display_prices === true;
          const canEnquire = settings.allow_enquiries !== false;
          return (
            <Card className="catalogue-card" key={String(product.catalogue_product_id)} padding={3}>
              <FabricCatalogueTile slug={slug} productId={String(product.catalogue_product_id)} product={product} name={String(snapshot.design_name ?? snapshot.design_number ?? "Fabric")} />
              <p className="catalogue-mill">{String(snapshot.mill_name ?? "")}</p>
              <h2>{String(snapshot.design_number ?? snapshot.design_name ?? "Fabric")}</h2>
              <p>{String(snapshot.quality_name ?? "")}{snapshot.grade ? ` · ${String(snapshot.grade)}` : ""}</p>
              {shadeNumber && <p>Shade {shadeNumber}</p>}
              {description && <p>{description}</p>}
              {availability && <span className="catalogue-availability">{String(availability.metres)} metres · {String(availability.takas)} takas · {String(availability.rolls)} rolls</span>}
              {canDisplayPrice && product.price != null && <strong>₹{String(product.price)}</strong>}
              {canEnquire ? (
                <details className="catalogue-enquiry"><summary>Request a quotation</summary><form className="create-form" action={(form) => submitEnquiry(form, product)}>
                  <label>Business name<input name="business_name" required /></label>
                  <label>GSTIN<input name="gstin" pattern="[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]" required /></label>
                  <label>Office location<input name="office_location" required /></label>
                  <label>Contact name<input name="contact_name" required /></label>
                  <label>Phone<input name="phone" required /></label>
                  <label>Email<input name="email" type="email" /></label>
                  <label>Quantity<input name="quantity" type="number" min="0.01" step="0.01" required /></label>
                  <label>Quantity basis<select name="quantity_unit"><option>METRE</option><option>TAKA</option><option>ROLL</option></select></label>
                  <label>Message<textarea name="message" /></label>
                  <Button label="Send enquiry" variant="primary" type="submit" />
                </form></details>
              ) : <p>Enquiries are currently disabled.</p>}
              <Button label="View details" variant="secondary" as={Link} href={`/catalogue/${slug}/${String(product.catalogue_product_id)}`} />
              <Button label="Share" variant="secondary" onClick={() => shareProduct(product)} />
            </Card>
          );
        })}
        {products.length === 0 && !error && <p className="state">No published products available.</p>}
      </section>
    </main>
  );
}
