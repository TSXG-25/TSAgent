// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { t } from "../../src/app/i18n";
import type { RunCtx } from "../../src/app/runCtx";
import { createNewRun } from "../../src/mocks/runData";
import { MockAgentServiceClient } from "../../src/service/mockAgentService";
import type { RunView } from "../../src/types";
import NeptuneWorkspace from "../../src/workspaces/neptune/NeptuneWorkspace";

afterEach(cleanup);

const SESSION = "neptune-session";

function Location() {
  const location = useLocation();
  return <output aria-label="location">{JSON.stringify({ path: location.pathname, state: location.state })}</output>;
}

function mount(service: MockAgentServiceClient, runs: RunView[] = [], entry = "/") {
  const startRun = vi.fn(async () => createNewRun("animation", 1));
  const selectSessionFor = vi.fn();
  const openRun = vi.fn();
  const ctx = {
    service, sessionId: SESSION, runs, activeRun: null,
    controller: { startRun, loadTenantCatalog: vi.fn() }, openRun, selectSessionFor, reportError: vi.fn(),
  } as unknown as RunCtx;
  const { container } = render(<MemoryRouter initialEntries={[entry]}><NeptuneWorkspace ctx={ctx} /><Location /></MemoryRouter>);
  return { startRun, selectSessionFor, openRun, container };
}

test("an Omni result link opens the selected Run's movie even when another Run has the same artifact id", async () => {
  const service = new MockAgentServiceClient();
  const read = vi.spyOn(service, "readArtifactPreview").mockResolvedValue({
    artifactId: "movie", result: "ok", mime: "video/mp4", dataB64: "AAAA", size: 3, stale: false,
  });
  const runs = ["neptune", "mars"].map((originPlanet): RunView => ({
    ...createNewRun("render", 1), runId: originPlanet, originPlanet, sessionId: SESSION,
    artifacts: [{ artifactId: "movie", path: "clip.mp4", reference: "clip.mp4",
      kind: "text", size: "3", updatedAt: "", status: "verified" }],
  }));
  const { container } = mount(service, runs, "/w/neptune?run=mars&artifact=movie");
  await waitFor(() => expect(container.querySelector("video")?.src).toBe("data:video/mp4;base64,AAAA"));
  expect(read.mock.calls.map(([req]) => req.runId)).toEqual(["mars"]);
});

test("Neptune filters styles and admits the selected animation with the default dimensions", async () => {
  const service = new MockAgentServiceClient();
  vi.spyOn(service, "getAnimationRenderStatus").mockResolvedValue({ missing: [] });
  const { startRun } = mount(service);
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "字雨" } });
  fireEvent.click(screen.getByRole("button", { name: "A1 字雨" }));
  const body = screen.getByLabelText<HTMLTextAreaElement>(t("nep.animation-content"));
  fireEvent.change(body, { target: { value: "一段天气动画" } });
  const generate = within(body.form!).getByRole<HTMLButtonElement>("button", { name: t("nep.generate-mp4") });
  await waitFor(() => expect(generate.disabled).toBe(false));
  fireEvent.click(generate);
  await waitFor(() => expect(startRun).toHaveBeenCalledWith(expect.objectContaining({
    sessionId: SESSION, originPlanet: "neptune", requestText: "一段天气动画",
    animation: { styleId: "A1", durationSeconds: 12, width: 1920, height: 1080 },
  })));
  await waitFor(() => expect(screen.getByRole("button", { name: t("nep.works") }).getAttribute("aria-pressed")).toBe("true"));
});

test("Neptune keeps generation disabled when a render dependency is missing", async () => {
  const service = new MockAgentServiceClient();
  vi.spyOn(service, "getAnimationRenderStatus").mockResolvedValue({ missing: ["ffmpeg"] });
  const { startRun } = mount(service);
  const body = screen.getByLabelText<HTMLTextAreaElement>(t("nep.animation-content"));
  fireEvent.change(body, { target: { value: "一段天气动画" } });
  const form = within(body.form!);
  await form.findByText(t("nep.need-ffmpeg"));
  const generate = form.getByRole<HTMLButtonElement>("button", { name: t("nep.generate-mp4") });
  expect(generate.disabled).toBe(true);
  expect(startRun).not.toHaveBeenCalled();
});

test("a committed movie opens its Run and binds Mars to its recorded workspace and source", async () => {
  const service = new MockAgentServiceClient();
  const read = vi.spyOn(service, "readArtifactPreview").mockResolvedValue({
    artifactId: "movie", result: "ok", mime: "video/mp4", dataB64: "AAAA", size: 3, stale: false,
  });
  const run: RunView = {
    ...createNewRun("animated weather", 1),
    runId: "weather", originPlanet: "neptune", sessionId: SESSION, status: "completed",
    animation: {
      styleId: "A1", styleName: "字雨", durationSeconds: 12, width: 1920, height: 1080,
      sourcePath: "animations/weather/animation.html", videoPath: "animations/weather/animation.mp4",
      workspaceRoot: "/fixture/neptune", sourceArtifactId: "source", videoArtifactId: "movie",
    },
    artifacts: [{
      artifactId: "movie", path: "animation.mp4", reference: "artifact://tenant/weather/movie",
      kind: "text", size: "—", updatedAt: "", status: "verified",
    }],
  };
  const bind = vi.spyOn(service, "assignSessionWorkspace");
  const { openRun, selectSessionFor, container } = mount(service, [run]);
  fireEvent.click(screen.getByText(t("nep.works"), { selector: "button" }));
  await waitFor(() => expect(container.querySelector("video")?.getAttribute("src")).toBe("data:video/mp4;base64,AAAA"));
  expect(read).toHaveBeenCalledWith({ runId: "weather", sessionId: SESSION, artifactId: "movie" });
  fireEvent.click(screen.getByRole("button", { name: t("nep.open-run") }));
  expect(openRun).toHaveBeenCalledWith("weather", SESSION);

  fireEvent.click(screen.getByRole("button", { name: t("nep.open-source") }));
  await waitFor(() => expect(JSON.parse(screen.getByLabelText("location").textContent!)).toEqual({
    path: "/w/mars",
    state: { source: { sessionId: "mars-source-weather", root: "/fixture/neptune", path: "animations/weather/animation.html" } },
  }));
  expect(bind).toHaveBeenCalledWith({ sessionId: "mars-source-weather", workspaceId: "/fixture/neptune" });
  expect(selectSessionFor).toHaveBeenCalledWith("mars", "mars-source-weather");
});
