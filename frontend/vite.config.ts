import { fileURLToPath } from "node:url"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vitest/config"

const host = "127.0.0.1"
const apiPort = process.env.UVICORN_PORT ?? "8000"
const proxy = { "/api": `http://${host}:${apiPort}` }
const securityHeaders = { "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer" }

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: [
      ...(process.env.VITE_REELIO_PACKAGED === "1" ? [{
        find: "./landing-examples",
        replacement: fileURLToPath(new URL("./src/landing-examples.packaged.ts", import.meta.url)),
      }] : []),
      { find: "@", replacement: fileURLToPath(new URL("./src", import.meta.url)) },
    ],
  },
  server: {
    host,
    port: Number(process.env.REELIO_WEB_PORT ?? "5173"),
    strictPort: true,
    cors: false,
    headers: securityHeaders,
    proxy,
  },
  preview: {
    host,
    strictPort: true,
    cors: false,
    headers: securityHeaders,
    proxy,
  },
  test: {
    environment: "jsdom",
  },
})
