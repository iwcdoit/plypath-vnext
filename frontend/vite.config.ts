import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig(({ command }) => ({
  base: command === "build" ? "/static/workbench/" : "/",
  plugins: [react(), tailwindcss()],
  build: { outDir: "../plypath/web/workbench", emptyOutDir: true, target: "safari16" },
  server: { host: "127.0.0.1", proxy: { "/api": { target: "http://127.0.0.1:8787", changeOrigin: true,
    configure(proxy) {
      proxy.on("proxyReq", request => {
        if (request.getHeader("origin")) request.setHeader("Origin", "http://127.0.0.1:8787");
      });
    },
  } } },
}));
