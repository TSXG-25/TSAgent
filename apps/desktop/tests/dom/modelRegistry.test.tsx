// @vitest-environment jsdom
import { afterEach, describe, expect, test } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import GlobalSettings from "../../src/app/GlobalSettings";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import { t } from "../../src/app/i18n";

afterEach(cleanup);

function renderSettings(service = new MockAgentServiceClient()) {
  render(
    <MemoryRouter>
      <GlobalSettings service={service} sessionId="sess-1" onClose={() => {}} />
    </MemoryRouter>,
  );
  return service;
}

describe("model registry in GlobalSettings", () => {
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
