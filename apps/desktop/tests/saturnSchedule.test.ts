import { describe, expect, it } from "vitest";
import {
  DEFAULT_FORM, formToTrigger, triggerLabel, triggerToForm,
} from "../src/app/saturnSchedule";

describe("formToTrigger", () => {
  it("builds an interval trigger from minutes", () => {
    expect(formToTrigger({ ...DEFAULT_FORM, minutes: "30" }))
      .toEqual({ kind: "interval", seconds: 1800 });
  });
  it("rejects invalid forms", () => {
    expect(formToTrigger({ ...DEFAULT_FORM, minutes: "0" })).toBeNull();
    expect(formToTrigger({ ...DEFAULT_FORM, kind: "daily", time: "abc" })).toBeNull();
    expect(formToTrigger({ ...DEFAULT_FORM, kind: "weekly", weekdays: [] })).toBeNull();
  });
  it("builds calendar triggers with local tz", () => {
    const daily = formToTrigger({ ...DEFAULT_FORM, kind: "daily", time: "09:30" });
    expect(daily).toMatchObject({ kind: "daily", time: "09:30" });
    const weekly = formToTrigger({ ...DEFAULT_FORM, kind: "weekly", time: "18:00", weekdays: [5, 1] });
    expect(weekly).toMatchObject({ kind: "weekly", weekdays: [1, 5] });
  });
  it("round-trips through triggerToForm", () => {
    const form = triggerToForm({ kind: "weekly", time: "18:00", tz: "UTC", weekdays: [1, 5] }, 604800);
    expect(form).toMatchObject({ kind: "weekly", time: "18:00", weekdays: [1, 5] });
    expect(formToTrigger(form)).toMatchObject({ kind: "weekly", weekdays: [1, 5] });
  });
});

describe("triggerLabel", () => {
  const base = { trigger: null, intervalSeconds: 0 };
  it("labels intervals", () => {
    expect(triggerLabel({ ...base, intervalSeconds: 3600 })).toMatch(/1/);
    expect(triggerLabel({ ...base, trigger: { kind: "interval", seconds: 120 }, intervalSeconds: 120 })).toMatch(/2/);
  });
  it("labels calendar rules", () => {
    expect(triggerLabel({ ...base, trigger: { kind: "daily", time: "09:00", tz: "UTC" } })).toContain("09:00");
    expect(triggerLabel({ ...base, trigger: { kind: "weekdays", time: "09:00", tz: "UTC" } })).toContain("09:00");
    const weekly = triggerLabel({ ...base, trigger: { kind: "weekly", time: "18:00", tz: "UTC", weekdays: [1, 5] } });
    expect(weekly).toContain("18:00");
  });
});

it("preserves sub-minute precision and the recorded time zone on edits", () => {
  for (const seconds of [1, 30, 90, 3900]) {
    expect(formToTrigger(triggerToForm(null, seconds))).toEqual({ kind: "interval", seconds });
  }
  expect(triggerLabel({ trigger: null, intervalSeconds: 90 })).toContain("90");
  const daily = { kind: "daily" as const, time: "10:45", tz: "Pacific/Chatham" };
  expect(formToTrigger(triggerToForm(daily, 0))).toEqual(daily);
});
