import type { FactRecordSummary, MotifSummary } from "../../types/service";

/** Jupiter memory model — fact identity, filtering and provenance derived
 *  from the same records the list shows. The star map renders from
 *  `memoryMap`; edges exist only where a recorded reference resolves. */

/** Durable identity of one fact — user/scope/category/key, not object refs. */
export function factId(f: FactRecordSummary): string {
  return `${f.scope}:${f.category}:${f.key}`;
}

export interface FactFilter {
  q: string;
  scope: string;
  category: string;
  sourceKind: string;
}

export const EMPTY_FILTER: FactFilter = { q: "", scope: "", category: "", sourceKind: "" };

export function filterFacts(facts: FactRecordSummary[], filter: FactFilter): FactRecordSummary[] {
  const q = filter.q.trim();
  return facts.filter((f) =>
    (!filter.scope || f.scope === filter.scope)
    && (!filter.category || f.category === filter.category)
    && (!filter.sourceKind || f.sourceKind === filter.sourceKind)
    && (!q || `${f.scope} ${f.category} ${f.key} ${f.value}`.includes(q)));
}

export function filterOptions(facts: FactRecordSummary[]) {
  const uniq = (values: string[]) => [...new Set(values.filter(Boolean))].sort();
  return {
    scopes: uniq(facts.map((f) => f.scope)),
    categories: uniq(facts.map((f) => f.category)),
    sourceKinds: uniq(facts.map((f) => f.sourceKind)),
  };
}

/** What a selected fact's recorded source resolves to. Only the motif
 *  source kind has a resolver (the Pluto motif record); other kinds show
 *  their raw reference without pretending a link exists. */
export type Provenance =
  | { kind: "motif"; motif: MotifSummary }
  | { kind: "missing"; sourceKind: string; sourceRef: string }
  | { kind: "other"; sourceKind: string; sourceRef: string };

export function factProvenance(f: FactRecordSummary, motifs: MotifSummary[]): Provenance {
  if (f.sourceKind === "motif" && f.sourceRef) {
    const motif = motifs.find((m) => m.motifId === f.sourceRef);
    if (motif) return { kind: "motif", motif };
    return { kind: "missing", sourceKind: f.sourceKind, sourceRef: f.sourceRef };
  }
  return { kind: "other", sourceKind: f.sourceKind, sourceRef: f.sourceRef };
}

export interface MapNode {
  id: string;
  kind: "fact" | "motif" | "run";
  label: string;
  fact?: FactRecordSummary;
  motif?: MotifSummary;
  runId?: string;
  sessionId?: string;
}

export interface MapEdge {
  from: string;
  to: string;
  label: "from-motif" | "evidence-run";
}

export interface MemoryMap {
  /** Category name → the fact nodes grouped under it. */
  clusters: { category: string; nodes: MapNode[] }[];
  /** Nodes and edges for the selected fact's provenance chain — may be empty. */
  focus: { nodes: MapNode[]; edges: MapEdge[] };
}

/** Builds the star map: facts clustered by category, plus the selected
 *  fact's provenance chain (fact → motif → evidence run). Edges are drawn
 *  only from recorded references that resolve — never inferred. */
export function memoryMap(
  facts: FactRecordSummary[],
  selected: FactRecordSummary | null,
  motifs: MotifSummary[],
): MemoryMap {
  const byCategory = new Map<string, MapNode[]>();
  for (const f of facts) {
    const node: MapNode = { id: factId(f), kind: "fact", label: `${f.category}:${f.key}`, fact: f };
    const bucket = byCategory.get(f.category) ?? [];
    bucket.push(node);
    byCategory.set(f.category, bucket);
  }
  const clusters = [...byCategory.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([category, nodes]) => ({ category, nodes }));

  const focus: MemoryMap["focus"] = { nodes: [], edges: [] };
  if (selected) {
    focus.nodes.push({ id: factId(selected), kind: "fact", label: `${selected.category}:${selected.key}`, fact: selected });
    const prov = factProvenance(selected, motifs);
    if (prov.kind === "motif") {
      const motifNode: MapNode = { id: `motif:${prov.motif.motifId}`, kind: "motif", label: prov.motif.text, motif: prov.motif };
      focus.nodes.push(motifNode);
      focus.edges.push({ from: factId(selected), to: motifNode.id, label: "from-motif" });
      if (prov.motif.resolutionRunId) {
        const runNode: MapNode = {
          id: `run:${prov.motif.resolutionRunId}`,
          kind: "run",
          label: prov.motif.resolutionRunId,
          runId: prov.motif.resolutionRunId,
          sessionId: prov.motif.resolutionSessionId,
        };
        focus.nodes.push(runNode);
        focus.edges.push({ from: motifNode.id, to: runNode.id, label: "evidence-run" });
      }
    }
  }
  return { clusters, focus };
}
