import concurrently from "concurrently"

const { result } = concurrently(
  [
    { name: "web", command: "npm run dev:web" },
    { name: "api", command: "npm run dev:api" },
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
