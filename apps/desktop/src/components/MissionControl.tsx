import { useEffect, useRef, useState, type CSSProperties, type FormEvent, type KeyboardEvent } from "react";
import { useNavigate } from "react-router-dom";
import { t, useLang } from "../app/i18n";
import PlanetBadge from "../app/PlanetBadge";
import { SCENES, resolveScene, type SceneDef, type SceneId } from "../app/scenes";
import { Icon } from "../app/ui";
import { SpotlightButton } from "../design-system/SpotlightButton";
import SolarSystem, { solarSceneInstance } from "./solar/SolarSystem";
import { SoundFX } from "./solar/sound";

const RESTORE_KEY = "tsa.selector";
interface SelectorRestore { locked: SceneId | null; navMode: boolean }

function restoreSelector(): SelectorRestore {
  try {
    const saved = JSON.parse(sessionStorage.getItem(RESTORE_KEY) ?? "{}") as SelectorRestore;
    return { locked: resolveScene(saved.locked ?? undefined)?.id ?? null, navMode: !!saved.navMode };
  } catch { return { locked: null, navMode: false }; }
}

export default function MissionControl({ requestDraft, setRequestDraft, createRun }: {
  requestDraft: string;
  setRequestDraft: (value: string) => void;
  createRun: (event: FormEvent<HTMLFormElement>) => void;
}) {
  const navigate = useNavigate();
  const lang = useLang();
  const [selection, setSelection] = useState(restoreSelector);
  const { locked, navMode } = selection;
  const [hovered, setHovered] = useState<SceneId | null>(null);
  const [cinema, setCinema] = useState(false);
  const [hasCanvas, setHasCanvas] = useState(true);
  const [sound] = useState(() => new SoundFX());
  const [soundOn, setSoundOn] = useState(sound.enabled);
  const mapRef = useRef<HTMLDivElement>(null);
  const entryTimer = useRef<number | undefined>(undefined);
  useEffect(() => { sessionStorage.setItem(RESTORE_KEY, JSON.stringify(selection)); }, [selection]);
  useEffect(() => () => {
    clearTimeout(entryTimer.current);
    entryTimer.current = undefined;
  }, []);

  const displayed = locked ?? hovered;
  const active = resolveScene(displayed ?? undefined) ?? SCENES[0];
  function focusMap(locked: SceneId | null, flat = navMode) {
    mapRef.current?.focus({ preventScroll: true });
    setHovered(null);
    setSelection({ locked, navMode: flat });
  }
  function toggleCinema() {
    mapRef.current?.focus({ preventScroll: true });
    setHovered(null);
    setCinema(!cinema);
  }
  function select(key: SceneId) {
    sound.select();
    focusMap(locked === key ? null : key);
  }
  function enterScene(scene: SceneDef) {
    const canvas = solarSceneInstance();
    if (canvas && scene.planet !== "sun" && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      clearTimeout(entryTimer.current);
      sound.insert();
      const go = () => {
        if (entryTimer.current === undefined) return;
        clearTimeout(entryTimer.current);
        entryTimer.current = undefined;
        navigate(`/w/${scene.id}`);
      };
      entryTimer.current = window.setTimeout(go, 600);
      canvas.insertion(scene.planet, go);
    } else navigate(`/w/${scene.id}`);
  }
  function mapKeys(event: KeyboardEvent<HTMLElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === "Enter" && locked && (!(event.target instanceof HTMLButtonElement) || event.target.dataset.scene === locked)) {
      event.preventDefault();
      enterScene(active);
    } else if (event.key === "Escape") {
      if (cinema) toggleCinema();
      else focusMap(null, locked ? navMode : false);
    } else if (/^[0-9]$/.test(event.key) && (navMode || cinema)) {
      event.preventDefault();
      focusMap(SCENES[Number(event.key)].id);
    } else if ((event.key === "ArrowRight" || event.key === "ArrowLeft") && (locked || navMode || cinema)) {
      event.preventDefault();
      const i = SCENES.indexOf(active);
      const step = event.key === "ArrowRight" ? 1 : -1;
      focusMap(SCENES[(i + step + SCENES.length) % SCENES.length].id);
    }
  }

  return <section className="map-page" data-cinema={cinema} aria-label={t("map.system")}>
    {locked && hasCanvas ? <nav className="planet-strip" aria-label={t("nav.workspaces")}>
      {SCENES.map(s => <button type="button" key={s.id} aria-pressed={locked === s.id}
        title={lang === "zh" ? s.nameZh : s.name} aria-label={lang === "zh" ? s.nameZh : s.name}
        onClick={() => focusMap(s.id)}>
        <PlanetBadge scene={s} />
      </button>)}
    </nav> : <p className="map-hint">{t(!hasCanvas ? "map.fallback" : navMode ? "map.pick" : "map.hint")}</p>}
    <div className="map-tools">
      {locked && <button type="button" className="map-unlock" aria-label={t("map.unlock")} title={t("map.unlock")} onClick={() => focusMap(null)}>
        <Icon name="x" size={14} />
      </button>}
      {hasCanvas && <div className="map-modes">
        <button type="button" aria-pressed={!navMode} onClick={() => focusMap(null, false)}>{t("map.orbit")}</button>
        <button type="button" aria-pressed={navMode} onClick={() => focusMap(null, true)}>{t("map.flat")}</button>
      </div>}
      {hasCanvas && <button className="cinema-toggle" type="button" onClick={toggleCinema}
        onKeyDown={e => { if (cinema && e.key === "Escape") toggleCinema(); }}
        title={t(cinema ? "map.exit" : "map.cinema")} aria-label={t(cinema ? "map.exit" : "map.cinema")}>
        <Icon name={cinema ? "x" : "eye"} size={17} />
      </button>}
      <button className="sound-button" aria-pressed={soundOn} aria-label={t("map.sound")} title={t("map.sound")} type="button" onClick={() => setSoundOn(sound.toggle())}>
        <Icon name={soundOn ? "volume" : "volume-off"} size={16} />
      </button>
    </div>
    <div ref={mapRef} className={`solar-zone ${navMode && !cinema ? "nav" : ""}`} data-active={displayed ?? undefined} tabIndex={0}
      role="group" aria-label={t("ps.starmap")} onKeyDown={mapKeys} onMouseLeave={() => setHovered(null)}
      style={{ "--scene-accent": active.accent } as CSSProperties}>
      <SolarSystem cinema={cinema} hovered={displayed} nav={navMode && !cinema} selected={locked}
        onHover={(key) => { if (key && key !== hovered) sound.hover(); setHovered(key); }}
        onSelect={select}
        onSun={() => { if (!navMode && !cinema) { sound.lock(); focusMap(null, true); } else select("sun"); }}
        onSunDbl={() => { sound.unlock(); focusMap(null, false); }}
        onEmpty={() => focusMap(null)}
        onUnavailable={() => setHasCanvas(false)} />
    </div>
    <SpotlightButton className="scene-preview" onClick={() => enterScene(active)}
      title={lang === "zh" ? active.descZh : active.desc} aria-label={`${t("map.open")} · ${active.workspace}`}
      style={{ "--identity": active.accent } as CSSProperties}>
      <PlanetBadge scene={active} />
      <span className="preview-copy"><small>{lang === "zh" ? active.nameZh : active.name}</small>
        <strong>{active.workspace}</strong>
      </span>
      {locked ? <kbd title={t("map.enter")}>↵</kbd> : <Icon name="arrow-up-right" size={19} />}
    </SpotlightButton>
    <form className="quick-task" onSubmit={createRun}>
      <textarea id="map-draft" aria-label={t("map.quick")} onChange={(e) => setRequestDraft(e.target.value)}
        placeholder={t("app.ask-placeholder")} rows={1} value={requestDraft} />
      <button className="quick-send" disabled={!requestDraft.trim()} title={t("app.create-run")} type="submit"><Icon name="arrow-up" size={17} /></button>
    </form>
  </section>;
}
