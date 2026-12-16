/** Issue one scoped demo credential, keeping the signing key inside the service. */
import { createHmac } from "node:crypto";
import { readFileSync, lstatSync } from "node:fs";

const [project, agentId, mode, ...extra] = process.argv.slice(2);
const identifier = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
if (!project || !agentId || !identifier.test(project) || !identifier.test(agentId) ||
    (mode !== undefined && mode !== "--read-only") || extra.length || process.stdout.isTTY) {
  console.error("Usage: node issue-token.mjs PROJECT AGENT [--read-only] > /private/path/token");
  process.exit(2);
}
const keyFile = "/data/.hmac";
const stat = lstatSync(keyFile);
if (!stat.isFile() || stat.nlink !== 1 || (stat.mode & 0o077)) {
  throw new Error("Expected a private signing key file");
}
const key = readFileSync(keyFile, "utf8").trim();
if (!/^[a-f0-9]{64}$/.test(key)) throw new Error("Invalid signing key");
const now = Math.floor(Date.now() / 1000);
const claims = {
  v: 1, sub: "demo:" + agentId,
  agentId, agentInstanceId: agentId + "@local",
  projects: [project],
  capabilities: ["memory:read:self", "memory:read:shared",
    ...(mode === "--read-only" ? [] : ["memory:write:owner", "memory:write:project"])],
  iat: now, exp: now + 86400,
};
const signed = "amv2." + Buffer.from(JSON.stringify(claims)).toString("base64url");
const signature = createHmac("sha256", key).update(signed).digest("base64url");
process.stdout.write(signed + "." + signature + "\n");
