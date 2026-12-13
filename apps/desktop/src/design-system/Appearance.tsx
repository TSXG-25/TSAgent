import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { flushSync } from "react-dom";

type Theme = "dark" | "light";
const key = "tsagent:theme";
const systemTheme = (): Theme => window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
const Appearance = createContext<{ theme: Theme; toggle: (event: MouseEvent<HTMLButtonElement>) => void }>({
  theme: "dark", toggle: () => {},
});

export function useAppearance() {
  return useContext(Appearance);
}

export function AppearanceProvider({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState<Theme>(() => {
    const saved = localStorage.getItem(key);
    return saved === "dark" || saved === "light" ? saved : systemTheme();
  });
  const desired = useRef(theme);
  const transition = useRef<ViewTransition | null>(null);
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#101010" : "#e8e8e8");
  }, [theme]);
  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const sync = () => {
      if (localStorage.getItem(key)) return;
      desired.current = systemTheme();
      setTheme(desired.current);
    };
    media.addEventListener("change", sync);
    return () => {
      media.removeEventListener("change", sync);
      transition.current?.skipTransition();
      transition.current = null;
    };
  }, []);

  function toggle(event: MouseEvent<HTMLButtonElement>) {
    transition.current?.skipTransition();
    transition.current = null;
    const next = desired.current === "dark" ? "light" : "dark";
    desired.current = next;
    const commit = () => {
      localStorage.setItem(key, next);
      setTheme(next);
    };
    if (!document.startViewTransition || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      commit();
      return;
    }

    const box = event.currentTarget.getBoundingClientRect();
    const x = event.detail ? event.clientX : box.left + box.width / 2;
    const y = event.detail ? event.clientY : box.top + box.height / 2;
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    const current = document.startViewTransition(() => {
      if (transition.current === current) flushSync(commit);
    });
    transition.current = current;
    // Skipping a superseded transition rejects its ready promise.
    void current.ready.then(() => {
      if (transition.current !== current) return;
      document.documentElement.animate({
        clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`],
      }, { duration: 350, easing: "ease-out", pseudoElement: "::view-transition-new(root)" });
    }, (error) => {
      if (error.name !== "AbortError") throw error;
    });
    void current.finished.then(() => {
      if (transition.current === current) transition.current = null;
    });
  }
  return <Appearance.Provider value={{ theme, toggle }}>{children}</Appearance.Provider>;
}
