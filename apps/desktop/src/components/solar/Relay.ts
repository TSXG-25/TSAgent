import * as THREE from "three";
import { PLANETS, type PlanetKey } from "./orbits";

const SAMPLES = 256;
const FLIGHT = 2.6;
const CYCLE = FLIGHT + 1.2;

function arc(pixelRatio: THREE.IUniform<number>) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array((SAMPLES + 1) * 3), 3));
  geometry.setAttribute("phase", new THREE.Float32BufferAttribute(Array.from({ length: SAMPLES + 1 }, (_, i) => i / SAMPLES), 1));
  const material = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    uniforms: { pixelRatio, head: { value: 0 }, tint: { value: new THREE.Color() } },
    vertexShader: `
      attribute float phase;
      uniform float head;
      uniform float pixelRatio;
      varying float intensity;
      void main() {
        float delta = head - phase;
        float tail = smoothstep(-.012, .005, delta) * (1. - smoothstep(0., .28, delta));
        float core = 1. - smoothstep(0., .018, abs(delta));
        intensity = .07 + .4 * tail + .85 * core;
        vec4 mv = modelViewMatrix * vec4(position, 1.);
        gl_PointSize = (2. + 3. * tail + 8. * core) * pixelRatio * 170. / -mv.z;
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      varying float intensity;
      uniform vec3 tint;
      void main() {
        float r = length(gl_PointCoord - .5);
        float a = 1. - smoothstep(.0, .5, r);
        gl_FragColor = vec4(mix(tint, vec3(1.), max(0., intensity - .55)), a * intensity);
      }`,
  });
  const points = new THREE.Points(geometry, material);
  points.name = "relay-signal";
  points.frustumCulled = false;
  return points;
}

/** Follow both endpoints as the planets move during transmission. */
export class Relay {
  readonly group = new THREE.Group();
  readonly pixelRatio = { value: 1 };
  private readonly signal = arc(this.pixelRatio);
  private readonly path = new THREE.QuadraticBezierCurve3();
  private readonly pulse = new THREE.Mesh(
    new THREE.RingGeometry(.96, 1, 80),
    new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending }),
  );
  private readonly point = new THREE.Vector3();

  constructor(private planets: Map<PlanetKey, THREE.Group>, private colors: Record<string, number>) {
    this.pulse.rotation.x = Math.PI / 2;
    this.group.add(this.signal, this.pulse);
  }

  update(seconds: number) {
    const cycle = Math.floor(seconds / CYCLE);
    const age = seconds - cycle * CYCLE;
    const target = PLANETS[(cycle * 5 + 5) % PLANETS.length];
    const destination = this.planets.get(target.key)!;
    const { v0, v1, v2 } = this.path;
    if (cycle % 2 === 0) v0.copy(this.planets.get(PLANETS[(cycle * 5 + 4) % PLANETS.length].key)!.position);
    else v0.set(0, 0, 0);
    v2.copy(destination.position);
    v1.lerpVectors(v0, v2, .5);
    v1.y += 6 + v0.distanceTo(v2) * .39;

    this.signal.visible = age < FLIGHT + .7;
    const positions = this.signal.geometry.getAttribute("position");
    for (let i = 0; i <= SAMPLES; i++) {
      this.path.getPoint(i / SAMPLES, this.point);
      positions.setXYZ(i, this.point.x, this.point.y, this.point.z);
    }
    positions.needsUpdate = true;
    this.signal.material.uniforms.head.value = age / FLIGHT;
    this.signal.material.uniforms.tint.value.setHex(this.colors[target.key]);
    const arrival = age - FLIGHT;
    this.pulse.visible = arrival >= 0 && arrival < 1;
    if (this.pulse.visible) {
      this.pulse.position.copy(v2);
      this.pulse.scale.setScalar(target.radius * destination.scale.x + 1 + arrival * 7);
      this.pulse.material.color.copy(this.signal.material.uniforms.tint.value);
      this.pulse.material.opacity = .92 * (1 - arrival) ** 2;
    }
  }
}
