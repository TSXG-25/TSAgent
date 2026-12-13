import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { t, useLang } from "./i18n";
import { SCENES, type SceneDef } from "./scenes";
import { Icon, type IconName } from "./ui";
import PlanetBadge from "./PlanetBadge";

interface Entry {
  label: string;
  icon?: IconName;
  scene?: SceneDef;
  shortcut?: string;
  run: () => void;
}

export default function Launcher({ close, open }: {
  close: () => void;
  open: (action: "task" | "settings") => void;
}) {
  const navigate = useNavigate();
  const zh = useLang() === "zh";
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const go = (path: string) => { close(); navigate(path); };
  const entries: Entry[] = [
    { label: t("app.new-task"), icon: "plus", shortcut: "⌘N", run: () => open("task") },
    { label: t("ps.starmap"), icon: "orbit", run: () => go("/") },
    { label: t("app.settings"), icon: "settings", run: () => open("settings") },
    ...SCENES.map(scene => ({
      label: scene.workspace, scene, shortcut: "⌘" + Number(scene.num), run: () => go("/w/" + scene.id),
    })),
  ];
  const matches = entries.filter(({ label, scene }) =>
    [label, scene?.name, scene?.nameZh, scene?.desc, scene?.descZh, scene?.mvp]
      .join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const active = matches[index];
  useEffect(() => {
    list.current?.children[index]?.scrollIntoView({ block: "nearest" });
  }, [index, query]);

  return <div className="modal-backdrop launcher-shade" onMouseDown={close}>
    <section role="dialog" aria-modal="true" aria-label={t("nav.launch")} className="launcher"
      onMouseDown={e => e.stopPropagation()}>
      <div className="launcher-query">
        <Icon name="search" size={19} />
        <input autoFocus role="combobox" aria-expanded="true" aria-controls="destinations" aria-label={t("nav.launch")}
          aria-activedescendant={active ? "entry-" + index : undefined} placeholder={t("nav.launch")}
          value={query} onChange={e => { setQuery(e.target.value); setIndex(0); }}
          onKeyDown={e => {
            if (e.nativeEvent.isComposing || !active) return;
            if (e.key === "Enter") {
              // Focus returns to the trigger on close. Do not activate it again.
              e.preventDefault();
              active.run();
            } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              setIndex((index + (e.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length);
            }
          }} />
        <button type="button" aria-label={t("settings.close")} onClick={close}>Esc</button>
      </div>
      <div className="launcher-content">
        <div ref={list} role="listbox" id="destinations" aria-label={t("nav.launch")}>
          {matches.map(({ scene, label, icon, shortcut, run }, i) =>
            <div role="option" aria-selected={i === index} id={"entry-" + i} key={label}
              onMouseMove={e => { if (e.movementX || e.movementY) setIndex(i); }} onMouseDown={e => e.preventDefault()} onClick={run}>
              {scene ? <PlanetBadge scene={scene} /> : icon && <Icon name={icon} size={17} />}
              <span>{label}</span><kbd>{shortcut}</kbd>
            </div>)}
        </div>
        {active && <div className="launcher-preview">
          {active.scene ? <>
            <PlanetBadge scene={active.scene} />
            <strong>{zh ? active.scene.nameZh : active.scene.name}</strong>
            <p>{zh ? active.scene.descZh : active.scene.desc}</p>
          </> : <>{active.icon && <Icon name={active.icon} size={38} />}<strong>{active.label}</strong></>}
          <button className="btn primary" onClick={active.run} type="button">{zh ? "打开" : "Open"} ↵</button>
        </div>}
      </div>
      {!active && <p role="status">{t("sun.no-matching")}</p>}
    </section>
  </div>;
}
