import { t } from "./i18n";
import type { ScheduleSummary, ScheduleTrigger } from "../types/service";

/** New schedules use the local zone. Edits retain the schedule's zone. */

export const LOCAL_TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;

export interface TriggerForm {
  kind: ScheduleTrigger["kind"];
  minutes: string;
  time: string;
  weekdays: number[];
  tz: string;
}

export const DEFAULT_FORM: TriggerForm = { kind: "interval", minutes: "60", time: "09:00", weekdays: [1], tz: LOCAL_TZ };

export function triggerToForm(trigger: ScheduleTrigger | null, intervalSeconds: number): TriggerForm {
  if (!trigger || trigger.kind === "interval") {
    return { ...DEFAULT_FORM, minutes: String((trigger?.seconds ?? intervalSeconds) / 60) };
  }
  return {
    kind: trigger.kind,
    minutes: DEFAULT_FORM.minutes,
    tz: trigger.tz ?? LOCAL_TZ,
    time: trigger.time ?? "09:00",
    weekdays: trigger.weekdays?.length ? [...trigger.weekdays] : [1],
  };
}

/** Returns the wire trigger, or null when the form is invalid. */
export function formToTrigger(form: TriggerForm): ScheduleTrigger | null {
  if (form.kind === "interval") {
    const seconds = Math.round(Number(form.minutes) * 60);
    return seconds > 0 ? { kind: "interval", seconds } : null;
  }
  if (!/^\d{1,2}:\d{2}$/.test(form.time)) return null;
  if (form.kind === "weekly" && form.weekdays.length === 0) return null;
  return {
    kind: form.kind,
    time: form.time,
    tz: form.tz,
    ...(form.kind === "weekly" ? { weekdays: [...form.weekdays].sort() } : {}),
  };
}

export function triggerLabel(s: Pick<ScheduleSummary, "trigger" | "intervalSeconds">): string {
  const tr = s.trigger;
  if (!tr || tr.kind === "interval") {
    const n = tr?.seconds ?? s.intervalSeconds;
    if (n % 86400 === 0) return t("sat.every-days", { n: n / 86400 });
    if (n % 3600 === 0) return t("sat.every-hours", { n: n / 3600 });
    if (n % 60 === 0) return t("sat.every-minutes", { n: n / 60 });
    return t("sat.every-seconds", { n });
  }
  const at = tr.time ?? "";
  if (tr.kind === "daily") return t("sat.every-day-at", { at });
  if (tr.kind === "weekdays") return t("sat.weekdays-at", { at });
  return t("sat.weekly-at", { days: (tr.weekdays ?? []).map(weekdayLabel).join(" "), at });
}

export function weekdayLabel(day: number): string {
  return t(`sat.dow.${day}` as "sat.dow.0");
}

export function fireKindLabel(kind: string): string {
  return kind === "manual" ? t("sat.fire-manual") : t("sat.fire-scheduled");
}

export function fireStatusLabel(status: string): string {
  const key = `sat.fire-status.${status}` as "sat.fire-status.RUNNING";
  return t(key);
}
