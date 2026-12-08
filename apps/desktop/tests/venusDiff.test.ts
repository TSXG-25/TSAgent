import { describe, expect, test } from "vitest";
import { diffLines } from "../src/workspaces/venus/venusDiff";

describe("diffLines", () => {
  test("identical texts are all same", () => {
    const lines = diffLines("a\nb\nc", "a\nb\nc");
    expect(lines.every((l) => l.kind === "same")).toBe(true);
    expect(lines).toHaveLength(3);
  });

  test("pure insertion produces add lines only", () => {
    const lines = diffLines("a\nc", "a\nb\nc");
    expect(lines.filter((l) => l.kind === "add").map((l) => l.text)).toEqual(["b"]);
    expect(lines.filter((l) => l.kind === "del")).toHaveLength(0);
  });

  test("change shows del then add around shared anchors", () => {
    const lines = diffLines("a\nold\nc", "a\nnew\nc");
    const kinds = lines.map((l) => l.kind);
    expect(kinds).toEqual(["same", "del", "add", "same"]);
  });

  test("empty old side diffs as all adds", () => {
    const lines = diffLines("", "x\ny");
    expect(lines.every((l) => l.kind === "add")).toBe(true);
  });
});
