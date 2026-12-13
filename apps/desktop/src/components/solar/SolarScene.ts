import * as THREE from "three";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { ShaderPass } from "three/addons/postprocessing/ShaderPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { INITIAL_ORBIT_DAYS, ORBIT_DAYS_PER_SECOND, SPIN_DAYS_PER_SECOND, OUTER_ORBIT, PLANETS, orbitPath, scenePosition, type PlanetKey } from "./orbits";
import { PlanetSurfaces } from "./planetSurfaces";
import { Relay } from "./Relay";

const DEG = Math.PI / 180;
const ORBIT_AZ = 118 * DEG;
const ORBIT_EL = 33 * DEG;
const SUN_RADIUS = 4;
const BLOOM_STRENGTH = 0.32;
const displayScale = () => Math.min(window.devicePixelRatio, 2);

export interface SceneCallbacks {
  onHover: (key: PlanetKey | null) => void;
  onSelect: (key: PlanetKey) => void;
  onSun: () => void;
  onSunDbl: () => void;
  onEmpty: () => void;
}

interface Pose { target: THREE.Vector3; az: number; el: number; dist: number; }

const NOISE = /* glsl */ `
  float hash31(vec3 p) { return fract(sin(dot(p, vec3(127.1, 311.7, 74.7))) * 43758.5453); }
  float noise3(vec3 p) {
    vec3 i = floor(p); vec3 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(
      mix(mix(hash31(i), hash31(i + vec3(1,0,0)), f.x), mix(hash31(i + vec3(0,1,0)), hash31(i + vec3(1,1,0)), f.x), f.y),
      mix(mix(hash31(i + vec3(0,0,1)), hash31(i + vec3(1,0,1)), f.x), mix(hash31(i + vec3(0,1,1)), hash31(i + vec3(1,1,1)), f.x), f.y),
      f.z);
  }
  float fbm(vec3 p) {
    float v = 0.0; float a = 0.5;
    for (int k = 0; k < 5; k++) { v += a * noise3(p); p *= 2.03; a *= 0.5; }
    return v;
  }
`;

const SUN_VERTEX = /* glsl */ `
  varying vec3 vNormalO;
  varying vec3 vWorld;
  varying vec3 vNormalW;
  void main() {
    vec4 w = modelMatrix * vec4(position, 1.0);
    vWorld = w.xyz;
    vNormalW = normalize(mat3(modelMatrix) * normal);
    vNormalO = normal;
    gl_Position = projectionMatrix * viewMatrix * w;
  }
`;

const SUN_FRAGMENT = /* glsl */ `
  uniform float uTime;
  varying vec3 vNormalO;
  varying vec3 vWorld;
  varying vec3 vNormalW;
  ${NOISE}
  void main() {
    vec3 n = normalize(vNormalO);
    float g = fbm(n * 4.5 + vec3(uTime * 0.05, uTime * 0.03, 0.0));
    float cells = fbm(n * 9.0 - uTime * 0.06);
    vec3 col = mix(vec3(1.0, 0.55, 0.12), vec3(1.0, 0.9, 0.55), smoothstep(0.3, 0.75, g));
    col = mix(col, vec3(1.0, 1.0, 0.92), smoothstep(0.6, 0.95, cells) * 0.6);
    float limb = pow(max(dot(normalize(cameraPosition - vWorld), vNormalW), 0.0), 0.45);
    col *= 0.55 + limb * 0.75;
    gl_FragColor = vec4(col * vec3(2.45, 1.52, .89), 1.0);
  }
`;

const WAVE_DUR = 1.5;
/** Eased shockwave radius: fast burst, long decelerating settle. */
function waveRadiusAt(t: number) {
  const e = 1 - Math.pow(1 - Math.min(1, t), 1.7);
  return 4 + e * (OUTER_ORBIT + 18);
}

const STAR_VERTEX = /* glsl */ `
  attribute float aSize;
  attribute float aPhase;
  uniform float uTime;
  uniform float uPixelRatio;
  uniform float uDim;
  varying vec3 vColor;
  varying float vTw;
  varying float vSize;
  void main() {
    vColor = color;
    vSize = aSize;
    vTw = 0.84 + 0.16 * sin(uTime * 0.85 + aPhase);
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_PointSize = aSize * vTw * uPixelRatio * (750.0 / -mv.z);
    gl_Position = projectionMatrix * mv;
  }
`;

const STAR_FRAGMENT = /* glsl */ `
  uniform float uDim;
  varying vec3 vColor;
  varying float vTw;
  varying float vSize;
  void main() {
    vec2 d = gl_PointCoord - 0.5;
    float a = 1.0 - smoothstep(0.04, 0.5, length(d));
    if (vSize > 4.) {
      float rays = exp(-85. * min(abs(d.x), abs(d.y))) * a;
      a = .09 * a + .48 * rays + 1. - smoothstep(0., .14, length(d));
    }
    gl_FragColor = vec4(vColor, a * vTw * uDim);
  }
`;

// Each belt uses one draw call. Scattered fragments surround denser families.
function asteroidBelt(count: number, radius: number, width: number, size: number) {
  const belt = new THREE.InstancedMesh(
    new THREE.IcosahedronGeometry(1),
    new THREE.MeshStandardMaterial({ roughness: 1, flatShading: true }),
    count,
  );
  belt.name = "asteroids";
  const rock = new THREE.Object3D();
  const color = new THREE.Color();
  const rand = Math.random;
  let center = 0, offset = 0;
  for (let i = 0; i < count; i++) {
    if (i % 45 === 0) {
      center = rand() * Math.PI * 2;
      offset = (rand() - .5) * 1.35;
    }
    const clustered = i % 3 !== 0;
    const angle = clustered ? center + (rand() - rand()) * .23 : rand() * Math.PI * 2;
    const r = radius + width * (clustered ? offset + (rand() - rand()) * .33 : rand() - rand());
    rock.position.set(r * Math.cos(angle), (rand() - rand()) * width * .56, r * Math.sin(angle));
    rock.rotation.set(rand() * 6, rand() * 6, rand() * 6);
    rock.scale.set(1.3, .48 + rand() * .5, .65 + rand() * .4).multiplyScalar(size * (.18 + rand() ** 5));
    rock.updateMatrix();
    belt.setMatrixAt(i, rock.matrix);
    belt.setColorAt(i, color.setHex(rand() < .4 ? 0xb3a291 : 0xa3a8b3).multiplyScalar(.32 + rand() * .55));
  }
  return belt;
}

export class SolarScene {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private sys = new THREE.Group();
  private sysN = new THREE.Vector3();
  private sysUp = new THREE.Vector3();
  private camera: THREE.PerspectiveCamera;
  private raycaster = new THREE.Raycaster();
  private pointer = new THREE.Vector2(-2, -2);
  private planetGroups = new Map<PlanetKey, THREE.Group>();
  private planetMeshes = new Map<PlanetKey, THREE.Mesh>();
  private hitMeshes = new Map<PlanetKey | "sun", THREE.Mesh>();
  private orbitLines = new Map<PlanetKey, THREE.LineLoop>();
  private planetGlows = new Map<PlanetKey, THREE.Sprite>();
  private surfaces: PlanetSurfaces;
  private relay: Relay;
  private readonly mainBelt = asteroidBelt(1500, 27, 3, .26);
  private readonly outerBelt = asteroidBelt(2800, 85, 15, .64);
  private moon?: THREE.Object3D;
  private sunUniforms = { uTime: { value: 0 } };
  private starUniforms = { uTime: { value: 0 }, uPixelRatio: { value: 1 }, uDim: { value: 1 }, uGlitch: { value: 0 } };
  private readonly sun = new THREE.Group();
  private sunGlows: THREE.Sprite[] = [];
  private elapsed = 0;
  private hovered: PlanetKey | null = null;
  private selected: PlanetKey | "sun" | null = null;
  private raf = 0;
  private last = performance.now();
  private pose: Pose;
  private fpsAcc = 0;
  private fpsN = 0;
  private insertT = -1;
  private insertCb: ((p: { x: number; y: number }) => void) | null = null;
  private insertKey: PlanetKey | null = null;
  private drift = { x: 0, y: 0 };
  private accentColors: Record<string, number>;
  private callbacks: SceneCallbacks;
  private disposed = false;
  private readonly reduce: boolean;
  private w = 1;
  private h = 1;
  private tmpV = new THREE.Vector3();
  private fitDist = 200;
  private mapDist = 120;
  private navMode = false;
  private cinema = false;
  private cameraSweep = 0;
  private zoom = 1;
  private dragAz = 0;
  private dragEl = 0;
  private dragging = false;
  private dragMoved = 0;
  private downPos = { x: 0, y: 0 };
  private upV = new THREE.Vector3(0, 1, 0);
  private navPulse = 0;
  private fractureT = 0;
  private tacGrid?: THREE.LineSegments;
  private dimUniforms = new Map<PlanetKey, { value: number }>();
  private pulseRing?: THREE.Mesh;
  private pulseT = -1;
  private composer: EffectComposer;
  private bloomPass: UnrealBloomPass;
  private distortion: ShaderPass;
  private distortUniforms: { [uniform: string]: THREE.IUniform } = { tDiffuse: { value: null }, uWave: { value: -1 }, uIntensity: { value: 0 }, uCenter: { value: new THREE.Vector2(0.5, 0.5) }, uAspect: { value: 1 } };
  private transitions = 0;
  private nextPulse = 7;
  private simGrid?: THREE.LineSegments;
  private simGridUniforms: { [uniform: string]: THREE.IUniform } = { uNav: { value: 0 }, uWave: { value: -1 }, uColor: { value: new THREE.Color(0x6fd4ff) } };
  private futures = new Map<PlanetKey, THREE.Line>();
  constructor(private container: HTMLElement, callbacks: SceneCallbacks, accentColors: Record<string, number>) {
    this.callbacks = callbacks;
    this.accentColors = accentColors;
    this.reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.renderer = new THREE.WebGLRenderer();
    this.surfaces = new PlanetSurfaces();
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.1;
    container.appendChild(this.renderer.domElement);
    this.camera = new THREE.PerspectiveCamera(40, 1, 0.1, 5000);
    this.pose = { target: new THREE.Vector3(), az: ORBIT_AZ, el: ORBIT_EL, dist: 175 };

    this.composer = new EffectComposer(this.renderer);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.bloomPass = new UnrealBloomPass(new THREE.Vector2(1, 1), BLOOM_STRENGTH, 0.55, 0.84);
    this.composer.addPass(this.bloomPass);
    this.distortion = new ShaderPass(new THREE.ShaderMaterial({
      uniforms: this.distortUniforms,
      vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position,1.0); }",
      fragmentShader: `uniform sampler2D tDiffuse; uniform float uWave; uniform float uIntensity; uniform vec2 uCenter; uniform float uAspect;
        varying vec2 vUv;
        void main(){
          vec2 d = vUv - uCenter; d.x *= uAspect;
          float r = length(d);
          vec2 dir = r > 0.0001 ? normalize(d) : vec2(0.0);
          float band = uWave > 0.0 ? 1.0 - smoothstep(0.0, 0.07, abs(r - uWave)) : 0.0;
          vec2 uv = vUv - (dir / vec2(uAspect, 1.0)) * band * 0.004 * uIntensity;
          gl_FragColor = texture2D(tDiffuse, uv);
        }`,
    }));
    this.composer.addPass(this.distortion);
    this.composer.addPass(new OutputPass());

    this.sys.rotation.set(-0.3, 0, 0.16);
    this.scene.background = new THREE.Color(0x080e1c);
    this.scene.add(this.sys);
    this.sysN.set(0, 1, 0).applyQuaternion(this.sys.quaternion);
    this.sysUp.set(0, 0, -1).applyQuaternion(this.sys.quaternion);
    this.buildLights();
    this.buildSun();
    this.buildStars();
    this.buildNebulae();
    this.buildPlanets();
    this.relay = new Relay(this.planetGroups, accentColors);
    this.sys.add(this.relay.group, this.mainBelt, this.outerBelt);
    this.buildTacticalGrid();
    this.buildSimGrid();
    this.buildFutures();

    const el = this.renderer.domElement;
    el.addEventListener("pointermove", this.onPointerMove);
    el.addEventListener("pointerleave", this.onPointerLeave);
    el.addEventListener("pointerdown", this.onPointerDown);
    el.addEventListener("click", this.onClick);
    el.addEventListener("dblclick", this.onDblClick);
    el.addEventListener("wheel", this.onWheel, { passive: false });
    this.raf = requestAnimationFrame(this.loop);
  }

  // ---------- construction ----------

  private buildLights() {
    const sun = new THREE.PointLight(0xffe4c4, 1600, 0, 1.6);
    this.scene.add(sun);
    this.scene.add(new THREE.AmbientLight(0x8da6cd, 0.38));
  }

  private buildSun() {
    const geo = new THREE.SphereGeometry(SUN_RADIUS, 96, 64);
    const mat = new THREE.ShaderMaterial({
      uniforms: this.sunUniforms,
      vertexShader: SUN_VERTEX,
      fragmentShader: SUN_FRAGMENT,
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.name = "sun";
    const glow = this.makeGlowSprite(0xffc46a, 20);
    const halo = this.makeGlowSprite(0xff9a3c, 38);
    halo.material.opacity = 0.09;
    this.sun.add(mesh, glow, halo);
    this.scene.add(this.sun);
    this.sunGlows = [glow, halo];
  }

  private makeGlowSprite(color: number, size: number) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 128;
    const ctx = canvas.getContext("2d")!;
    const g = ctx.createRadialGradient(64, 64, 0, 64, 64, 64);
    g.addColorStop(0, "rgba(255,255,255,0.85)");
    g.addColorStop(0.25, "rgba(255,255,255,0.28)");
    g.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 128, 128);
    const tex = new THREE.CanvasTexture(canvas);
    const mat = new THREE.SpriteMaterial({ map: tex, color, transparent: true, opacity: 0.24, blending: THREE.AdditiveBlending, depthWrite: false });
    const sprite = new THREE.Sprite(mat);
    sprite.scale.setScalar(size);
    return sprite;
  }

  private nebulae: THREE.Sprite[] = [];
  private nearNebulae: { sp: THREE.Sprite; vx: number; vz: number; phase: number; baseY: number }[] = [];

  private buildNebulae() {
    const spots: [number, number, number, number, number][] = [
      [-260, 90, -320, 0x5a48c8, 340],
      [300, -60, -260, 0x1f6aa8, 300],
      [-180, -140, 260, 0x7a3f9e, 260],
      [240, 150, 280, 0x276a8e, 380],
    ];
    for (const [x, y, z, color, size] of spots) {
      const sp = this.makeGlowSprite(color, size);
      sp.material.opacity = 0.07;
      sp.position.set(x, y, z);
      this.scene.add(sp);
      this.nebulae.push(sp);
    }
    // near-field clouds: close enough to parallax against the system on camera moves
    const near: [number, number, number, number, number][] = [
      [-150, 40, -120, 0x4a3fb0, 130],
      [170, -30, 90, 0x2a6a9e, 110],
      [60, 70, 170, 0x6a4fc8, 100],
      [-110, -50, 150, 0x3a5a9e, 90],
      [200, 20, -160, 0x5a3f9e, 120],
    ];
    for (const [x, y, z, color, size] of near) {
      const sp = this.makeGlowSprite(color, size);
      sp.material.opacity = 0.055;
      sp.position.set(x, y, z);
      this.scene.add(sp);
      this.nearNebulae.push({ sp, vx: (Math.random() - 0.5) * 1.6, vz: (Math.random() - 0.5) * 1.6, phase: Math.random() * Math.PI * 2, baseY: y });
    }
  }

  private buildStars() {
    const palette = [0xffffff, 0xcfe0ff, 0xfff2cf, 0xffd9b8, 0xbfd4ff];
    const mk = (count: number, banded: boolean) => {
      const pos = new Float32Array(count * 3);
      const col = new Float32Array(count * 3);
      const size = new Float32Array(count);
      const phase = new Float32Array(count);
      const c = new THREE.Color();
      const band = new THREE.Matrix4().makeRotationZ(0.6).multiply(new THREE.Matrix4().makeRotationX(0.4));
      const v = new THREE.Vector3();
      for (let k = 0; k < count; k++) {
        if (banded) {
          v.set((Math.random() - 0.5) * 2.4, (Math.random() - 0.5) * 0.34 * (1 - Math.abs((Math.random() - 0.5)) ), (Math.random() - 0.5) * 2.4);
          v.applyMatrix4(band).normalize().multiplyScalar(950 + Math.random() * 500);
        } else {
          v.set(Math.random() * 2 - 1, Math.random() * 2 - 1, Math.random() * 2 - 1).normalize().multiplyScalar(900 + Math.random() * 700);
        }
        pos.set([v.x, v.y, v.z], k * 3);
        c.setHex(palette[(Math.random() * palette.length) | 0]).multiplyScalar(banded ? 0.45 : 0.75 + Math.random() * 0.25);
        col.set([c.r, c.g, c.b], k * 3);
        size[k] = banded ? 1.0 + Math.random() * 1.6 : 1.0 + Math.random() * 2.2;
        if (!banded && k % 54 === 0) {
          size[k] = 13 + Math.random() * 9;
          col.set([1.12, c.g * 1.5, c.b * 1.9], k * 3);
        }
        phase[k] = Math.random() * Math.PI * 2;
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
      geo.setAttribute("color", new THREE.BufferAttribute(col, 3));
      geo.setAttribute("aSize", new THREE.BufferAttribute(size, 1));
      geo.setAttribute("aPhase", new THREE.BufferAttribute(phase, 1));
      const mat = new THREE.ShaderMaterial({
        uniforms: this.starUniforms,
        vertexShader: STAR_VERTEX,
        fragmentShader: STAR_FRAGMENT,
        transparent: true,
        depthWrite: false,
        vertexColors: true,
        blending: THREE.AdditiveBlending,
      });
      this.scene.add(new THREE.Points(geo, mat));
    };
    mk(18500, false);
    mk(17500, true);
  }

  private buildTacticalGrid() {
    const verts: number[] = [];
    for (let ring = 1; ring <= 6; ring++) {
      const r = ring * 11;
      for (let i = 0; i < 96; i++) {
        const a0 = (i / 96) * Math.PI * 2;
        const a1 = ((i + 1) / 96) * Math.PI * 2;
        verts.push(Math.cos(a0) * r, 0.12, Math.sin(a0) * r, Math.cos(a1) * r, 0.12, Math.sin(a1) * r);
      }
    }
    for (let i = 0; i < 24; i++) {
      const a = (i / 24) * Math.PI * 2;
      const c = Math.cos(a), sV = Math.sin(a);
      verts.push(c * 9, 0.12, sV * 9, c * 66, 0.12, sV * 66);
    }
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2;
      const c = Math.cos(a), sV = Math.sin(a);
      const len = i % 6 === 0 ? 3.4 : 1.6;
      verts.push(c * 66, 0.12, sV * 66, c * (66 + len), 0.12, sV * (66 + len));
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(verts), 3));
    this.tacGrid = new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color: 0x8fb8e8, transparent: true, opacity: 0, depthWrite: false }));
    this.sys.add(this.tacGrid);
  }

  /** The simulated-universe reveal: a huge lat/long sphere around the system. */
  private buildSimGrid() {
    const R = OUTER_ORBIT + 34;
    const verts: number[] = [];
    for (let lat = -3; lat <= 3; lat++) {
      const y = Math.sin(lat * 0.28) * R;
      const rr = Math.cos(lat * 0.28) * R;
      for (let i = 0; i < 96; i++) {
        const a0 = (i / 96) * Math.PI * 2, a1 = ((i + 1) / 96) * Math.PI * 2;
        verts.push(Math.cos(a0) * rr, y, Math.sin(a0) * rr, Math.cos(a1) * rr, y, Math.sin(a1) * rr);
      }
    }
    for (let lon = 0; lon < 18; lon++) {
      const a = (lon / 18) * Math.PI;
      const c = Math.cos(a), sV = Math.sin(a);
      for (let i = 0; i < 48; i++) {
        const t0 = (i / 48) * Math.PI, t1 = ((i + 1) / 48) * Math.PI;
        verts.push(Math.sin(t0) * c * R, Math.cos(t0) * R, Math.sin(t0) * sV * R, Math.sin(t1) * c * R, Math.cos(t1) * R, Math.sin(t1) * sV * R);
      }
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(verts), 3));
    const mat = new THREE.ShaderMaterial({
      uniforms: this.simGridUniforms,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      vertexShader: `varying vec3 vPos; void main(){ vPos = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }`,
      fragmentShader: `uniform float uNav; uniform float uWave; uniform vec3 uColor; varying vec3 vPos;
        void main(){
          float rr = length(vPos.xz);
          float front = uWave > 0.0 ? smoothstep(12.0, 0.0, abs(rr - uWave)) : 0.0;
          float tail = uWave > 0.0 && rr < uWave ? exp(-(uWave - rr) * 0.055) * 0.5 : 0.0;
          float g = max(front, tail);
          float a = uNav * 0.05 + g * 0.45;
          gl_FragColor = vec4(uColor * (0.7 + g * 1.8), a);
        }`,
    });
    this.simGrid = new THREE.LineSegments(geo, mat);
    this.sys.add(this.simGrid);
  }

  /** Future-path preview: a dashed violet arc ahead of each planet. */
  private buildFutures() {
    for (const def of PLANETS) {
      const fg = new THREE.BufferGeometry().setAttribute("position", new THREE.BufferAttribute(new Float32Array(14 * 3), 3));
      const fl = new THREE.Line(fg, new THREE.LineDashedMaterial({ color: 0x9b7cff, transparent: true, depthWrite: false, opacity: 0, dashSize: 1.6, gapSize: 1.4 }));
      fl.computeLineDistances();
      this.sys.add(fl);
      this.futures.set(def.key, fl);
    }
  }

  private buildPlanets() {
    for (const def of PLANETS) {
      const group = new THREE.Group();
      group.name = def.key;
      const dim = { value: 1 };
      this.dimUniforms.set(def.key, dim);
      const mesh = new THREE.Mesh(new THREE.SphereGeometry(def.radius, 96, 64), this.surfaces.globe(def.key, dim));
      if (def.key === "jupiter") mesh.scale.y = .935;
      if (def.key === "saturn") mesh.scale.y = .9;
      const tilt = new THREE.Group();
      tilt.rotation.z = def.axialTilt * DEG;
      tilt.add(mesh);
      group.add(tilt);
      if (def.ringed) tilt.add(this.surfaces.ring(def.radius, dim));
      if (def.key === "earth") {
        const moon = new THREE.Mesh(new THREE.SphereGeometry(.28, 48, 32), this.surfaces.globe("moon", dim));
        const moonPivot = new THREE.Group();
        moon.position.x = 3.1;
        moonPivot.add(moon);
        group.add(moonPivot);
        this.moon = moonPivot;
      }

      const line = new THREE.LineLoop(
        new THREE.BufferGeometry().setAttribute("position", new THREE.BufferAttribute(orbitPath(def, 512), 3)),
        new THREE.LineBasicMaterial({ color: 0xa8ccec, transparent: true, opacity: 0.3, blending: THREE.AdditiveBlending, depthWrite: false }),
      );
      this.sys.add(line);
      this.orbitLines.set(def.key, line);

      const pGlow = this.makeGlowSprite(this.accentColors[def.key] ?? 0x42d9ff, def.radius * 3.4);
      pGlow.material.opacity = 0.2;
      group.add(pGlow);
      this.planetGlows.set(def.key, pGlow);

      const hit = new THREE.Mesh(new THREE.SphereGeometry(Math.max(def.radius * 1.9, 2.6), 12, 12), new THREE.MeshBasicMaterial({ visible: false }));
      hit.userData.key = def.key;
      group.add(hit);
      this.hitMeshes.set(def.key, hit);

      this.planetGroups.set(def.key, group);
      this.planetMeshes.set(def.key, mesh);
      this.sys.add(group);
    }
    const sunHit = new THREE.Mesh(new THREE.SphereGeometry(11, 12, 12), new THREE.MeshBasicMaterial({ visible: false }));
    sunHit.userData.key = "sun";
    this.sys.add(sunHit);
    this.hitMeshes.set("sun", sunHit);
  }

  // ---------- input ----------

  private onPointerMove = (event: PointerEvent) => {
    const rect = this.renderer.domElement.getBoundingClientRect();
    this.pointer.set(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1);
    this.drift.x = (event.clientX / window.innerWidth) * 2 - 1;
    this.drift.y = (event.clientY / window.innerHeight) * 2 - 1;
  };

  private onPointerLeave = () => {
    this.pointer.set(-2, -2);
    this.drift.x = 0;
    this.drift.y = 0;
    this.dragging = false;
    this.callbacks.onHover(null);
  };

  private onPointerDown = (event: PointerEvent) => {
    this.dragging = true;
    this.dragMoved = 0;
    this.downPos = { x: event.clientX, y: event.clientY };
    const move = (e: PointerEvent) => {
      if (!this.dragging) return;
      const dx = e.clientX - this.downPos.x;
      const dy = e.clientY - this.downPos.y;
      this.dragMoved = Math.max(this.dragMoved, Math.abs(dx) + Math.abs(dy));
      this.downPos = { x: e.clientX, y: e.clientY };
      this.dragAz -= dx * 0.004;
      this.dragEl += dy * 0.003;
      if (this.navMode && !this.selected) this.dragAz = THREE.MathUtils.clamp(this.dragAz, -Math.PI / 3, Math.PI / 3);
      this.dragEl = Math.min(0.9, Math.max(-0.35, this.dragEl));
    };
    const up = () => {
      this.dragging = false;
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  private onWheel = (event: WheelEvent) => {
    event.preventDefault();
    this.zoom = Math.min(2.4, Math.max(0.45, this.zoom * Math.exp(-event.deltaY * 0.0011)));
  };

  private pick() {
    this.raycaster.setFromCamera(this.pointer, this.camera);
    if (this.selected && this.selected !== "sun") {
      return this.raycaster.intersectObject(this.hitMeshes.get(this.selected)!, false);
    }
    return this.raycaster.intersectObjects([...this.hitMeshes.values()], false);
  }

  private onClick = () => {
    if (this.dragMoved > 7) return;
    const hits = this.pick();
    // planets take precedence over the core's large hit sphere
    const key = (hits.find((h) => h.object.userData.key !== "sun") ?? hits[0])?.object.userData.key as PlanetKey | "sun" | undefined;
    if (key === "sun") this.callbacks.onSun();
    else if (key) this.callbacks.onSelect(key);
    else this.callbacks.onEmpty();
  };

  private onDblClick = () => {
    if (this.dragMoved > 7) return;
    const hits = this.pick();
    if (hits.find((h) => h.object.userData.key !== "sun")) return;
    if (hits[0]?.object.userData.key === "sun") this.callbacks.onSunDbl();
  };

  // ---------- public API ----------

  setHovered(key: PlanetKey | null) { this.hovered = key; }
  setSelected(key: PlanetKey | "sun" | null) {
    if (key === this.selected) return;
    this.selected = key;
    this.cameraSweep = 0;
    this.sun.visible = !key || key === "sun";
    for (const [name, group] of this.planetGroups) {
      group.visible = this.sun.visible || name === key;
    }
    this.zoom = 1;
    this.dragAz = 0;
    this.dragEl = 0;
  }
  setCinema(enabled: boolean) {
    this.cinema = enabled;
    this.cameraSweep = 0;
  }
  setNav(nav: boolean) {
    if (nav === this.navMode) return;
    this.navMode = nav;
    this.zoom = 1;
    this.dragAz = 0;
    this.dragEl = 0;
    this.fractureT = .14;
    this.navPulse = 1;
    this.pulseT = 0;
    if (nav) this.transitions += 1;
  }

  resize(w: number, h: number) {
    this.w = w;
    this.h = h;
    // CSS owns the viewport. Size all offscreen passes in physical pixels once.
    const scale = displayScale();
    this.renderer.setDrawingBufferSize(w, h, scale);
    this.starUniforms.uPixelRatio.value = scale;
    this.relay.pixelRatio.value = scale;
    const { width, height } = this.renderer.domElement;
    // The geometry is drawn into the composer's buffers, not the final canvas.
    // Limit multisampling to a 1080p frame to avoid four extra copies on large displays.
    const samples = width * height <= 1920 * 1080 ? 4 : 0;
    this.composer.renderTarget1.samples = samples;
    this.composer.renderTarget2.samples = samples;
    this.composer.setSize(width, height);
    this.camera.aspect = w / h;
    this.distortUniforms.uAspect.value = w / h;
    this.camera.updateProjectionMatrix();
    this.fitDist = (OUTER_ORBIT + 20) / Math.tan(20 * DEG) / Math.min(w / h, 1.8);
    // Leave space at both poles for the floating controls in the overhead view.
    this.mapDist = OUTER_ORBIT / Math.tan(20 * DEG) * h / Math.min(w * 0.9, h - Math.min(210, h * 0.38));
  }

  /** T1 orbital insertion — camera pushes toward the planet, shockwave +
   *  bloom fire; cb receives the planet's screen coords for the reveal. */
  insertion(key: PlanetKey, cb: (p: { x: number; y: number }) => void) {
    this.setSelected(key);
    this.insertT = 0;
    this.insertKey = key;
    this.insertCb = cb;
  }

  get focusedBody() { return this.selected; }

  get sunRadiusPx() {
    return SUN_RADIUS * this.h / (2 * Math.tan(20 * DEG) * this.pose.dist);
  }

  /** Screen-space position + pixel radius of a planet, for DOM labels. */
  project(key: PlanetKey): { x: number; y: number; r: number; visible: boolean } {
    const group = this.planetGroups.get(key);
    if (!group) return { x: 0, y: 0, r: 0, visible: false };
    const def = PLANETS.find((d) => d.key === key)!;
    this.tmpV.setFromMatrixPosition(group.matrixWorld);
    const cx = this.tmpV.clone().project(this.camera);
    const right = new THREE.Vector3(1, 0, 0).applyQuaternion(this.camera.quaternion);
    const edge = this.tmpV.addScaledVector(right, def.radius * group.scale.x).project(this.camera);
    return {
      x: (cx.x * 0.5 + 0.5) * this.w,
      y: (-cx.y * 0.5 + 0.5) * this.h,
      r: Math.hypot((edge.x - cx.x) * this.w, (edge.y - cx.y) * this.h) * 0.5,
      visible: cx.z > -1 && cx.z < 1 && Math.abs(cx.x) < 1 && Math.abs(cx.y) < 1,
    };
  }

  /** Screen-space position of the sun (scene origin). */
  center(): { x: number; y: number } {
    this.tmpV.set(0, 0, 0).project(this.camera);
    return { x: (this.tmpV.x * 0.5 + 0.5) * this.w, y: (-this.tmpV.y * 0.5 + 0.5) * this.h };
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    const el = this.renderer.domElement;
    el.removeEventListener("pointermove", this.onPointerMove);
    el.removeEventListener("pointerleave", this.onPointerLeave);
    el.removeEventListener("pointerdown", this.onPointerDown);
    el.removeEventListener("wheel", this.onWheel);
    el.removeEventListener("click", this.onClick);
    el.removeEventListener("dblclick", this.onDblClick);
    this.surfaces.dispose();
    this.scene.traverse((obj) => {
      if (obj instanceof THREE.InstancedMesh) obj.dispose();
      if (obj instanceof THREE.Sprite) {
        obj.material.map?.dispose();
        obj.material.dispose();
      }
      if (obj instanceof THREE.Mesh || obj instanceof THREE.Points || obj instanceof THREE.Line) {
        obj.geometry.dispose();
        const mat = obj.material as THREE.Material | THREE.Material[];
        (Array.isArray(mat) ? mat : [mat]).forEach((m) => m.dispose());
      }
    });
    for (const pass of this.composer.passes) pass.dispose();
    this.composer.dispose();
    this.renderer.dispose();
    el.remove();
  }

  orbitRadiusOf(key: PlanetKey): number {
    const { x, z } = this.planetGroups.get(key)!.position;
    return Math.hypot(x, z);
  }

  /** Shockwave radius in scene units; Infinity once settled in lock, 0 in orbit mode. */
  waveRadius(): number {
    if (!this.navMode) return 0;
    if (this.pulseT >= 0) return waveRadiusAt(this.pulseT / WAVE_DUR);
    return Infinity;
  }

  private planetFlashes = new Map<PlanetKey, number>();

  // ---------- frame loop ----------

  private targetPose(): Pose {
    const out: Pose = { target: new THREE.Vector3(), az: this.pose.az, el: this.pose.el, dist: this.pose.dist };
    if (this.selected === "sun") {
      // core focus: push in toward the star itself
      out.target.set(0, 0, 0);
      out.az = ORBIT_AZ + this.dragAz + this.cameraSweep;
      out.el = 42 * DEG + this.dragEl * 0.5;
      out.dist = (this.cinema ? 42 : 58) * this.zoom;
      return out;
    }
    if (this.selected) {
      const group = this.planetGroups.get(this.selected);
      const def = PLANETS.find((p) => p.key === this.selected);
      if (group && def) {
        out.target.setFromMatrixPosition(group.matrixWorld);
        // A three-quarter view reveals the terminator and leaves room for the rings.
        out.az = Math.atan2(-out.target.z, -out.target.x) + 32 * DEG + this.dragAz + this.cameraSweep;
        out.el = (def.ringed ? -12 : 12) * DEG + this.dragEl;
        const distance = (def.ringed ? 10.5 : 7.8) * (this.cinema ? .82 : 1);
        out.dist = def.radius * (this.insertT >= 0 ? 3.2 : distance) * this.zoom;
        return out;
      }
    }
    if (this.navMode) {
      // look straight down the tilted plane's normal → perfectly circular starmap
      out.el = Math.asin(this.sysN.y) + this.dragEl * 0.3;
      out.az = Math.atan2(this.sysN.z, this.sysN.x) + this.dragAz * 0.3;
      out.dist = this.mapDist * this.zoom;
    } else {
      out.el = ORBIT_EL - this.drift.y * 1.2 * DEG + this.dragEl;
      out.az = ORBIT_AZ + this.drift.x * 1.5 * DEG + this.dragAz;
      if (this.cinema) {
        out.az += this.cameraSweep;
        out.el -= (.14 + .1 * Math.sin(this.cameraSweep * 2));
      }
      out.dist = this.fitDist * this.zoom * (this.cinema ? .82 : 1);
    }
    return out;
  }

  private loop = (now: number) => {
    if (this.disposed) return;
    // Moving the window between displays need not change its CSS dimensions.
    if (displayScale() !== this.renderer.getPixelRatio()) this.resize(this.w, this.h);
    const seconds = Math.max(0, (now - this.last) / 1000);
    const dt = Math.min(.1, seconds);
    this.last = now;
    const realTime = now / 1000;

    if (this.cinema && !this.dragging && !this.reduce) this.cameraSweep += dt * (this.selected ? .082 : .029);
    const moving = !this.selected && !this.navMode && !this.reduce;
    if (moving) this.elapsed += seconds;
    const orbitDays = INITIAL_ORBIT_DAYS + this.elapsed * ORBIT_DAYS_PER_SECOND;
    const spinDays = this.elapsed * SPIN_DAYS_PER_SECOND;
    this.sunUniforms.uTime.value = this.reduce ? 0 : realTime;
    this.starUniforms.uTime.value = this.reduce ? 0 : realTime;
    this.surfaces.cloudDrift.value = spinDays * .008;
    for (const def of PLANETS) {
      const p = scenePosition(def, orbitDays);
      this.planetGroups.get(def.key)!.position.set(p.x, p.y, p.z);
      this.planetMeshes.get(def.key)!.rotation.y = (spinDays / def.rotation) * Math.PI * 2;
    }
    if (this.moon) this.moon.rotation.y = (orbitDays / 27.32) * Math.PI * 2 + Math.PI / 2;
    this.mainBelt.visible = this.outerBelt.visible = !this.selected && !this.navMode;
    this.relay.group.visible = this.mainBelt.visible && !this.cinema;
    this.mainBelt.rotation.y = this.elapsed * .024;
    this.outerBelt.rotation.y = this.elapsed * .003;
    if (this.relay.group.visible) this.relay.update(this.elapsed);
    // hover/selected → dim the others (uDim lerps per planet)
    const anyActive = this.selected ?? this.hovered;
    for (const def of PLANETS) {
      const u = this.dimUniforms.get(def.key);
      if (u) u.value += ((anyActive && def.key !== anyActive ? 0.38 : 1) - u.value) * Math.min(1, dt * 7);
    }
    if (this.navPulse > 0) this.navPulse = Math.max(0, this.navPulse - dt * 1.1);
    if (this.fractureT > 0) this.fractureT = Math.max(0, this.fractureT - dt);
    this.starUniforms.uGlitch.value = this.fractureT > 0 ? this.fractureT / 0.14 : 0;
    if (this.tacGrid) {
      const m = this.tacGrid.material as THREE.LineBasicMaterial;
      m.opacity += (((this.navMode && !this.selected ? 0.15 : 0)) - m.opacity) * Math.min(1, dt * 3);
    }
    // sim grid: fade in on lock; grid band follows the shockwave radius
    this.simGridUniforms.uNav.value += (((this.navMode && !this.selected ? 1 : 0)) - this.simGridUniforms.uNav.value) * Math.min(1, dt * 2.2);
    this.simGridUniforms.uWave.value = this.navMode ? (this.pulseT >= 0 ? this.waveRadius() : -1) : -1;
    // future prediction dashed line
    for (const def of PLANETS) {
      const lag = def.period * 0.024;
      const fl = this.futures.get(def.key)!;
      const attr = fl.geometry.getAttribute("position") as THREE.BufferAttribute;
      for (let i = 0; i < 14; i++) {
        const p = scenePosition(def, orbitDays + lag * (i / 14) * (60 / ORBIT_DAYS_PER_SECOND));
        attr.setXYZ(i, p.x, p.y, p.z);
      }
      attr.needsUpdate = true;
      fl.computeLineDistances();
      const fm = fl.material as THREE.LineDashedMaterial;
      fm.opacity += ((this.navMode && !this.selected ? 0.5 : 0) - fm.opacity) * Math.min(1, dt * 4);
    }
    if (this.pulseT >= 0) {
      // Flash only as the scan crosses each orbit, never on every settled frame.
      const previousRadius = this.waveRadius();
      this.pulseT += dt;
      const radius = this.waveRadius();
      if (this.navMode) {
        for (const { key } of PLANETS) {
          const orbit = this.orbitRadiusOf(key);
          if (previousRadius < orbit && orbit <= radius) this.planetFlashes.set(key, 1);
        }
      }
      if (!this.pulseRing) {
        this.pulseRing = new THREE.Mesh(
          new THREE.RingGeometry(0.99, 1, 128),
          new THREE.MeshBasicMaterial({ color: 0xaee6ff, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false, blending: THREE.AdditiveBlending }),
        );
        this.pulseRing.rotation.x = -Math.PI / 2;
        this.sys.add(this.pulseRing);
      }
      const t = Math.min(1, this.pulseT / WAVE_DUR);
      this.pulseRing.scale.setScalar(waveRadiusAt(t));
    }
    if (this.insertT >= 0 && this.insertKey) {
      this.insertT += dt;
      const t = Math.min(this.insertT / 0.42, 1);
      const pp = this.project(this.insertKey);
      this.distortUniforms.uCenter.value.set(pp.x / this.w, 1 - pp.y / this.h);
      this.distortUniforms.uWave.value = t * 1.15;
      this.distortUniforms.uIntensity.value = Math.sin(Math.min(t * 1.25, 1) * Math.PI) * 0.9;
      this.bloomPass.strength = BLOOM_STRENGTH + Math.sin(t * Math.PI) * 0.6;
      if (t >= 1 && this.insertCb) {
        const cb = this.insertCb; this.insertCb = null; this.insertT = -1;
        cb({ x: pp.x, y: pp.y });
      }
    }
    if (this.pulseT >= 0 && this.pulseRing) {
      this.pulseRing.visible = !this.cinema;
      const t = Math.min(this.pulseT / WAVE_DUR, 1);
      (this.pulseRing.material as THREE.MeshBasicMaterial).opacity = 0.9 * Math.pow(1 - t, 1.6);
      if (t >= 1) { this.sys.remove(this.pulseRing); this.pulseRing.geometry.dispose(); this.pulseRing = undefined; this.pulseT = -1; }
    }
    this.sunGlows.forEach((sprite, i) => {
      const base = (i === 0 ? 0.48 + Math.sin(realTime * 1.257) * 0.025 : 0.073) + this.navPulse * (i === 0 ? 0.35 : 0.2);
      sprite.material.opacity += (base - sprite.material.opacity) * Math.min(1, dt * 8);
      const bs = (i === 0 ? 19 : 54) * (1 + this.navPulse * 0.9);
      sprite.scale.setScalar(sprite.scale.x + (bs - sprite.scale.x) * Math.min(1, dt * 8));
    });
    this.starUniforms.uDim.value += (((this.selected || this.navMode) ? 0.55 : 1) - this.starUniforms.uDim.value) * Math.min(1, dt * 4);
    for (const n of this.nebulae) n.material.rotation += dt * 0.004;
    for (const nn of this.nearNebulae) {
      nn.sp.position.x += nn.vx * dt;
      nn.sp.position.z += nn.vz * dt;
      nn.sp.position.y = nn.baseY + Math.sin(realTime * 0.05 + nn.phase) * 7;
      nn.sp.material.rotation -= dt * 0.007;
      if (Math.hypot(nn.sp.position.x, nn.sp.position.z) > 300) { nn.vx = -nn.vx; nn.vz = -nn.vz; }
    }
    // hover raycast (throttled to pointer position changes)
    const hits = this.pick();
    const hitKey = hits.find((h) => h.object.userData.key !== "sun")?.object.userData.key as PlanetKey | undefined;
    const nextHover = hitKey ?? null;
    if (nextHover !== this.hovered) this.callbacks.onHover(nextHover);

    // hover gravity lift
    for (const [key, group] of this.planetGroups) {
      const lift = key === this.selected || key === this.hovered ? 1.25 : 1.1;
      const sc = group.scale.x + (lift - group.scale.x) * Math.min(1, dt * 9);
      group.scale.setScalar(sc);
    }

    // orbit line emphasis
    for (const [key, line] of this.orbitLines) {
      const mat = line.material as THREE.LineBasicMaterial;
      line.visible = !this.cinema;
      const active = key === this.selected || key === (this.hovered ?? nextHover);
      mat.opacity += ((this.selected ? 0 : active ? 0.85 : this.navMode ? 0.37 : 0.13) - mat.opacity) * Math.min(1, dt * 8);
      mat.color.setHex(active ? (this.accentColors[key] ?? 0x42d9ff) : 0xa8ccec);
      const glow = this.planetGlows.get(key)!.material;
      const flash = this.planetFlashes.get(key) ?? 0;
      const brightness = this.selected || this.cinema ? 0 : (active ? 0.3 : 0.15) + 0.4 * flash;
      glow.opacity += (brightness - glow.opacity) * Math.min(1, dt * 8);
      if (flash > 0) this.planetFlashes.set(key, Math.max(0, flash - dt * 1.6));
    }

    // camera: exponential smoothing toward target pose (always interruptible)
    const goal = this.targetPose();
    const k = this.reduce ? 1 : 1 - Math.exp(-dt / (this.transitions <= 1 ? 0.32 : 0.2));
    this.pose.target.lerp(goal.target, k);
    this.pose.el += (goal.el - this.pose.el) * k;
    const turn = goal.az - this.pose.az;
    this.pose.az += Math.atan2(Math.sin(turn), Math.cos(turn)) * k;
    this.pose.dist += (goal.dist - this.pose.dist) * k;
    const { target, az, el, dist } = this.pose;
    const ce = Math.cos(el);
    const upGoal = this.navMode && !this.selected ? this.tmpV.copy(this.sysUp) : this.tmpV.set(0, 1, 0);
    this.upV.lerp(upGoal, k);
    this.camera.up.copy(this.upV).normalize();
    this.camera.position.set(
      target.x + dist * ce * Math.cos(az),
      target.y + dist * Math.sin(el),
      target.z + dist * ce * Math.sin(az),
    );
    this.camera.lookAt(target);

    // periodic idle energy pulse (every 7-10s in orbit mode)
    this.nextPulse -= dt;
    if (this.nextPulse <= 0 && moving && !this.cinema) {
      this.nextPulse = 7 + Math.random() * 3;
      if (this.pulseT < 0) this.pulseT = 0;
    }

    // wave → screen-space distortion uniforms; project the actual ring so the ripple hugs it
    this.distortion.enabled = this.bloomPass.enabled && !this.reduce && !this.cinema && (this.insertT >= 0 || this.pulseT >= 0);
    if (this.distortion.enabled && this.insertT < 0) {
      const c = this.center();
      const t = this.pulseT / WAVE_DUR;
      this.distortUniforms.uCenter.value.set(c.x / this.w, 1 - c.y / this.h);
      this.tmpV.set(waveRadiusAt(t), 0, 0).applyMatrix4(this.sys.matrixWorld).project(this.camera);
      const sx = this.tmpV.x * 0.5 + 0.5;
      const sy = -this.tmpV.y * 0.5 + 0.5;
      this.distortUniforms.uWave.value = Math.hypot((sx - c.x / this.w) * this.camera.aspect, sy - c.y / this.h);
      this.distortUniforms.uIntensity.value = (this.navMode && !this.selected ? 1 : 0.55) * (1 - t * 0.55);
    }
    const boost = this.navPulse * 0.5 + (this.fractureT > 0 ? 0.2 : 0);
    this.bloomPass.strength += (BLOOM_STRENGTH + boost - this.bloomPass.strength) * Math.min(1, dt * 8);

    // Shed full-screen effects under load without blurring the entire scene.
    if (this.bloomPass.enabled) {
      this.fpsAcc += dt;
      this.fpsN += 1;
      if (this.fpsAcc > 3) {
        if (this.fpsN / this.fpsAcc < 42) {
          this.bloomPass.enabled = false;
          this.distortion.enabled = false;
          void import("../../app/motionTier").then((m) => m.setMotionTier("standard"));
        }
        this.fpsAcc = 0;
        this.fpsN = 0;
      }
    }
    this.composer.render();
    this.raf = requestAnimationFrame(this.loop);
  };
}

export const ACCENTS: Record<string, number> = {
  cyan: 0x42d9ff,
  violet: 0x9b7cff,
  ice: 0x7dd3fc,
  green: 0x34d399,
  amber: 0xffb454,
};
