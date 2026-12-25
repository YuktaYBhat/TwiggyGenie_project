import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development, API calls are forwarded to the backend on port 8000.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000", "/mcp": "http://localhost:8000" } },
});
