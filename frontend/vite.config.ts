import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "https://localhost:8765",
        secure: false, // mkcert cert — trusted by the OS, not by Node
        changeOrigin: true,
      },
    },
  },
});
