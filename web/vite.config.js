import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The Python server (python -m tree_agent web) listens on port 8787.
// The page calls /api on its own address, and Vite passes those calls on.
export default defineConfig({
  plugins: [react()],
  build: {
    // Calcite writes its colours with the CSS function light-dark(). For older browsers Vite would rewrite it,
    // and the built page then loses its colours. So the CSS is kept as written, for current browsers.
    cssTarget: ["chrome123", "edge123", "firefox120", "safari17.5"],
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true, // the ArcGIS sign-in comes back to this exact address
    cors: false, // pages from other addresses may not call the server through this one
    proxy: { "/api": { target: "http://127.0.0.1:8787", changeOrigin: true } },
  },
});
