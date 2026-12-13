import type { CSSProperties, ReactNode } from "react";
import type { SceneDef } from "../app/scenes";

export function WorkspaceFrame({ scene, children }: { scene: SceneDef; children: ReactNode }) {
  return (
    <div className="ws-root" data-planet={scene.id} style={{ "--identity": scene.accent } as CSSProperties}>
      <div className="ws-canvas">{children}</div>
    </div>
  );
}
