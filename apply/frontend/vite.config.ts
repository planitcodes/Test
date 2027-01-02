import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = process.env.APPLY_API ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: { target: "es2022" },
  server: {
    port: 8085,
    proxy: {
      // The API compares Origin with Host, so the Host header must pass through.
      "/api": { target: api, changeOrigin: false },
      "/browser/websockify": { target: "ws://127.0.0.1:6080", ws: true, rewrite: () => "/websockify" },
    },
  },
});
