import type { CSSProperties } from "react";
import type { SceneDef } from "./scenes";

export default function PlanetBadge({ scene }: { scene: SceneDef }) {
  const file = scene.id === "earth" ? "earth_daymap" : scene.id === "venus" ? "venus_atmosphere" : scene.id;
  return <span className="planet-badge" aria-hidden="true" data-body={scene.id}
    style={{ "--identity": scene.accent, "--terrain": scene.id === "sun"
      ? "radial-gradient(circle at 40% 38%, #fffde8, #ffd477 50%, #f57e19)" : `url("/planets/${file}.jpg")` } as CSSProperties} />;
}
