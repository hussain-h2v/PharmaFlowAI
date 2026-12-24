"use client";
import { useState } from "react";
import { useAction, useApi } from "@/lib/api";
import { words } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Badge, Dialog, Field, Notice, PageHead, Table } from "@/lib/ui";

const NUMBERS: [string, string, string?][] = [
  ["min_shelf_life_days", "Shelf life needed to sell (days)", "Batches closer to expiry are never offered."],
  ["near_expiry_days", "Warn about expiry within (days)"],
  ["licence_reminder_days", "Remind about licences within (days)"],
  ["overdue_tolerance", "Overdue allowed before flagging (₹)"],
  ["approval_expiry_minutes", "Approval requests last (minutes)"],
];
const APPROVERS: [string, string][] = [
  ["approvers_clean", "Orders with no exceptions"], ["approvers_partial", "Part-filled orders"],
  ["approvers_credit", "Overdue or over the credit limit"], ["approvers_controlled", "Controlled products"],
];
const ROLES = ["owner", "operations", "finance"];

function Policy() {
  const { data, error, reload } = useApi<any>("/policy");
  const { run, busy, error: failed } = useAction();
  const [saved, setSaved] = useState(0);
  if (error) return <Notice>{error}</Notice>;
  if (!data) return <p className="quiet">Loading…</p>;
  async function save(form: FormData) {
    const body: any = { allow_self_approval_of_exceptions: form.has("self") };
    for (const [key] of NUMBERS) body[key] = Number(form.get(key));
    for (const [key] of APPROVERS) body[key] = form.getAll(key);
    const done = await run<{ version: number }>("/policy", body, "PUT");
    if (done) { setSaved(done.version); await reload(); }
  }
  return (
    <form className="panel" key={data.version} onSubmit={(e) => { e.preventDefault(); void save(new FormData(e.currentTarget)); }}>
      <h2>Approval policy, version {data.version}</h2>
      <Notice>{failed?.message}</Notice>
      {saved === data.version && <Notice tone="good">Version {saved} is in force. Orders already waiting will be checked again when someone approves them.</Notice>}
      <div className="grid2">{NUMBERS.map(([key, label, hint]) => <Field key={key} label={label} hint={hint}>{(p) => <input {...p} name={key} type="number" step={1} min={0} required defaultValue={data.rules[key]} />}</Field>)}</div>
      <h3>Who can approve</h3>
      <p className="quiet">An order with several exceptions needs someone allowed for all of them. If nobody is, the owner decides.</p>
      {APPROVERS.map(([key, label]) => (
        <div className="row" key={key} role="group" aria-label={label}><span style={{ width: 260 }}>{label}</span>
          {ROLES.map((r) => <label className="check" key={r}><input type="checkbox" name={key} value={r} defaultChecked={data.rules[key].includes(r)} />{words(r)}</label>)}
        </div>
      ))}
      <label className="check"><input type="checkbox" name="self" defaultChecked={data.rules.allow_self_approval_of_exceptions} />People may approve exceptions on orders they entered</label>
      <div><button className="primary" disabled={busy}>Publish new version</button></div>
    </form>
  );
}

function Users() {
  const { id: me } = useSession();
  const { data, error, reload } = useApi<any[]>("/users");
  const { run, busy, error: failed, clear } = useAction();
  const [adding, setAdding] = useState(false);
  const change = async (user: string, body: unknown) => { await run(`/users/${user}`, body, "PATCH"); await reload(); };
  const roles = [...ROLES, "warehouse", "admin"];
  return (
    <section className="panel">
      <div className="page-head"><h2>People</h2><button onClick={() => { clear(); setAdding(true); }}>Add person</button></div>
      {!adding && <Notice>{failed?.message}</Notice>}
      <Table label="People" rows={data} error={error} empty="No people yet." columns={[
        { head: "Name", cell: (u) => <>{u.name}<br /><small>{u.email}</small></> },
        { head: "Role", cell: (u) => (u.id === me ? words(u.role) : <select aria-label={`Role of ${u.name}`} value={u.role} disabled={busy} onChange={(e) => change(u.id, { role: e.target.value })}>{roles.map((r) => <option key={r} value={r}>{words(r)}</option>)}</select>) },
        { head: "Access", cell: (u) => (u.active ? <Badge tone="good">Active</Badge> : <Badge>Off</Badge>) },
        { head: "", cell: (u) => (u.id === me ? null : <button className="plain" disabled={busy} onClick={() => change(u.id, { active: !u.active })}>{u.active ? "Turn off access" : "Turn on access"}</button>) },
      ]} />
      {adding && (
        <Dialog title="Add person" onClose={() => setAdding(false)}>
          <form onSubmit={async (e) => { e.preventDefault(); if (await run("/users", Object.fromEntries(new FormData(e.currentTarget)))) { setAdding(false); await reload(); } }}>
            <Notice>{failed?.message}</Notice>
            <Field label="Name">{(p) => <input {...p} name="name" required />}</Field>
            <Field label="Email">{(p) => <input {...p} name="email" type="email" required />}</Field>
            <Field label="Role">{(p) => <select {...p} name="role">{roles.map((r) => <option key={r} value={r}>{words(r)}</option>)}</select>}</Field>
            <Field label="First password" hint="At least 12 characters. Give it to them in person.">{(p) => <input {...p} name="password" type="password" minLength={12} required autoComplete="new-password" />}</Field>
            <div><button className="primary" disabled={busy}>Add person</button></div>
          </form>
        </Dialog>
      )}
    </section>
  );
}

export default function Settings() {
  const { can } = useSession();
  return <><PageHead title="Settings" />{can("users:write") && <Users />}{can("policy:read") && <Policy />}</>;
}
