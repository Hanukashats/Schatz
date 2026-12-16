/** Check index readiness. Only the first boot of a blank volume requests creation. */
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";

const address = "http://127.0.0.1:3111/agentmemory/graph/index";
const key = readFileSync("/data/.hmac", "utf8").trim();

async function request(start = false) {
  const res = await fetch(address + (start ? "/migrate" : ""), {
    method: start ? "POST" : "GET",
    headers: { Authorization: "Bearer " + key, "Content-Type": "application/json" },
    body: start ? JSON.stringify({ allowLegacyScan: true }) : undefined,
    redirect: "error", signal: AbortSignal.timeout(start ? 10000 : 2500),
  });
  if (!res.ok) throw new Error("Index status unavailable");
  return res.json();
}

async function main() {
  const mode = process.argv[2] ?? "status";
  if (!["status", "initialize"].includes(mode)) throw new Error("Unexpected mode");
  const deadline = Date.now() + (mode === "initialize" ? 60000 : 0);
  let requested = false;
  do {
    const status = await request().catch(() => null);
    if (status?.ready === true && status.state === "ready") {
      console.log("Graph index ready");
      return;
    }
    if (mode === "status") break;
    if (status?.state === "needs-migration" && !requested) {
      requested = true;
      await request(true);
    }
    await sleep(500);
  } while (Date.now() < deadline);
  throw new Error("Index not ready");
}

main().catch(() => {
  console.error("Graph index not ready. Inspect the service and volume before initializing.");
  process.exitCode = 1;
});
