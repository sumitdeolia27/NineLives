import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Nothing may be inlined: the page's security policy only allows files from its own server.
export default defineConfig({ plugins: [react()], build: { assetsInlineLimit: 0 } });
