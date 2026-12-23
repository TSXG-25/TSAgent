import { type CSSProperties, useEffect, useRef, useState } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { useAppearance } from "../design-system/Appearance";
import PlanetBadge from "./PlanetBadge";
import { SCENES, type SceneDef } from "./scenes";
import { t, useLang } from "./i18n";
import { Icon } from "./ui";

const RECENT_KEY = "tsagent:recent-scenes";
const COLLAPSE_KEY = "tsagent:nav-collapsed";
const COMPACT = "(max-width: 980px)";
const loadRecent = (): string[] => {
  try { return JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]"); }
  catch { return []; }
};

export default function PlanetSwitcher({ scene, onSettings, mode, latency, running }: {
  scene: SceneDef | null;
  onSettings: () => void;
  mode: "mock" | "local" | "mini";
  latency: number | null;
  running: number;
}) {
  const lang = useLang();
  const serviceLabel = mode === "mini" ? "Mac mini · SSH" : t(mode === "mock" ? "nav.demo" : "nav.local");
  const { theme, toggle } = useAppearance();
  const navigate = useNavigate();
  const [compact, setCompact] = useState(() => matchMedia(COMPACT).matches);
  const [folded, setFolded] = useState(() => localStorage.getItem(COLLAPSE_KEY) === "true");
  const [drawer, setDrawer] = useState(false);
  const [searching, setSearching] = useState(false);
  const [query, setQuery] = useState("");
  const [recent, setRecent] = useState(loadRecent);
  const searchButton = useRef<HTMLButtonElement>(null);
  const collapseButton = useRef<HTMLButtonElement>(null);
  const overlay = !scene || compact;
  const collapsed = overlay ? !drawer : folded && !searching;
  const themeLabel = t(theme === "dark" ? "nav.light" : "nav.dark");

  useEffect(() => {
    const media = matchMedia(COMPACT);
    const resize = () => { setCompact(media.matches); setDrawer(false); setSearching(false); setQuery(""); };
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);

  useEffect(() => {
    setDrawer(false);
    if (!scene) return;
    const next = [scene.id, ...loadRecent().filter((id) => id !== scene.id)].slice(0, 4);
    localStorage.setItem(RECENT_KEY, JSON.stringify(next));
    setRecent(next);
  }, [scene]);

  function finishSearch() {
    setQuery("");
    setSearching(false);
    setDrawer(false);
  }
  function toggleNav() {
    if (overlay) setDrawer(!drawer);
    else {
      setFolded(!collapsed);
      localStorage.setItem(COLLAPSE_KEY, String(!collapsed));
    }
    setSearching(false);
    setQuery("");
  }

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.isComposing || event.defaultPrevented || document.querySelector('[aria-modal="true"]')) return;
      if ((event.metaKey || event.ctrlKey) && /^[0-9]$/.test(event.key)) {
        event.preventDefault();
        finishSearch();
        navigate(`/w/${SCENES[Number(event.key)].id}`);
      } else if (event.key === "Escape" && (searching || drawer)) {
        finishSearch();
        if (drawer) collapseButton.current?.focus();
        else requestAnimationFrame(() => searchButton.current?.focus());
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate, searching, drawer]);

  const term = query.trim().toLowerCase();
  const matches = SCENES.filter((s) => [s.name, s.nameZh, s.workspace, s.desc, s.descZh, s.mvp]
    .some((str) => str.toLowerCase().includes(term)));
  const recentScenes = searching && !term ? recent.flatMap((id) => SCENES.filter((s) => s.id === id)) : [];

  function item(s: SceneDef) {
    const name = lang === "zh" ? s.nameZh : s.name;
    return <NavLink key={s.id} to={`/w/${s.id}`} className="studio-nav-item" style={{ "--identity": s.accent } as CSSProperties} title={`${s.workspace} · ${name} (⌘${Number(s.num)})`}
      aria-label={`${s.workspace} · ${name}`} onClick={finishSearch}>
      <PlanetBadge scene={s} />
      <span className="nav-copy"><strong>{s.workspace}</strong>{searching && <small>{name}</small>}</span>
    </NavLink>;
  }

  return <div className="nav-slot" data-collapsed={collapsed} data-drawer={overlay && drawer}>
    {overlay && drawer && <button className="nav-scrim" aria-label={t("nav.collapse")} type="button" onClick={() => { finishSearch(); collapseButton.current?.focus(); }} />}
    <aside className="studio-sidebar">
      <div className="studio-brand">
        <Link to="/" title="TSAgent Studio" aria-label="TSAgent Studio" onClick={finishSearch}>
          <span className="brand-symbol"><Icon name="orbit" size={23} /></span><span className="brand-word">TSAgent <small>Studio</small></span>
        </Link>
        <button ref={collapseButton} className="icon-button" type="button" onClick={toggleNav} aria-controls="studio-navigation" aria-expanded={!collapsed}
          title={t(collapsed ? "nav.expand" : "nav.collapse")}><Icon name="sidebar" size={17} /></button>
      </div>
      <nav id="studio-navigation" aria-label={t("nav.workspaces")} className="studio-nav">
        <div className="nav-tools">
          {searching && !collapsed ? <div className="nav-search">
            <Icon name="search" size={15} />
            <input aria-label={t("nav.find")} autoFocus value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("ps.search")}
              onKeyDown={(e) => {
                if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
                const first = recentScenes[0] ?? matches[0];
                if (!first) return;
                finishSearch();
                navigate(`/w/${first.id}`);
              }} />
            <button type="button" aria-label={t("settings.close")} onClick={finishSearch}><Icon name="x" size={14} /></button>
          </div> : <button ref={searchButton} type="button" className="nav-search-trigger" aria-label={t("nav.find")} title={t("nav.find")} onClick={() => {
            if (overlay) setDrawer(true);
            setSearching(true);
          }}><Icon name="search" size={16} /><span>{t("nav.find")}</span></button>}
          <NavLink to="/" end onClick={finishSearch} className="map-link" title={t("ps.starmap")} aria-label={t("ps.starmap")}>
            <Icon name="orbit" size={18} /><span>{t("ps.starmap")}</span>
          </NavLink>
        </div>
        <div className="nav-list">
          {recentScenes.length > 0 && <><h2>{t("ps.recent")}</h2>{recentScenes.map(item)}</>}
          <h2>{t("nav.workspaces")}</h2>
          {matches.filter((s) => !recentScenes.includes(s)).map(item)}
          {matches.length === 0 && <p>{t("sun.no-matching")}</p>}
        </div>
      </nav>
      <div className="nav-bottom">
        <div className="nav-preferences">
          <button title={themeLabel} aria-label={themeLabel} type="button" onClick={toggle}>
            <Icon name={theme === "dark" ? "sun" : "moon"} size={17} /><span>{themeLabel}</span>
          </button>
          <button title={t("app.settings")} aria-label={t("app.settings")} type="button" onClick={() => { finishSearch(); onSettings(); }}>
            <Icon name="settings" size={17} />
          </button>
        </div>
        <div className="nav-runtime" title={`${serviceLabel} · ${running} ${t("app.running")}`}>
          <span className="runtime-dot" data-connected={latency !== null} />
          <span>{serviceLabel}</span>
          {latency !== null && <small title={t("app.latency")}>{latency} ms</small>}
        </div>
      </div>
    </aside>
  </div>;
}
