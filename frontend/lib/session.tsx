"use client";
import { createContext, useContext } from "react";

export type Session = { id: string; name: string; role: string; permissions: string[]; tenant: { name: string } };
export const SessionContext = createContext<Session | null>(null);

export function useSession() {
  const session = useContext(SessionContext)!;
  return { ...session, can: (permission: string) => session.permissions.includes(permission) };
}
