import type { ComponentPropsWithoutRef, PointerEvent } from "react";

function placeLight(event: PointerEvent<HTMLButtonElement>) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const button = event.currentTarget;
  const box = button.getBoundingClientRect();
  button.style.setProperty("--light-x", `${event.clientX - box.left}px`);
  button.style.setProperty("--light-y", `${event.clientY - box.top}px`);
}

function clearLight(event: PointerEvent<HTMLButtonElement>) {
  event.currentTarget.style.removeProperty("--light-x");
  event.currentTarget.style.removeProperty("--light-y");
}

export function SpotlightButton({ className = "", ...props }: ComponentPropsWithoutRef<"button">) {
  return <button type="button" className={`spotlight ${className}`} onPointerMove={placeLight} onPointerDown={placeLight}
    onPointerLeave={clearLight} onPointerCancel={clearLight} {...props} />;
}
