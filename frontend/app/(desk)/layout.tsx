"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense, type ReactNode } from "react";
import { api, useApi } from "@/lib/api";
import { words } from "@/lib/format";
import { SessionContext, type Session } from "@/lib/session";
import { Notice } from "@/lib/ui";

const LINKS: [string, string, string[]][] = [
  ["/", "Today", ["alerts:read"]],
  ["/approvals", "Approvals", ["orders:read"]],
  ["/orders", "Orders", ["orders:read"]],
  ["/fulfilment", "Picking", ["fulfil:read"]],
  ["/stock", "Stock", ["inventory:read"]],
  ["/customers", "Customers", ["parties:read"]],
  ["/receivables", "Receivables", ["receivables:read"]],
  ["/alerts", "Alerts", ["alerts:read"]],
  ["/imports", "Import", ["imports:write"]],
  ["/audit", "Audit trail", ["audit:read"]],
  ["/settings", "Settings", ["users:write", "policy:read"]],
];

export default function DeskLayout({ children }: { children: ReactNode }) {
  const { data: session, error } = useApi<Session>("/me");
  const path = usePathname();
  if (error) return <main><Notice>{error}</Notice></main>;
  if (!session) return <main><p className="quiet">Loading…</p></main>;
  const links = LINKS.filter(([, , needs]) => needs.some((n) => session.permissions.includes(n)));
  const allowed = links.some(([href]) => (href === "/" ? path === "/" : path.startsWith(href)));
  return (
    <SessionContext.Provider value={session}>
      <div className="shell">
        <div className="side">
          <div className="brand">PharmaFlow<small>{session.tenant.name}</small></div>
          <nav aria-label="Main">
            {links.map(([href, label]) => (
              <Link key={href} href={href} aria-current={(href === "/" ? path === "/" : path.startsWith(href)) ? "page" : undefined}>{label}</Link>
            ))}
          </nav>
          <div className="who">
            <div>{session.name}<br />{words(session.role)}</div>
            <button onClick={async () => { await api("/logout", { body: {} }); window.location.assign("/login"); }}>Sign out</button>
          </div>
        </div>
        <main>
          <Suspense>
            {allowed ? children : <p className="empty">Your role does not include this page. Start from <Link href={links[0]?.[0] ?? "/login"}>{links[0]?.[1] ?? "sign in"}</Link>.</p>}
          </Suspense>
        </main>
      </div>
    </SessionContext.Provider>
  );
}
