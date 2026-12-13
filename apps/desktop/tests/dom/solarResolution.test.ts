// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { Points, Sprite, Vector2, Vector3 } from "three";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { PLANETS, INITIAL_ORBIT_DAYS, scenePosition } from "../../src/components/solar/orbits";
import { SolarScene } from "../../src/components/solar/SolarScene";

// Exercise the scene and actual postprocessing buffers without requiring a GPU.
vi.mock("three", async (load) => ({
  ...await load<typeof import("three")>(),
  WebGLRenderer: class {
    domElement = document.createElement("canvas");
    scale = 1;
    getSize() { return new Vector2(300, 150); }
    getPixelRatio() { return this.scale; }
    setDrawingBufferSize(width: number, height: number, scale: number) {
      this.scale = scale;
      this.domElement.width = width * scale;
      this.domElement.height = height * scale;
    }
    dispose() {}
  },
}));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function setup() {
  vi.stubGlobal("devicePixelRatio", 2);
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  let frame: FrameRequestCallback;
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => { frame = cb; return 1; });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    createRadialGradient: () => ({ addColorStop() {} }), fillRect() {},
  } as unknown as CanvasRenderingContext2D);
  const render = vi.spyOn(EffectComposer.prototype, "render").mockImplementation(() => {});
  const mount = document.createElement("div");
  const scene = new SolarScene(mount, {
    onHover: vi.fn(), onSelect: vi.fn(), onSun: vi.fn(), onSunDbl: vi.fn(), onEmpty: vi.fn(),
  }, {});
  scene.resize(820, 560);
  scene.setNav(true);
  const start = performance.now();
  const tick = (ms: number) => frame!(start + ms);
  tick(0);
  const composer = render.mock.contexts[0] as EffectComposer;
  const world = composer.passes.find(p => p instanceof RenderPass)!.scene;
  return { scene, mount, tick, composer, world };
}

test("slow frames shed bloom without lowering pixel density, even after a display change", async () => {
  const { scene, mount, tick, composer, world } = setup();
  try {
    for (let i = 1; i <= 80; i++) tick(i * 40);
    await vi.dynamicImportSettled();
    const canvas = mount.querySelector("canvas")!;
    expect(composer.passes.find(p => p instanceof UnrealBloomPass)?.enabled).toBe(false);
    world.traverse(obj => {
      if (obj instanceof Sprite) expect(obj.material.opacity).toBeLessThanOrEqual(1);
    });
    expect([canvas.width, canvas.height]).toEqual([1640, 1120]);
    expect([composer.readBuffer.width, composer.readBuffer.height]).toEqual([1640, 1120]);
    vi.stubGlobal("devicePixelRatio", 1);
    tick(3240);
    expect([canvas.width, canvas.height]).toEqual([820, 560]);
    expect([composer.writeBuffer.width, composer.writeBuffer.height]).toEqual([820, 560]);
  } finally {
    scene.dispose();
  }
});

test("one second advances orbits by seven days and signed spins by half a day", () => {
  const { scene, tick, world } = setup();
  try {
    scene.setNav(false);
    tick(1000);
    for (const planet of PLANETS) {
      const group = world.getObjectByName(planet.key)!;
      const expected = scenePosition(planet, INITIAL_ORBIT_DAYS + 7);
      expect(group.position.distanceTo(new Vector3(expected.x, expected.y, expected.z))).toBeLessThan(1e-8);
      expect(group.children[0].children[0].rotation.y).toBeCloseTo(Math.PI / planet.rotation, 8);
    }
    const belts = world.getObjectsByProperty("name", "asteroids");
    expect(belts).toHaveLength(2);
    expect(belts.every(b => b.visible && b.rotation.y > 0)).toBe(true);
    scene.setSelected("earth");
    tick(1500);
    expect(belts.every(b => !b.visible)).toBe(true);
    tick(2000);
    expect(world.getObjectByName("jupiter")!.visible).toBe(false);
    expect(world.getObjectByName("relay-signal")!.parent!.visible).toBe(false);
    scene.setSelected(null);
    tick(2000);
    expect(world.getObjectByName("jupiter")!.visible).toBe(true);
    const earth = PLANETS.find(p => p.key === "earth")!;
    expect(world.getObjectByName("earth")!.position.x).toBeCloseTo(scenePosition(earth, INITIAL_ORBIT_DAYS + 7).x);
  } finally {
    scene.dispose();
  }
});

test("the signal follows both the moving source and its destination through arrival", () => {
  const { scene, tick, world } = setup();
  try {
    scene.setNav(false);
    const arc = world.getObjectByName("relay-signal") as Points;
    const source = world.getObjectByName("jupiter")!;
    const saturn = world.getObjectByName("saturn")!;
    const start = saturn.position.clone();
    for (const time of [500, 1800, 2600]) {
      tick(time);
      const points = arc.geometry.getAttribute("position");
      expect(new Vector3().fromBufferAttribute(points, 0).distanceTo(source.position)).toBeLessThan(1e-5);
      expect(new Vector3().fromBufferAttribute(points, points.count - 1).distanceTo(saturn.position)).toBeLessThan(1e-5);
    }
    expect(saturn.position.distanceTo(start)).toBeGreaterThan(.1);
  } finally {
    scene.dispose();
  }
});

test("cinema keeps the asteroid belts but removes guides and signals", () => {
  const { scene, tick, world } = setup();
  try {
    scene.setNav(false);
    scene.setCinema(true);
    tick(100);
    const guides = world.getObjectsByProperty("type", "LineLoop");
    expect(guides.length).toBeGreaterThan(0);
    expect(guides.every(line => !line.visible)).toBe(true);
    expect(world.getObjectByName("asteroids")!.visible).toBe(true);
    expect(world.getObjectByName("relay-signal")!.parent!.visible).toBe(false);
    scene.setCinema(false);
    tick(200);
    expect(guides.every(line => line.visible)).toBe(true);
  } finally {
    scene.dispose();
  }
});
