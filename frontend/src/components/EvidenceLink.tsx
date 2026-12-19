import { createContext, useContext } from "react";

export const InspectField = createContext<((id: string) => void) | null>(null);

export function EvidenceLink({ id }: { id: unknown }) {
  const inspect = useContext(InspectField);
  if (!inspect || typeof id !== "string" || !id) return null;
  return <button type="button" className="btn btn-sm evidence-link" onClick={() => inspect(id)}>Inspect evidence</button>;
}
