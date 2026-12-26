import Link from "next/link";

export default function Home() {
  return (
    <main className="shell">
      <p className="eyebrow">TEXTILE OPERATIONS PLATFORM</p>
      <h1>LoomStack</h1>
      <p className="muted">
        Company-scoped textile operations for procurement, inventory, sales and billing.
      </p>
      <section className="grid">
        <article>
          <h2>Solo Fashion</h2>
          <p>Invoice prefix SF · Independent financial-year sequence.</p>
        </article>
        <article>
          <h2>Meghaji &amp; Co.</h2>
          <p>Invoice prefix MC · Independent financial-year sequence.</p>
        </article>
      </section>
      <p style={{ marginTop: 24 }}>
        <Link className="button" href="/login">Open operations dashboard</Link>
        {" "}
        <Link className="button secondary" href="/portal/login">Customer portal</Link>
      </p>
    </main>
  );
}
