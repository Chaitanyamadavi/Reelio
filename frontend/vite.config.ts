import { fileURLToPath } from "node:url"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vitest/config"

const host = "127.0.0.1"
const apiPort = process.env.UVICORN_PORT ?? "8000"
const proxy = { "/api": `http://${host}:${apiPort}` }

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    host,
    port: Number(process.env.REELIO_WEB_PORT ?? "5173"),
    strictPort: true,
    proxy,
  },
  preview: {
    host,
    strictPort: true,
    proxy,
  },
  test: {
    environment: "jsdom",
  },
})
