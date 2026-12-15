import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The FastAPI app (`govorders serve`) serves the built dashboard from dist/; in development
// Vite proxies /api to it.
// `vite build --mode static` makes the published copy (VITE_STATIC=1 from .env.static): relative paths, so it
// works under any folder (GitHub Pages) and from a file, and one script and one stylesheet, which
// govorders site-build also inlines into a single self-contained page.
export default defineConfig(({ mode }) => mode === "static" ? {
  plugins: [react(), tailwindcss()],
  base: "./",
  build: {
    outDir: "dist-static",
    sourcemap: false,
    chunkSizeWarningLimit: 4000,
    cssCodeSplit: false,
    rollupOptions: { output: { inlineDynamicImports: true } },
  },
} : {
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: false } },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        // vendor code changes rarely: separate chunks stay cached across app releases
        manualChunks(id: string) {
          if (/node_modules\/(echarts|zrender)\//.test(id)) return "charts";
          if (/node_modules\/(react|react-dom|scheduler)\//.test(id)) return "react";
          if (/node_modules\/@tanstack\//.test(id)) return "tanstack";
          return undefined;
        },
      },
    },
  },
});
