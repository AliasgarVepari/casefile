import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const backend = "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    // In development the browser talks to Vite, which forwards API calls to the backend,
    // so the app stays same-origin exactly as it is when the backend serves the built files.
    proxy: {
      "/api": backend,
      "/metrics": backend,
    },
  },
  test: {
    environment: "jsdom",
    restoreMocks: true,
    unstubGlobals: true,
  },
});
