import type { Metadata } from "next";
import type { ReactNode } from "react";
import "@fontsource-variable/inter-tight";
import "@fontsource/ibm-plex-mono/400.css";
import "./globals.css";

export const metadata: Metadata = { title: "PharmaFlow", description: "Order approval for pharmaceutical distributors" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="en-IN"><body>{children}</body></html>;
}
