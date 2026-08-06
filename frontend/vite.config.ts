import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Proxy /v1/* requests to the FastAPI backend during development so the
// browser never makes a cross-origin request (CORS is only needed when
// the frontend is served from a different origin in production).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/v1": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
