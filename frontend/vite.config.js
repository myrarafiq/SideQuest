import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Flask listens on 5001 locally (see app.py). The dev server serves the page
// and forwards API calls so the browser can stay on the Vite origin.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://127.0.0.1:5001",
    },
  },
});
