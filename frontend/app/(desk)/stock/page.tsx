"use client";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useAction, useApi } from "@/lib/api";
import { date, money, number, time, words } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Badge, Dialog, Field, Notice, PageHead, Table } from "@/lib/ui";

type Open = { kind: "receive" } | { kind: "product"; row?: any } | { kind: "adjust" | "status" | "history"; row: any };

export default function Stock() {
  const { can } = useSession();
  const [find, setFind] = useState(useSearchParams().get("find") ?? "");
  const products = useApi<any[]>("/products");
  const batches = useApi<any[]>("/batches");
  const [open, setOpen] = useState<Open | null>(null);
  const { run, busy, error, clear } = useAction();
  const history = useApi<any[]>(open?.kind === "history" ? `/batches/${open.row.id}/movements` : null);
  const show = (next: Open) => { clear(); setOpen(next); };
  const match = (...values: string[]) => values.some((v) => v.toLowerCase().includes(find.trim().toLowerCase()));
  const save = async (path: string, body: unknown, method = "POST") => {
    if (await run(path, body, method)) { setOpen(null); await Promise.all([products.reload(), batches.reload()]); }
  };
  const shownBatches = batches.data?.filter((b) => match(b.sku, b.name, b.batch_no));
  const skus = new Set(shownBatches?.map((b) => b.sku));
  return (
    <>
      <PageHead title="Stock">
        <a className="button" href="/api/exports/stock.csv">Export CSV</a>
        {can("products:write") && <button onClick={() => show({ kind: "product" })}>Add product</button>}
        {can("inventory:write") && <button className="primary" onClick={() => show({ kind: "receive" })}>Receive stock</button>}
      </PageHead>
      <div className="filters"><Field label="Find a product or batch">{(p) => <input {...p} type="search" value={find} onChange={(e) => setFind(e.target.value)} />}</Field></div>
      <Table label="Products" rows={products.data?.filter((p) => match(p.sku, p.name) || skus.has(p.sku))} error={products.error} empty={find ? "No product matches." : "No products yet. Add one or import a CSV."} columns={[
        { head: "SKU", cell: (p) => <span className="code">{p.sku}</span> },
        { head: "Product", cell: (p) => <>{p.name} {p.strength} {p.controlled && <Badge tone="warn">Controlled</Badge>} {!p.active && <Badge>Not sold</Badge>}</> },
        { head: "On hand", num: true, cell: (p) => number(p.on_hand) },
        { head: "Reserved", num: true, cell: (p) => number(p.reserved) },
        { head: "Available", num: true, cell: (p) => number(p.available) },
        { head: "Can be sold", num: true, cell: (p) => (Number(p.sellable) < p.reorder_level ? <Badge tone="warn">{number(p.sellable)}, low</Badge> : number(p.sellable)) },
        ...(can("orders:read") ? [{ head: "Price", num: true, cell: (p: any) => money(p.unit_price) }] : []),
        ...(can("products:write") ? [{ head: "", cell: (p: any) => <button className="plain" onClick={() => show({ kind: "product", row: p })}>Edit</button> }] : []),
      ]} />
      <h2>Batches</h2>
      <Table label="Batches" rows={shownBatches} error={batches.error} empty={find ? "No batch matches." : "No batches yet. Receive stock to add one."} columns={[
        { head: "Batch", cell: (b) => <span className="code">{b.batch_no}</span> },
        { head: "Product", cell: (b) => <><span className="code">{b.sku}</span> {b.name}</> },
        { head: "Expires", cell: (b) => date(b.expiry) },
        { head: "Status", cell: (b) => (b.status === "active" ? "Active" : <Badge tone="bad">Quarantined</Badge>) },
        { head: "On hand", num: true, cell: (b) => number(b.on_hand) },
        { head: "Reserved", num: true, cell: (b) => number(b.reserved) },
        { head: "Available", num: true, cell: (b) => number(b.available) },
        { head: "", cell: (b) => <span className="row">
          <button className="plain" onClick={() => show({ kind: "history", row: b })}>History</button>
          {can("inventory:write") && <><button className="plain" onClick={() => show({ kind: "adjust", row: b })}>Adjust</button>
            <button className="plain" onClick={() => show({ kind: "status", row: b })}>{b.status === "active" ? "Quarantine" : "Release"}</button></>}
        </span> },
      ]} />
      {open?.kind === "receive" && (
        <Dialog title="Receive stock" onClose={() => setOpen(null)}>
          <form onSubmit={(e) => { e.preventDefault(); const f: any = Object.fromEntries(new FormData(e.currentTarget)); void save("/stock/receipts", { ...f, qty: Number(f.qty) }); }}>
            <Notice>{error?.message}</Notice>
            <Field label="Product">{(p) => <select {...p} name="product_id" required><option value="">Choose a product</option>{products.data?.map((x) => <option key={x.id} value={x.id}>{x.sku}, {x.name} {x.strength}</option>)}</select>}</Field>
            <div className="grid2">
              <Field label="Batch number">{(p) => <input {...p} name="batch_no" required pattern="[A-Za-z0-9][A-Za-z0-9._\/\-]{0,39}" title="Letters, digits and . _ / - only" />}</Field>
              <Field label="Expiry date">{(p) => <input {...p} name="expiry" type="date" required />}</Field>
            </div>
            <Field label="Quantity">{(p) => <input {...p} name="qty" type="number" min={1} step={1} required />}</Field>
            <Field label="Reason or reference">{(p) => <input {...p} name="reason" required minLength={3} placeholder="Supplier invoice 1182" />}</Field>
            <div><button className="primary" disabled={busy}>Add to stock</button></div>
          </form>
        </Dialog>
      )}
      {open?.kind === "adjust" && (
        <Dialog title={`Adjust ${open.row.batch_no}`} onClose={() => setOpen(null)}>
          <form onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); void save(`/batches/${open.row.id}/adjustments`, { qty: Number(f.get("counted")) - open.row.on_hand, reason: f.get("reason") }); }}>
            <Notice>{error?.message}</Notice>
            <Field label="Units you counted" hint={`PharmaFlow has ${number(open.row.on_hand)}, of which ${number(open.row.reserved)} are reserved.`}>{(p) => <input {...p} name="counted" type="number" min={0} step={1} required defaultValue={open.row.on_hand} />}</Field>
            <Field label="Reason">{(p) => <input {...p} name="reason" required minLength={3} placeholder="Damaged in store" />}</Field>
            <div><button className="primary" disabled={busy}>Save count</button></div>
          </form>
        </Dialog>
      )}
      {open?.kind === "status" && (
        <Dialog title={`${open.row.status === "active" ? "Quarantine" : "Release"} ${open.row.batch_no}`} onClose={() => setOpen(null)}>
          <form onSubmit={(e) => { e.preventDefault(); void save(`/batches/${open.row.id}/status`, { status: open.row.status === "active" ? "quarantined" : "active", reason: new FormData(e.currentTarget).get("reason") }, "PUT"); }}>
            <Notice>{error?.message}</Notice>
            {open.row.status === "active" && open.row.reserved > 0 && <Notice tone="warn">{number(open.row.reserved)} units are reserved for approved orders. Those orders cannot be dispatched while the batch is quarantined.</Notice>}
            <Field label="Reason">{(p) => <input {...p} name="reason" required minLength={3} />}</Field>
            <div><button className="primary" disabled={busy}>{open.row.status === "active" ? "Quarantine batch" : "Release batch"}</button></div>
          </form>
        </Dialog>
      )}
      {open?.kind === "history" && (
        <Dialog title={`${open.row.batch_no} movements`} onClose={() => setOpen(null)}>
          <Table label="Movements" rows={history.data} error={history.error} empty="No movements." columns={[
            { head: "When", cell: (m) => time(m.created_at) },
            { head: "Change", num: true, cell: (m) => (m.qty > 0 ? `+${number(m.qty)}` : number(m.qty)) },
            { head: "Reason", cell: (m) => <>{m.reason}<br /><small>{words(m.kind)}, {m.actor}</small></> },
          ]} />
        </Dialog>
      )}
      {open?.kind === "product" && (
        <Dialog title={open.row ? `Edit ${open.row.sku}` : "Add product"} onClose={() => setOpen(null)}>
          <form onSubmit={(e) => {
            e.preventDefault();
            const f: any = Object.fromEntries(new FormData(e.currentTarget));
            void save(open.row ? `/products/${open.row.id}` : "/products", { ...f, sku: open.row?.sku ?? f.sku, reorder_level: Number(f.reorder_level), controlled: "controlled" in f, active: "active" in f }, open.row ? "PUT" : "POST");
          }}>
            <Notice>{error?.message}</Notice>
            <div className="grid2">
              <Field label="SKU">{(p) => <input {...p} name="sku" required disabled={!!open.row} defaultValue={open.row?.sku} pattern="[A-Za-z0-9][A-Za-z0-9._\/\-]{0,39}" title="Letters, digits and . _ / - only" />}</Field>
              <Field label="Name">{(p) => <input {...p} name="name" required defaultValue={open.row?.name} />}</Field>
              <Field label="Formulation">{(p) => <input {...p} name="formulation" defaultValue={open.row?.formulation} />}</Field>
              <Field label="Strength">{(p) => <input {...p} name="strength" defaultValue={open.row?.strength} />}</Field>
              <Field label="Unit">{(p) => <input {...p} name="unit" required defaultValue={open.row?.unit ?? "strip"} />}</Field>
              <Field label="HSN code">{(p) => <input {...p} name="hsn" defaultValue={open.row?.hsn} />}</Field>
              <Field label="Price before GST (₹)">{(p) => <input {...p} name="unit_price" type="number" min={0} step="0.01" required defaultValue={open.row?.unit_price} />}</Field>
              <Field label="GST %">{(p) => <input {...p} name="gst_rate" type="number" min={0} max={100} step="0.01" required defaultValue={open.row?.gst_rate} />}</Field>
              <Field label="Reorder level">{(p) => <input {...p} name="reorder_level" type="number" min={0} step={1} required defaultValue={open.row?.reorder_level ?? 0} />}</Field>
            </div>
            <label className="check"><input type="checkbox" name="controlled" defaultChecked={open.row?.controlled} />Controlled product, needs the owner's approval</label>
            <label className="check"><input type="checkbox" name="active" defaultChecked={open.row?.active ?? true} />Sold at the moment</label>
            <div><button className="primary" disabled={busy}>Save product</button></div>
          </form>
        </Dialog>
      )}
    </>
  );
}
