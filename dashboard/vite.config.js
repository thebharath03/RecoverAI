import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server proxies API calls to the FastAPI backend (api/main.py,
// `uvicorn api.main:app --port 8000`) so the dashboard can call relative
// paths ("/cases", "/approvals/pending", "/scorecard") identically in dev
// and in the production build, where FastAPI serves dashboard/dist itself
// (see api/main.py's StaticFiles mount) and there's no cross-origin call
// to proxy at all.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/cases": "http://localhost:8000",
      "/approvals": "http://localhost:8000",
      "/scorecard": "http://localhost:8000",
      "/health": "http://localhost:8000",
    },
  },
});
