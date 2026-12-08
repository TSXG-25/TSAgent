/** Cross-workstation open targets — one workstation asks another to open a
 *  specific record (e.g. Pluto → Jupiter fact, Jupiter → Pluto motif).
 *  A single module-level pending slot: the source sets it, then navigates;
 *  the target workspace consumes it once its data is loaded. */
export type OpenTarget =
  | { planet: "jupiter"; kind: "fact"; scope: string; category: string; key: string; view?: "list" | "map" }
  | { planet: "pluto"; kind: "motif"; motifId: string };

let pending: OpenTarget | null = null;

export function setOpenTarget(t: OpenTarget): void {
  pending = t;
}

/** Returns and clears the pending target — the consuming workspace owns it. */
export function takeOpenTarget(): OpenTarget | null {
  const t = pending;
  pending = null;
  return t;
}
