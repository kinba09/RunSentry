"use client";

import { FormEvent, useState } from "react";
import { Activity, ArrowRight, ShieldCheck } from "lucide-react";

export function Login({ onLogin, error }: { onLogin: (email: string, password: string) => Promise<void>; error?: string }) {
  const [email, setEmail] = useState("admin@localhost");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    try {
      await onLogin(email, password);
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="login-shell">
      <section className="login-story">
        <div className="brand"><Activity size={22} /> RunSentry</div>
        <div>
          <p className="eyebrow">Agent reliability, made observable</p>
          <h1>See every decision.<br />Prove every improvement.</h1>
          <p className="lede">Framework-neutral traces, evaluations, and release evidence—on infrastructure you control.</p>
        </div>
        <div className="security-note"><ShieldCheck size={18} /> Telemetry stays inside your deployment.</div>
      </section>
      <section className="login-panel">
        <form onSubmit={submit} className="login-form">
          <div><p className="eyebrow">Local control plane</p><h2>Welcome back</h2><p>Sign in with the owner created by <code>make init</code>.</p></div>
          <label>Email<input autoComplete="username" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required /></label>
          <label>Password<input autoComplete="current-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={12} /></label>
          {error ? <p className="form-error" role="alert">{error}</p> : null}
          <button className="primary" disabled={pending}>{pending ? "Signing in…" : "Open RunSentry"}<ArrowRight size={17} /></button>
        </form>
      </section>
    </main>
  );
}
