import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// dev: `npm run dev` with the backend on :8080
const backend = "http://localhost:8080";
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": backend,
      "/media": backend,
      "/ws": { target: backend.replace("http", "ws"), ws: true },
    },
  },
});
