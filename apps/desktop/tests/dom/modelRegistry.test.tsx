// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import GlobalSettings from "../../src/app/GlobalSettings";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import { t } from "../../src/app/i18n";

afterEach(() => { cleanup(); localStorage.clear(); });

function renderSettings(service = new MockAgentServiceClient()) {
  render(
    <MemoryRouter>
      <GlobalSettings service={service} sessionId="sess-1" onClose={() => {}} />
    </MemoryRouter>,
  );
  return service;
}

describe("model registry in GlobalSettings", () => {
  test("Codex choices come from one lookup and save only changed fields", async () => {
    const service = new MockAgentServiceClient();
    const lookup = vi.spyOn(service, "listCodexModels").mockResolvedValue({ error: "", models: [
      { id: "sample-a", isDefault: true, supportedReasoningEfforts: ["high", "max"] },
      { id: "sample-b", isDefault: false, supportedReasoningEfforts: ["low", "medium"] },
    ] });
    const save = vi.spyOn(service, "updateSettings");
    renderSettings(service);
    const choice = await screen.findByRole("option", { name: "sample-b" });
    const model = choice.parentElement as HTMLSelectElement;
    expect(model.options[0]!.value).toBe("");
    const effort = screen.getByLabelText(t("settings.codex-effort")) as HTMLSelectElement;
    expect(Array.from(effort.options, o => o.value)).toEqual(["", "high", "max"]);
    fireEvent.change(model, { target: { value: "sample-b" } });
    expect(Array.from(effort.options, o => o.value)).toEqual(["", "low", "medium"]);
    fireEvent.change(effort, { target: { value: "low" } });
    fireEvent.click(screen.getByRole("button", { name: t("settings.codex-save") }));
    await screen.findByText(t("settings.saved"));
    expect(save.mock.calls).toEqual([[{ codexModel: "sample-b", codexReasoningEffort: "low" }]]);
    expect(lookup).toHaveBeenCalledTimes(1);
  });

  test("catalog failure leaves manual entry and quota available", async () => {
    const service = new MockAgentServiceClient();
    vi.spyOn(service, "listCodexModels").mockResolvedValue({ models: [], error: "offline" });
    const save = vi.spyOn(service, "updateSettings");
    renderSettings(service);
    await screen.findByText("offline");
    const manual = screen.getByRole("option", { name: t("settings.codex-custom") }) as HTMLOptionElement;
    fireEvent.change(manual.parentElement!, { target: { value: manual.value } });
    fireEvent.change(screen.getByPlaceholderText(t("settings.codex-custom")), { target: { value: "custom-id" } });
    fireEvent.change(screen.getByRole("slider"), { target: { value: "65" } });
    fireEvent.click(screen.getByRole("button", { name: t("settings.codex-save") }));
    await screen.findByText(t("settings.saved"));
    expect(save.mock.calls).toEqual([[{ codexModel: "custom-id", codexMaxUsagePct: 65 }]]);
  });

  test("Mini can disable Codex external access without changing the model or quota", async () => {
    const service = new MockAgentServiceClient();
    await service.updateSettings({ providerMode: "llama_cpp" });
    const update = vi.spyOn(service, "updateSettings");
    renderSettings(service);
    const access = await screen.findByRole<HTMLInputElement>("checkbox", { name: t("settings.codex-external") });
    expect(access.checked).toBe(true);
    fireEvent.click(access);
    fireEvent.click(screen.getByRole("button", { name: t("settings.codex-save") }));
    await screen.findByText(t("settings.saved"));
    expect(update).toHaveBeenCalledExactlyOnceWith({ codexExternalAccess: false });
    cleanup();
    renderSettings(service);
    const restored = await screen.findByRole<HTMLInputElement>("checkbox", { name: t("settings.codex-external") });
    expect(restored.checked).toBe(false);
    expect(screen.getByDisplayValue("llama_cpp")).toBeTruthy();
  });

  test("Mini can save just the Codex quota while its provider stays read-only", async () => {
    const service = new MockAgentServiceClient();
    const mini = {
      ...await service.getSettings(), providerMode: "llama_cpp", activeProvider: "llama_cpp",
      activeModel: "sc117-qwen4-35b", codexMaxUsagePct: 50,
    };
    vi.spyOn(service, "getSettings").mockResolvedValue(mini);
    const update = vi.spyOn(service, "updateSettings").mockResolvedValue({ ...mini, codexMaxUsagePct: 80 });
    renderSettings(service);
    fireEvent.change(screen.getByLabelText(t("settings.language")), { target: { value: "zh" } });
    const slider = await screen.findByRole<HTMLInputElement>("slider", { name: "Codex 编程额度" });
    expect([slider.min, slider.max, slider.step, slider.value]).toEqual(["0", "100", "5", "50"]);
    expect(slider.disabled).toBe(false);
    const save = screen.getByRole<HTMLButtonElement>("button", { name: "保存 Codex 设置" });
    expect(save.disabled).toBe(true);
    fireEvent.change(slider, { target: { value: "80" } });
    expect(screen.getByText("可用 80%（至少保留 20% 给本人）")).toBeTruthy();
    expect(update).not.toHaveBeenCalled();
    fireEvent.click(save);
    await screen.findByText("已保存");
    expect(update.mock.calls).toEqual([[{ codexMaxUsagePct: 80 }]]);
    expect(save.disabled).toBe(true);
    expect(screen.getByDisplayValue("llama_cpp")).toBeTruthy();
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "保存" }).disabled).toBe(true);
  });

  test("quota endpoints explain pausing and no reserve, preserving unsaved model changes", async () => {
    const service = new MockAgentServiceClient();
    const settings = { ...await service.getSettings(), codexMaxUsagePct: 80 };
    vi.spyOn(service, "getSettings").mockResolvedValue(settings);
    const update = vi.spyOn(service, "updateSettings").mockResolvedValue({ ...settings, codexMaxUsagePct: 0 });
    renderSettings(service);
    fireEvent.change(screen.getByLabelText(t("settings.language")), { target: { value: "en" } });
    const slider = await screen.findByRole<HTMLInputElement>("slider");
    expect(slider.value).toBe("80");
    expect(slider.getAttribute("aria-valuetext")).toBe("Up to 80% for Aelia (at least 20% reserved for you)");
    const model = screen.getByPlaceholderText("model name…");
    fireEvent.change(model, { target: { value: "unsaved-model" } });
    fireEvent.change(slider, { target: { value: "100" } });
    expect(screen.getByText(t("settings.codex-full"))).toBeTruthy();
    fireEvent.change(slider, { target: { value: "0" } });
    expect(screen.getByText(t("settings.codex-paused"))).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: t("settings.codex-save") }));
    await screen.findByText(t("settings.saved"));
    expect(update.mock.calls).toEqual([[{ codexMaxUsagePct: 0 }]]);
    expect(screen.getByDisplayValue("unsaved-model")).toBeTruthy();
  });

  test("Mini shows its active model without preselecting a cloud provider", async () => {
    const service = new MockAgentServiceClient();
    const baseline = await service.getSettings();
    service.getSettings = async () => ({
      ...baseline, providerMode: "llama_cpp", activeProvider: "llama_cpp", activeModel: "sc117-qwen4-35b",
    });
    renderSettings(service);
    await screen.findByText("llama_cpp · sc117-qwen4-35b");
    const provider = screen.getByDisplayValue("llama_cpp");
    const save = screen.getByRole("button", { name: t("settings.save") }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(provider, { target: { value: "ollama" } });
    expect(save.disabled).toBe(false);
    fireEvent.change(provider, { target: { value: "llama_cpp" } });
    expect(save.disabled).toBe(true);
  });

  test("setting a default updates the marked row and the active model", async () => {
    const service = renderSettings();
    const current = await screen.findByRole("row", { name: /本地 Qwen/ });
    const other = screen.getByRole("row", { name: /DeepSeek 云端/ });
    const name = t("settings.reg-set-default");
    expect(within(current).queryByRole("button", { name })).toBeNull();
    await screen.findByText("ollama · qwen3:8b");

    fireEvent.click(within(other).getByRole("button", { name }));

    await screen.findByText("deepseek · deepseek-chat");
    expect(within(other).queryByRole("button", { name })).toBeNull();
    expect(within(current).getByRole("button", { name })).toBeTruthy();
    const entries = await service.listModelEntries();
    expect(entries.filter((entry) => entry.isDefault).map((entry) => entry.entryId)).toEqual(["model-ds"]);
  });

  test("adding an entry keeps the existing default", async () => {
    const service = renderSettings();
    await screen.findByRole("row", { name: /本地 Qwen/ });

    fireEvent.change(screen.getByLabelText(t("settings.reg-name")), { target: { value: "第二个模型" } });
    fireEvent.change(screen.getByLabelText(t("settings.reg-model-id")), { target: { value: "llama3.1" } });
    fireEvent.click(screen.getByRole("button", { name: t("settings.reg-add") }));

    await screen.findByRole("row", { name: /第二个模型/ });
    const entries = await service.listModelEntries();
    expect(entries.find((entry) => entry.displayName === "第二个模型")).toMatchObject({
      modelId: "llama3.1", isDefault: false,
    });
    expect(entries.filter((entry) => entry.isDefault).map((entry) => entry.entryId)).toEqual(["model-ol"]);
  });

  test("renaming preserves the entry id, provider, model and default", async () => {
    const service = renderSettings();
    const row = await screen.findByRole("row", { name: /本地 Qwen/ });

    fireEvent.click(within(row).getByRole("button", { name: t("settings.reg-rename") }));
    const nameInput = screen.getByLabelText(t("settings.reg-name"));
    expect(document.activeElement).toBe(nameInput);
    fireEvent.change(nameInput, { target: { value: "本地写作" } });
    fireEvent.click(screen.getByRole("button", { name: t("settings.reg-save-name") }));

    await screen.findByRole("row", { name: /本地写作/ });
    const entries = await service.listModelEntries();
    expect(entries).toHaveLength(2);
    expect(entries.find((entry) => entry.entryId === "model-ol")).toMatchObject({
      displayName: "本地写作", provider: "ollama", modelId: "qwen3:8b", isDefault: true,
    });
  });
});
