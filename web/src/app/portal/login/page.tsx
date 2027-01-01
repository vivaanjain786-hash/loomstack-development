"use client";

import { FormEvent, useState } from "react";
import { Button } from "@astryxdesign/core/Button";
import { useRouter } from "next/navigation";

export default function PortalLoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password, principal_type: "customer" }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error?.message ?? "Login failed");
      router.push("/portal");
      router.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Login failed");
    }
  }

  return (
    <main className="login-shell">
      <form className="login-card" onSubmit={submit}>
        <p className="eyebrow">CUSTOMER ACCOUNT</p>
        <h1>Fabric catalogue</h1>
        <label>
          Email
          <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} required />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={(event) => setPassword(event.target.value)} required />
        </label>
        {error && <p className="state error">{error}</p>}
        <Button label="Sign in" variant="primary" size="lg" width="100%" type="submit" />
      </form>
    </main>
  );
}
