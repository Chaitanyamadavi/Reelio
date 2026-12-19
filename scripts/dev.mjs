import concurrently from "concurrently"

const apiEnv = { ...process.env }
delete process.env.REELIO_GATEWAY_KEY

const { result } = concurrently(
  [
    { name: "web", command: "npm run dev:web" },
    { name: "api", env: apiEnv, command: "npm run dev:api" },
  ],
  { killOthersOn: ["success", "failure"] },
)

try {
  await result
} catch (events) {
  if (events.some(({ exitCode }) => typeof exitCode === "number" && exitCode !== 0)) {
    process.exitCode = 1
  }
}
