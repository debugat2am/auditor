import { useState, type ReactNode } from "react";
import { ShieldAlert } from "lucide-react";

/** One dismissible disclaimer strip per page (dismissal remembered for the session). */
export function DisclaimerStrip({ id, children }: { id: string; children: ReactNode }) {
  const key = `auditor.strip.${id}`;
  const [hidden, setHidden] = useState<boolean>(() => sessionStorage.getItem(key) === "1");
  if (hidden) return null;
  return (
    <div className="strip" role="note">
      <span>
        <ShieldAlert size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />
        {children}
      </span>
      <button
        type="button"
        aria-label="Dismiss notice"
        onClick={() => {
          sessionStorage.setItem(key, "1");
          setHidden(true);
        }}
      >
        Dismiss
      </button>
    </div>
  );
}
