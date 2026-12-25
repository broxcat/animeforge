import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// assetsInlineLimit 0 : aucune donnée « data: », que la politique de sécurité du serveur refuse.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/animeforge/static", emptyOutDir: true, assetsInlineLimit: 0 },
});
