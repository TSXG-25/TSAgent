// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import PlanetSwitcher from "../../src/app/PlanetSwitcher";
import { SCENES, type SceneDef } from "../../src/app/scenes";
import { t } from "../../src/app/i18n";
import MissionControl from "../../src/components/MissionControl";
import { AppearanceProvider } from "../../src/design-system/Appearance";

vi.mock("../../src/components/solar/SolarSystem", () => ({
  default: () => null,
  solarSceneInstance: () => null,
}));

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => Object.assign(new EventTarget(), {
    matches: query.includes("reduced-motion"),
  }));
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
  delete document.documentElement.dataset.theme;
  vi.unstubAllGlobals();
});

function Path() {
  return <output aria-label="path">{useLocation().pathname}</output>;
}

function studio(scene: SceneDef | null = null) {
  return render(
    <MemoryRouter>
      <AppearanceProvider>
        <PlanetSwitcher scene={scene} mode="mock" latency={0} running={0} onSettings={vi.fn()} />
        <MissionControl requestDraft="" setRequestDraft={vi.fn()} createRun={vi.fn()} />
        <Path />
      </AppearanceProvider>
    </MemoryRouter>,
  );
}

test("the flat map takes keyboard focus without catching keys typed into the draft", () => {
  studio();
  expect(screen.queryByRole("slider")).toBeNull();
  expect(screen.queryByText(/^\d{4}-\d{2}-\d{2}$/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: t("map.flat") }));
  const map = screen.getByRole("group", { name: t("ps.starmap") });
  expect(document.activeElement).toBe(map);
  fireEvent.keyDown(map, { key: "4" });
  expect(map.dataset.active).toBe("mars");
  const draft = screen.getByRole("textbox", { name: t("map.quick") });
  draft.focus();
  for (const key of ["2", "ArrowLeft", "Enter"]) fireEvent.keyDown(draft, { key });
  expect(map.dataset.active).toBe("mars");
  expect(screen.getByLabelText("path").textContent).toBe("/");
  map.focus();
  fireEvent.keyDown(map, { key: "ArrowLeft" });
  fireEvent.keyDown(map, { key: "Enter" });
  expect(screen.getByLabelText("path").textContent).toBe("/w/earth");
});

test("the map drawer leaves the workspace sidebar preference alone", () => {
  localStorage.setItem("tsagent:nav-collapsed", "false");
  studio();
  const toggle = screen.getByTitle(t("nav.expand"));
  fireEvent.click(toggle);
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  fireEvent.keyDown(window, { key: "Escape" });
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(document.activeElement).toBe(toggle);
  expect(localStorage.getItem("tsagent:nav-collapsed")).toBe("false");
});

test("searching by planet name preserves a folded sidebar and respects IME composition", () => {
  studio(SCENES[0]);
  fireEvent.click(screen.getByTitle(t("nav.collapse")));
  fireEvent.click(screen.getByRole("button", { name: t("nav.find") }));
  const input = screen.getByRole("textbox", { name: t("nav.find") });
  fireEvent.change(input, { target: { value: "火星" } });
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  expect(screen.getByLabelText("path").textContent).toBe("/");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(screen.getByLabelText("path").textContent).toBe("/w/mars");
  expect(screen.getByTitle(t("nav.expand")).getAttribute("aria-expanded")).toBe("false");
});

test("the theme follows the system until an explicit choice and retains it after remount", () => {
  const scheme = Object.assign(new EventTarget(), { matches: false });
  vi.stubGlobal("matchMedia", (query: string) => query.includes("color-scheme")
    ? scheme : Object.assign(new EventTarget(), { matches: query.includes("reduced-motion") }));
  const first = studio();
  const { dataset } = document.documentElement;
  expect(dataset.theme).toBe("light");
  scheme.matches = true;
  act(() => { scheme.dispatchEvent(new Event("change")); });
  expect(dataset.theme).toBe("dark");
  fireEvent.click(screen.getByRole("button", { name: t("nav.light") }));
  expect(dataset.theme).toBe("light");
  first.unmount();
  studio();
  expect(dataset.theme).toBe("light");
});

test("cinema hides navigation without losing the flat view or selected planet", () => {
  studio();
  fireEvent.click(screen.getByRole("button", { name: t("map.flat") }));
  const map = screen.getByRole("group", { name: t("ps.starmap") });
  fireEvent.keyDown(map, { key: "3" });
  fireEvent.click(screen.getByRole("button", { name: t("map.cinema") }));
  expect(document.activeElement).toBe(map);
  fireEvent.keyDown(map, { key: "ArrowRight" });
  fireEvent.keyDown(map, { key: "Escape" });
  expect(map.dataset.active).toBe("mars");
  expect(screen.getByRole("button", { name: t("map.flat") }).getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: /土星|Saturn/ }));
  expect(map.dataset.active).toBe("saturn");
});
