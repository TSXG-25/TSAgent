import { useEffect, useRef, useState } from "react";
import { SolarScene } from "./SolarScene";
import { PLANETS } from "./orbits";
import { useLang } from "../../app/i18n";
import { SCENES, resolveScene, type SceneId } from "../../app/scenes";

// Angular separation keeps the static map selectable without a renderer.
const fallbackAngles = [0, 160, 32, 238, 335, 197, 55, 125, 310, 9];

const sectors = PLANETS.map(({ key, a, period }) => {
  const scene = resolveScene(key)!;
  const orbit = period >= 365 ? `${(period / 365.25).toFixed(1)} yr` : `${period.toFixed(0)} d`;
  return { ...scene, key, info: `${scene.workspace} · ${a.toFixed(2)} AU · ${orbit}` };
});

export default function SolarSystem({
  cinema,
  hovered,
  selected,
  nav,
  onHover,
  onSelect,
  onSun,
  onSunDbl,
  onEmpty,
  onUnavailable,
}: {
  cinema: boolean;
  hovered: SceneId | null;
  selected: SceneId | null;
  nav: boolean;
  onHover: (key: SceneId | null) => void;
  onSelect: (key: SceneId) => void;
  onSun: () => void;
  onSunDbl: () => void;
  onEmpty: () => void;
  onUnavailable: () => void;
}) {
  const lang = useLang();
  const mountRef = useRef<HTMLDivElement>(null);
  const sceneRef = useRef<SolarScene | null>(null);
  const [failed, setFailed] = useState(false);
  const labelRefs = useRef(new Map<SceneId, HTMLButtonElement>());
  const ringRef = useRef<SVGSVGElement>(null);
  const ringTarget = useRef<SceneId | null>(null);
  ringTarget.current = selected ?? hovered;
  const cbRef = useRef({ onHover, onSelect, onSun, onSunDbl, onEmpty, onUnavailable });
  cbRef.current = { onHover, onSelect, onSun, onSunDbl, onEmpty, onUnavailable };
  // two hover sources — DOM labels and the 3D raycast — merged here, label wins
  const hoverRef = useRef<{ label: SceneId | null; scene: SceneId | null }>({ label: null, scene: null });
  const emitHover = () => cbRef.current.onHover(hoverRef.current.label ?? hoverRef.current.scene);

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    let scene: SolarScene;
    try {
      scene = new SolarScene(
        mount,
        {
          onHover: (p) => { hoverRef.current.scene = p; emitHover(); },
          onSelect: (p) => cbRef.current.onSelect(p),
          onSun: () => cbRef.current.onSun(),
          onSunDbl: () => cbRef.current.onSunDbl(),
          onEmpty: () => cbRef.current.onEmpty(),
        },
        Object.fromEntries(sectors.map((s) => [s.key, parseInt(s.accent.slice(1), 16)])),
      );
    } catch {
      setFailed(true);
      cbRef.current.onUnavailable();
      return;
    }
    sceneRef.current = scene;
    _liveScene = scene;

    const resize = () => scene.resize(mount.clientWidth, mount.clientHeight);
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(mount);

    let raf = 0;
    const place = () => {
      mount.classList.toggle("focused", !!scene.focusedBody);
      if (scene.focusedBody) {
        raf = requestAnimationFrame(place);
        return;
      }
      const w = mount.clientWidth, h = mount.clientHeight;
      const wave = scene.waveRadius();
      const bodies = sectors.map(({ key }) => ({ key, ...scene.project(key) }));
      const placed: { x: number; y: number; half: number }[] = [];
      const sun = scene.center();
      for (const p of bodies) {
        const el = labelRefs.current.get(p.key)!;
        el.style.visibility = p.visible ? "visible" : "hidden";
        if (!p.visible) continue;
        el.classList.toggle("scan-locked", wave >= scene.orbitRadiusOf(p.key));
        const half = el.offsetWidth / 2;
        const radius = p.r + 6;
        // Prefer captions below their planet. Try the other sides before
        // moving farther away, keeping labels clear of the floating controls.
        let x = p.x, y = p.y;
        for (let step = 0; step < 16; step++) {
          const gap = radius + Math.floor(step / 4) * 26;
          const side = step % 4;
          x = p.x + (side === 2 ? 1 : side === 3 ? -1 : 0) * (gap + half);
          y = p.y + (side === 0 ? 1 : side === 1 ? -1 : 0) * (gap + 12);
          x = Math.min(Math.max(x, half + 6), w - half - 6);
          y = Math.min(Math.max(y, 101), h - 100);
          if (Math.abs(x - sun.x) < half + scene.sunRadiusPx && Math.abs(y - sun.y) < 13 + scene.sunRadiusPx) continue;
          if (placed.some(q => Math.abs(x - q.x) < half + q.half && Math.abs(y - q.y) < 26)) continue;
          if (bodies.some(q => q.visible && Math.abs(x - q.x) < half + q.r && Math.abs(y - q.y) < 13 + q.r)) continue;
          break;
        }
        placed.push({ x, y, half });
        el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -50%)`;
      }
      mount.classList.toggle("locked", scene.waveRadius() === Infinity);
      const ring = ringRef.current;
      if (ring) {
        const tk = ringTarget.current;
        if (tk && tk !== "sun") {
          const p = scene.project(tk);
          const d = p.r * 2 + 20;
          if (!Number.isFinite(d) || !Number.isFinite(p.x) || !Number.isFinite(p.y)) {
            ring.style.opacity = "0";
            raf = requestAnimationFrame(place);
            return;
          }
          ring.setAttribute("width", `${d}`);
          ring.setAttribute("height", `${d}`);
          ring.setAttribute("viewBox", `0 0 ${d} ${d}`);
          (ring.firstElementChild as SVGCircleElement | null)?.setAttribute("r", `${d / 2 - 3}`);
          ring.style.transform = `translate(${p.x.toFixed(1)}px, ${p.y.toFixed(1)}px) translate(-50%, -50%)`;
          ring.style.opacity = "1";
        } else {
          ring.style.opacity = "0";
        }
      }
      raf = requestAnimationFrame(place);
    };
    raf = requestAnimationFrame(place);

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      scene.dispose();
      sceneRef.current = null;
      _liveScene = null;
    };
  }, []);

  useEffect(() => { sceneRef.current?.setHovered(hovered === "sun" ? null : hovered); }, [hovered]);
  useEffect(() => { sceneRef.current?.setSelected(selected); }, [selected]);
  useEffect(() => { sceneRef.current?.setCinema(cinema); }, [cinema]);
  useEffect(() => { sceneRef.current?.setNav(nav); }, [nav]);

  if (failed) {
    return (
      <div className="solar-fallback">
        <div className="sf-grid">
          {SCENES.map((s, i) => {
            const angle = fallbackAngles[i] * Math.PI / 180;
            const radius = i ? 6 + i * 4.5 : 0;
            return <div key={s.id} className="sf-orbit" style={{ width: `${2 * radius}%`, height: `${2 * radius}%` }}>
              <button data-scene={s.id} aria-pressed={selected === s.id} onClick={() => onSelect(s.id)} type="button"
                aria-label={`${lang === "zh" ? s.nameZh : s.name} · ${s.workspace}`} title={s.workspace}
                style={{ left: `${50 + 50 * Math.cos(angle)}%`, top: `${50 + 50 * Math.sin(angle)}%`,
                  "--sl-accent": s.accent } as React.CSSProperties}>
                <span>{lang === "zh" ? s.nameZh : s.name}</span>
              </button>
            </div>;
          })}
        </div>
      </div>
    );
  }

  return (
    <div className="solar-mount" ref={mountRef}>
      <svg className="target-ring" ref={ringRef} aria-hidden="true">
        <circle cx="50%" cy="50%" fill="none" />
      </svg>
      {sectors.map((s) => (
        <button
          key={s.key} data-scene={s.key} aria-pressed={selected === s.key}
          title={s.info} aria-label={`${lang === "zh" ? s.nameZh : s.name} · ${s.workspace}`}
          ref={(el) => { if (el) labelRefs.current.set(s.key, el); }}
          className={`solar-label ${hovered === s.key ? "hot" : ""}`} style={{ "--sl-accent": s.accent } as React.CSSProperties}
          onClick={() => onSelect(s.key)}
          onMouseEnter={() => { hoverRef.current.label = s.key; emitHover(); }}
          onMouseLeave={() => { hoverRef.current.label = null; emitHover(); }}
          type="button"
        >
          {lang === "zh" ? s.nameZh : s.name}
        </button>
      ))}
    </div>
  );
}

let _liveScene: SolarScene | null = null;
export function solarSceneInstance(): SolarScene | null { return _liveScene; }
