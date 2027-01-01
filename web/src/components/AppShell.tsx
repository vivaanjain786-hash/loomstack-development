"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";

const navGroups = [
  {
    label: "Overview",
    items: [{ href: "/dashboard", label: "Dashboard" }],
  },
  {
    label: "Operations",
    items: [
      { href: "/procurement", label: "Procurement" },
      { href: "/inventory", label: "Inventory" },
      { href: "/sales", label: "Sales" },
      { href: "/dispatch", label: "Dispatch" },
      { href: "/ocr", label: "OCR & documents" },
    ],
  },
  {
    label: "Finance",
    items: [
      { href: "/billing", label: "Billing & GST" },
      { href: "/accounting", label: "Accounting" },
      { href: "/customers", label: "Customers" },
      { href: "/suppliers", label: "Suppliers" },
    ],
  },
  {
    label: "Showroom",
    items: [
      { href: "/catalogue", label: "Catalogue" },
      { href: "/portal", label: "Customer portal" },
    ],
  },
];

const allItems = navGroups.flatMap((g) => g.items);

export function AppShell({
  children,
  title,
}: {
  children: React.ReactNode;
  title: string;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const [cmd, setCmd] = useState("");

  function handleCommand(e: React.FormEvent) {
    e.preventDefault();
    const q = cmd.trim().toLowerCase();
    if (!q) return;
    const match = allItems.find((item) => item.label.toLowerCase().includes(q));
    if (match) {
      setCmd("");
      router.push(match.href);
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Link className="brand" href="/dashboard">
          <span className="brand-wordmark">LoomStack</span>
          <span className="brand-sub">Textile Commerce &amp; ERP</span>
        </Link>
        {navGroups.map((group) => (
          <div className="nav-group" key={group.label}>
            <p className="nav-group-label">{group.label}</p>
            <nav>
              {group.items.map((item) => (
                <Link
                  key={item.href}
                  className={pathname.startsWith(item.href) ? "nav-link active" : "nav-link"}
                  href={item.href}
                >
                  {item.label}
                </Link>
              ))}
            </nav>
          </div>
        ))}
      </aside>
      <main className="workspace">
        <header className="topbar">
          <h1>{title}</h1>
          <div className="topbar-right">
            <form onSubmit={handleCommand}>
              <input
                className="cmd-search"
                aria-label="Jump to module"
                placeholder="Jump to module…"
                value={cmd}
                onChange={(e) => setCmd(e.target.value)}
              />
            </form>
            <Link className="button secondary" href="/login">
              Switch workspace
            </Link>
          </div>
        </header>
        <div className="content">{children}</div>
      </main>
    </div>
  );
}
