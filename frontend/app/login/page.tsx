"use client";
import { useState } from "react";
import { api } from "@/lib/api";
import { Field, Notice } from "@/lib/ui";

export default function Login() {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(form: FormData) {
    setBusy(true);
    setError("");
    try {
      await api("/login", { body: Object.fromEntries(form) });
      window.location.assign("/");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <div className="login">
      <form className="panel" onSubmit={(e) => { e.preventDefault(); void submit(new FormData(e.currentTarget)); }}>
        <h1>Sign in to PharmaFlow</h1>
        <Notice>{error}</Notice>
        <Field label="Workspace" hint="The short name your administrator gave you.">{(p) => <input {...p} name="workspace" required autoCapitalize="none" autoComplete="organization" />}</Field>
        <Field label="Email">{(p) => <input {...p} name="email" type="email" required autoComplete="username" />}</Field>
        <Field label="Password">{(p) => <input {...p} name="password" type="password" required autoComplete="current-password" />}</Field>
        <button className="primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </div>
  );
}
