import { useEffect, useRef, useState } from "react";
import { RotateCcw, SlidersHorizontal, X } from "lucide-react";

const defaults = {
  theme: "Light",
  density: "Standard",
  size: 100,
  focus: false,
};
const storageKey = "auditor.display.v1";
function readPreferences() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) ?? "{}");
    return {
      ...defaults,
      theme: saved.theme === "Dark" ? "Dark" : "Light",
      density: ["Compact", "Standard", "Spacious"].includes(saved.density) ? saved.density : defaults.density,
      focus: saved.focus === true,
      size: [80, 90, 100, 110, 120, 130, 140, 150].includes(saved.size) ? saved.size : saved.large ? 120 : 100,
    } as typeof defaults;
  } catch {
    return defaults;
  }
}

export function DisplayPanel() {
  const panel = useRef<HTMLDialogElement>(null);
  const [prefs, setPrefs] = useState(readPreferences);

  useEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = prefs.theme;
    root.dataset.density = prefs.density;
    root.classList.toggle("focus", prefs.focus);
    root.style.fontSize = prefs.size + "%";
    try {
      localStorage.setItem(storageKey, JSON.stringify(prefs));
    } catch {
      // The current tab still supports adjustments when browser storage is disabled.
    }
  }, [prefs]);

  return (
    <>
      <button className="btn display-trigger" aria-haspopup="dialog" onClick={() => panel.current?.showModal()}>
        <SlidersHorizontal size={16} /> Display
      </button>
      <dialog ref={panel} className="display-panel" aria-labelledby="display-title"
        onClick={(event) => {
          if (event.target === event.currentTarget && event.clientX < event.currentTarget.getBoundingClientRect().left)
            panel.current?.close();
        }}>
        <div className="card-header">
          <h2 id="display-title">Display</h2>
          <button className="btn" aria-label="Close display" onClick={() => panel.current?.close()}><X size={18} /></button>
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
        <div className="preference">
          <strong id="text-label">Text size</strong>
          <div className="stepper" role="group" aria-labelledby="text-label">
            <button className="btn" aria-label="Decrease text size" disabled={prefs.size <= 80}
              onClick={() => setPrefs({ ...prefs, size: prefs.size - 10 })}>−</button>
            <output aria-live="polite">{prefs.size}%</output>
            <button className="btn" aria-label="Increase text size" disabled={prefs.size >= 150}
              onClick={() => setPrefs({ ...prefs, size: prefs.size + 10 })}>+</button>
          </div>
        </div>
        <label className="preference">
          <span><strong>Focus mode</strong><small>Hide navigation until you need it</small></span>
          <input type="checkbox" role="switch" checked={prefs.focus}
            onChange={(event) => setPrefs({ ...prefs, focus: event.target.checked })} />
        </label>
        <div className="display-footer">
          <button className="btn" onClick={() => setPrefs(defaults)}><RotateCcw size={15} /> Reset</button>
          <button className="btn btn-primary" onClick={() => panel.current?.close()}>Done</button>
        </div>
      </dialog>
    </>
  );
}
