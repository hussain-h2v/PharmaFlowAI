"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useAction, useApi } from "@/lib/api";
import { number } from "@/lib/format";
import { Field, Notice, PageHead } from "@/lib/ui";

type Line = { key: number; product_id: string; qty: string };
let nextKey = 1;
const blank = (): Line => ({ key: nextKey++, product_id: "", qty: "" });

export default function NewOrder() {
  const router = useRouter();
  const customers = useApi<any[]>("/parties?kind=customer");
  const products = useApi<any[]>("/products");
  const { run, busy, error } = useAction();
  const [customer, setCustomer] = useState("");
  const [note, setNote] = useState("");
  const [lines, setLines] = useState<Line[]>([blank()]);
  const update = (key: number, change: Partial<Line>) => setLines(lines.map((l) => (l.key === key ? { ...l, ...change } : l)));
  const problems = new Map((error?.details.problems ?? []).map((p: any) => [p.field, p.reason]));

  async function submit() {
    const made = await run<{ id: string }>("/orders", {
      customer_id: customer, note, lines: lines.map((l) => ({ product_id: l.product_id, qty: Number(l.qty) })),
    });
    if (made) router.push(`/orders/${made.id}`);
  }
  return (
    <>
      <PageHead title="New order" />
      <form className="panel" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <Notice>{error?.message || customers.error || products.error}</Notice>
        <Field label="Customer">{(p) => (
          <select {...p} required value={customer} onChange={(e) => setCustomer(e.target.value)}>
            <option value="">Choose a customer</option>
            {customers.data?.map((c) => <option key={c.id} value={c.id}>{c.code}, {c.name}</option>)}
          </select>
        )}</Field>
        {lines.map((line, i) => {
          const product = products.data?.find((p) => p.id === line.product_id);
          return (
            <div key={line.key}>
              <div className="lines-edit">
                <Field label={`Product ${i + 1}`}>{(p) => (
                  <select {...p} required value={line.product_id} onChange={(e) => update(line.key, { product_id: e.target.value })}>
                    <option value="">Choose a product</option>
                    {products.data?.filter((x) => x.active).map((x) => <option key={x.id} value={x.id}>{x.sku}, {x.name} {x.strength}</option>)}
                  </select>
                )}</Field>
                <Field label="Quantity">{(p) => <input {...p} type="number" min={1} step={1} required value={line.qty} onChange={(e) => update(line.key, { qty: e.target.value })} />}</Field>
                {lines.length > 1 && <button type="button" onClick={() => setLines(lines.filter((l) => l.key !== line.key))}>Remove</button>}
              </div>
              {problems.has(`lines.${i}`) ? <small style={{ color: "var(--bad)" }}>{problems.get(`lines.${i}`) as string}</small>
                : product && <small>{number(product.sellable)} {product.unit}s can be sold now.</small>}
            </div>
          );
        })}
        <div><button type="button" onClick={() => setLines([...lines, blank()])}>Add product</button></div>
        <Field label="Note (optional)" hint="Shown to the approver as written. The agents do not read it.">{(p) => <textarea {...p} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />}</Field>
        <div><button className="primary" disabled={busy}>{busy ? "Submitting…" : "Submit for checking"}</button></div>
      </form>
    </>
  );
}
