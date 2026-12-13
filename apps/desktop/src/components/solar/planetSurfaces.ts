import * as THREE from "three";
import type { PlanetKey } from "./orbits";

// Local equirectangular maps. See public/planets/CREDITS.md.
const atmosphere: Record<PlanetKey | "moon", number> = {
  mercury: 0x000000, venus: 0xffe0b0, earth: 0x559eff, mars: 0xd97a4a,
  jupiter: 0xeec493, saturn: 0xf6dda8, uranus: 0x8fd8e0, neptune: 0x6090ff,
  pluto: 0x908077, moon: 0x000000,
};

const vertexShader = /* glsl */ `
  varying vec2 vUv;
  varying vec3 vNormal;
  varying vec3 vWorld;
  varying vec3 vCenter;
  varying vec3 vAxis;
  varying float vRadius;
  void main() {
    vUv = uv;
    vWorld = (modelMatrix * vec4(position, 1.)).xyz;
    vCenter = modelMatrix[3].xyz;
    vNormal = normalize((vec4(normalMatrix * normal, 0.) * viewMatrix).xyz);
    vAxis = normalize(modelMatrix[1].xyz);
    vRadius = length(modelMatrix[0].xyz);
    gl_Position = projectionMatrix * viewMatrix * vec4(vWorld, 1.);
  }
`;

// One radial coordinate for Saturn's rings and their shadow on the globe.
const ringProfile = /* glsl */ `
  uniform sampler2D uRing;
  vec4 ringAt(float r) {
    float t = (r - 1.18) / (2.31 - 1.18);
    vec4 band = texture2D(uRing, vec2(t, 0.5));
    band.a *= smoothstep(0., .04, t) * (1. - smoothstep(.97, 1., t));
    return band;
  }
`;

const surfaceShader = /* glsl */ `
  uniform sampler2D uSurface;
  uniform vec3 uAtmos;
  uniform float uDim;
  varying vec2 vUv;
  varying vec3 vNormal;
  varying vec3 vWorld;
  varying vec3 vCenter;
  varying vec3 vAxis;
  varying float vRadius;
  #ifdef EARTH
    uniform sampler2D uClouds;
    uniform sampler2D uNight;
    uniform float uCloudDrift;
  #endif
  #ifdef SATURN
    ${ringProfile}
  #endif
  void main() {
    vec3 n = normalize(vNormal);
    vec3 sun = normalize(-vWorld);
    vec3 eye = normalize(cameraPosition - vWorld);
    float incidence = dot(n, sun);
    float day = smoothstep(-.12, .19, incidence);
    float diffuse = max(incidence, 0.);
    float rim = pow(1. - clamp(dot(n, eye), 0., 1.), 3.);
    vec3 base = texture2D(uSurface, vUv).rgb;
    #ifdef PLUTO
      // New Horizons imaged only part of the globe.
      vec2 terrainUV = vec2(.5, .55) + .11 * cos(vUv * vec2(12.566, 9.425));
      base = mix(texture2D(uSurface, terrainUV).rgb * .65, base, smoothstep(.004, .045, base.r));
    #endif
    vec3 emission = vec3(0.);
    #ifdef EARTH
      vec2 uv = vUv + vec2(uCloudDrift, 0.);
      float cloud = texture2D(uClouds, uv).r;
      float shadow = texture2D(uClouds, uv + vec2(.0018, -.001)).r;
      float sea = smoothstep(.005, .075, base.b - base.r);
      float glint = pow(max(dot(reflect(-sun, n), eye), 0.), 60.);
      base = mix(base * (1. - shadow * .45) + sea * glint * vec3(.55, .68, .8),
                 vec3(.96, .98, 1.), cloud * .9);
      emission = texture2D(uNight, vUv).rgb * (1. - day) * (1. - cloud) * 1.35;
    #endif
    #ifdef SATURN
      vec3 p = (vWorld - vCenter) / vRadius;
      float tilt = dot(sun, vAxis);
      float t = -dot(p, vAxis) / (abs(tilt) < .001 ? .001 : tilt);
      if (t > 0.) diffuse *= 1. - .72 * ringAt(length(p + sun * t)).a;
    #endif
    // Cool indirect light on the night side and warm sunlight across the terminator.
    vec3 ambient = vec3(.026, .036, .059);
    vec3 direct = vec3(1.42, 1.32, 1.21) * pow(diffuse, .88);
    vec3 color = base * (ambient + direct) + emission;
    color += uAtmos * rim * (.08 + .55 * day + .46 * (1. - abs(incidence)));
    gl_FragColor = vec4(color * uDim, 1.);
  }
`;

const ringShader = /* glsl */ `
  ${ringProfile}
  uniform float uDim;
  varying vec3 vWorld;
  varying vec3 vCenter;
  varying vec3 vNormal;
  varying float vRadius;
  void main() {
    vec3 p = (vWorld - vCenter) / vRadius;
    vec3 sun = normalize(-vWorld);
    vec4 band = ringAt(length(p));
    float separation = length(p + sun * max(0., -dot(p, sun)));
    float shadow = smoothstep(.91, 1.02, separation);
    float lighting = .52 + .75 * abs(dot(normalize(vNormal), sun));
    gl_FragColor = vec4(band.rgb * lighting * mix(.13, 1., shadow) * uDim, band.a);
  }
`;

export class PlanetSurfaces {
  private readonly loader = new THREE.TextureLoader();
  private readonly textures: THREE.Texture[] = [];
  private readonly rings = this.load("saturn_ring_alpha.png");
  readonly cloudDrift = { value: 0 };

  private load(file: string, color = true) {
    const map = this.loader.load(`/planets/${file}`);
    if (color) map.colorSpace = THREE.SRGBColorSpace;
    // The ring profile is sampled along one axis only. Use isotropic mipmaps
    // so the narrow bands stay smooth at grazing angles.
    if (file !== "saturn_ring_alpha.png") {
      map.wrapS = THREE.RepeatWrapping;
      map.anisotropy = 4;
    }
    this.textures.push(map);
    return map;
  }

  globe(key: PlanetKey | "moon", dim: THREE.IUniform<number>) {
    const file = key === "earth" ? "earth_daymap" : key === "venus" ? "venus_atmosphere" : key;
    const uniforms: Record<string, THREE.IUniform> = {
      uSurface: { value: this.load(`${file}.jpg`) },
      uAtmos: { value: new THREE.Color(atmosphere[key]) },
      uDim: dim,
    };
    if (key === "earth") {
      uniforms.uClouds = { value: this.load("earth_clouds.jpg", false) };
      uniforms.uNight = { value: this.load("earth_nightmap.jpg") };
      uniforms.uCloudDrift = this.cloudDrift;
    }
    if (key === "saturn") uniforms.uRing = { value: this.rings };
    return new THREE.ShaderMaterial({
      vertexShader, fragmentShader: surfaceShader, uniforms,
      defines: key === "earth" || key === "saturn" || key === "pluto" ? { [key.toUpperCase()]: 1 } : {},
    });
  }

  ring(radius: number, dim: THREE.IUniform<number>) {
    const ring = new THREE.Mesh(
      new THREE.RingGeometry(1.18, 2.31, 256),
      new THREE.ShaderMaterial({
        vertexShader, fragmentShader: ringShader,
        uniforms: { uRing: { value: this.rings }, uDim: dim },
        transparent: true, side: THREE.DoubleSide, depthWrite: false, forceSinglePass: true,
      }),
    );
    ring.rotation.x = Math.PI / 2;
    ring.scale.setScalar(radius);
    return ring;
  }

  dispose() {
    for (const texture of this.textures) texture.dispose();
  }
}
