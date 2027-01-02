import { t } from "../../app/i18n";
import type { RunStatus } from "../../types";

export function stageLabel(stage: string, command?: string): string {
  switch (stage) {
    case "baseline_check": return t("wi.initialCheck");
    case "prepared": return t("wi.prepared");
    case "planned": return t("wi.planned");
    case "coding": return t("wi.implementing");
    case "draft": return t("wi.draftSaved");
    case "candidate": return t(command === "" ? "wi.trialWaiting" : "wi.candidateReady");
    case "godot_import": return t("wi.importGodot");
    case "verifying": return t("wi.verifyNow");
    case "trial": return t("wi.playing");
    case "review": return t("wi.trialOutcome");
    case "interrupted":
    case "trial_paused": return t("wi.stopped");
    default: return "";
  }
}

export function workStatus(status?: RunStatus, stage = "", command?: string): string {
  switch (status) {
    case "blocked": return t("wi.block");
    case "cancelling": return t("wi.pausing");
    case "pending": return t("wi.waiting");
    case "active": return stageLabel(stage, command) || t("wi.running");
    default: return "";
  }
}
