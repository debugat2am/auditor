import { useEffect, useRef, useState } from "react";
import { RotateCcw, SlidersHorizontal, X } from "lucide-react";

const defaults = {
  theme: "Light",
  density: "Standard",
  large: false,
  contrast: false,
  motion: false,
  focus: false,
};
const storageKey = "auditor.display.v1";
const toggles = [
  ["large", "Large text", "Increase text size across the workspace"],
  ["contrast", "High contrast", "Strengthen text and control borders"],
  ["motion", "Reduce motion", "Turn off transitions and animation"],
  ["focus", "Focus mode", "Hide navigation until you need it"],
] as const;

function readPreferences() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) ?? "{}");
    return {
      ...defaults,
      ...saved,
      motion: saved.motion ?? matchMedia("(prefers-reduced-motion: reduce)").matches,
    } as typeof defaults;
  } catch {
    return defaults;
  }
}

export function ContextPanel() {
  const panel = useRef<HTMLDialogElement>(null);
  const [prefs, setPrefs] = useState(readPreferences);

  useEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = prefs.theme;
    root.dataset.density = prefs.density;
    for (const [key] of toggles) root.classList.toggle(key, prefs[key]);
    try {
      localStorage.setItem(storageKey, JSON.stringify(prefs));
    } catch {
      // The current tab still supports adjustments when browser storage is disabled.
    }
  }, [prefs]);

  return (
    <>
      <button className="btn context-trigger" aria-haspopup="dialog" onClick={() => panel.current?.showModal()}>
        <SlidersHorizontal size={16} /> Context
      </button>
      <dialog ref={panel} className="context-panel" aria-labelledby="context-title"
        onClick={(event) => {
          if (event.target === event.currentTarget && event.clientX < event.currentTarget.getBoundingClientRect().left)
            panel.current?.close();
        }}>
        <div className="card-header">
          <h2 id="context-title">Context</h2>
          <button className="btn" aria-label="Close context" onClick={() => panel.current?.close()}><X size={18} /></button>
        </div>
        {(["theme", "density"] as const).map((key) => (
          <fieldset key={key}>
            <legend>{key === "theme" ? "Appearance" : "Density"}</legend>
            <div className="segments">
              {(key === "theme" ? ["Light", "Dark"] : ["Compact", "Standard", "Spacious"]).map((value) => (
                <button key={value} aria-pressed={prefs[key] === value}
                  onClick={() => setPrefs({ ...prefs, [key]: value })}>{value}</button>
              ))}
            </div>
          </fieldset>
        ))}
        <fieldset>
          <legend>Accessibility</legend>
          {toggles.map(([key, label, hint]) => (
            <label className="preference" key={key}>
              <span><strong>{label}</strong><small>{hint}</small></span>
              <input type="checkbox" role="switch" checked={prefs[key]}
                onChange={(event) => setPrefs({ ...prefs, [key]: event.target.checked })} />
            </label>
          ))}
        </fieldset>
        <div className="context-footer">
          <button className="btn" onClick={() => setPrefs(defaults)}><RotateCcw size={15} /> Reset</button>
          <button className="btn btn-primary" onClick={() => panel.current?.close()}>Done</button>
        </div>
      </dialog>
    </>
  );
}
