// @vitest-environment node
import { describe, expect, test } from "vitest";
import {
  EMPTY_FILTER, factId, factProvenance, filterFacts, filterOptions, memoryMap,
} from "../src/workspaces/jupiter/jupiterMemory";
import type { FactRecordSummary, MotifSummary } from "../src/types/service";

const fact = (category: string, key: string, value: string, extra: Partial<FactRecordSummary> = {}): FactRecordSummary => ({
  category, key, value, scope: "user", evidenceId: "ev", sourceKind: "manual",
  sourceRef: "", revision: 1, createdAt: "t", ...extra,
});

const motif = (id: string): MotifSummary => ({
  motifId: id, text: `探索 ${id}`, source: "user", status: "resolved",
  assignedTaskId: `task-${id}`, resolutionRunId: `run-${id}`,
  resolutionSessionId: "sess-pluto", resolution: "结论",
  createdAt: "t", updatedAt: "t",
});

describe("fact identity + filters", () => {
  const facts = [
    fact("preference", "code_style", "简洁直接", { scope: "user" }),
    fact("motif", "m-1", "已确认的结论", { sourceKind: "motif", sourceRef: "m-1" }),
    fact("session", "tmp", "临时值", { scope: "session" }),
  ];

  test("factId uses the durable identity", () => {
    expect(factId(facts[1])).toBe("user:motif:m-1");
  });

  test("q matches content, not only category/key", () => {
    expect(filterFacts(facts, { ...EMPTY_FILTER, q: "结论" })).toEqual([facts[1]]);
    expect(filterFacts(facts, { ...EMPTY_FILTER, q: "session" })).toEqual([facts[2]]);
  });

  test("scope/category/source filters compose", () => {
    expect(filterFacts(facts, { ...EMPTY_FILTER, scope: "session" })).toEqual([facts[2]]);
    expect(filterFacts(facts, { ...EMPTY_FILTER, category: "preference" })).toEqual([facts[0]]);
    expect(filterFacts(facts, { ...EMPTY_FILTER, sourceKind: "motif" })).toEqual([facts[1]]);
    expect(filterFacts(facts, { q: "", scope: "user", category: "motif", sourceKind: "motif" })).toEqual([facts[1]]);
  });

  test("options derive only from loaded records", () => {
    expect(filterOptions(facts)).toEqual({
      scopes: ["session", "user"],
      categories: ["motif", "preference", "session"],
      sourceKinds: ["manual", "motif"],
    });
  });
});

describe("provenance", () => {
  test("motif source resolves to the real motif record", () => {
    const f = fact("motif", "m-1", "v", { sourceKind: "motif", sourceRef: "m-1" });
    expect(factProvenance(f, [motif("m-1")])).toEqual({ kind: "motif", motif: motif("m-1") });
  });

  test("motif source that no longer resolves is marked missing, not hidden", () => {
    const f = fact("motif", "m-gone", "v", { sourceKind: "motif", sourceRef: "m-gone" });
    expect(factProvenance(f, [])).toEqual({ kind: "missing", sourceKind: "motif", sourceRef: "m-gone" });
  });

  test("other source kinds report the raw reference without inventing a link", () => {
    const f = fact("preference", "p", "v", { sourceKind: "user_statement", sourceRef: "sess-9" });
    expect(factProvenance(f, [])).toEqual({ kind: "other", sourceKind: "user_statement", sourceRef: "sess-9" });
  });
});

describe("memoryMap", () => {
  const facts = [
    fact("preference", "a", "va"),
    fact("motif", "m-1", "v1", { sourceKind: "motif", sourceRef: "m-1" }),
    fact("motif", "m-2", "v2", { sourceKind: "motif", sourceRef: "m-2" }),
    fact("project", "stack", "vs"),
  ];
  const motifs = [motif("m-1")];

  test("clusters group by category", () => {
    const map = memoryMap(facts, null, motifs);
    expect(map.clusters.map((c) => c.category)).toEqual(["motif", "preference", "project"]);
    expect(map.clusters[0].nodes).toHaveLength(2);
    expect(map.focus.nodes).toEqual([]);
  });

  test("selected motif fact focuses fact → motif → evidence run", () => {
    const map = memoryMap(facts, facts[1], motifs);
    expect(map.focus.nodes.map((n) => n.kind)).toEqual(["fact", "motif", "run"]);
    expect(map.focus.nodes[2].runId).toBe("run-m-1");
    expect(map.focus.nodes[2].sessionId).toBe("sess-pluto");
    expect(map.focus.edges.map((e) => e.label)).toEqual(["from-motif", "evidence-run"]);
  });

  test("a motif fact whose motif is unresolved gets no invented edges", () => {
    const map = memoryMap(facts, facts[2], motifs);
    expect(map.focus.nodes.map((n) => n.kind)).toEqual(["fact"]);
    expect(map.focus.edges).toEqual([]);
  });

  test("a non-motif fact gets no edges", () => {
    const map = memoryMap(facts, facts[0], motifs);
    expect(map.focus.edges).toEqual([]);
  });
});
