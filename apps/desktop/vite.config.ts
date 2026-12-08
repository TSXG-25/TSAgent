import { fileURLToPath } from "node:url";
import { defineConfig, searchForWorkspaceRoot } from "vite";

export default defineConfig({
  server: {
    port: 4173,
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), fileURLToPath(new URL("../../skills/code-animation-prompts", import.meta.url))] },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          three: ["three"],
          react: ["react", "react-dom", "react-router-dom"],
        },
      },
    },
  },
});
