import { defineConfig } from "vitest/config";
import { mergeConfig } from "vite";
import viteConfig from "./vite.config";

// Unit tests run in node; component tests opt into jsdom per file with
// a `// @vitest-environment jsdom` docblock.
export default mergeConfig(viteConfig, defineConfig({
  test: {
    include: ["tests/**/*.test.{ts,tsx}"],
    environment: "node",
  },
}));
