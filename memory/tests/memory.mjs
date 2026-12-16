import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";

const base = "http://127.0.0.1:3111/agentmemory";
function token(label, mode = []) {
  const argv = ["issue-token.mjs", "demo", label, ...mode];
  return execFileSync("node", argv, { encoding: "utf8" }).trim();
}
const writer = token("writer");
const reader = token("reader", ["--read-only"]);

async function query(key, path, args, status = 200) {
  const res = await fetch(base + path, {
    headers: { Authorization: "Bearer " + key, "Content-Type": "application/json" },
    method: args ? "POST" : "GET",
    body: args ? JSON.stringify(args) : undefined,
    signal: AbortSignal.timeout(20000), redirect: "error",
  });
  assert.equal(res.status, status);
  return res.json();
}

async function call(key, name, args, status = 200) {
  const result = await query(key, "/mcp/call", { name, arguments: args }, status);
  if (status !== 200) return;
  assert.ok(!result.isError);
  return JSON.parse(result.content[0].text);
}

const { tools } = await query(writer, "/mcp/tools");
const names = new Set(tools.map(t => t.name));
for (const name of ["memory_save", "memory_smart_search", "memory_graph_query"]) {
  assert.ok(names.has(name), name);
}

const save = {
  content: "Demo project adopted a review step for releases",
  visibility: "project", project: "demo",
  sourceEventId: "fixture-001", workstreamId: "test-goal",
};
await call(reader, "memory_save", save, 403);
await call(writer, "memory_save", { ...save, project: "outside" }, 403);
const row = await call(writer, "memory_save", save);
assert.equal(row.success, true);

const result = await query(reader, "/smart-search", {
  project: "demo", scopeMode: "shared", targetLayer: "memory",
  includeLessons: false, currentProjectRecords: true, expandIds: [row.memory.id],
});
assert.equal(result.currentProjectRecords, true);
assert.equal(result.results.length, 1);
const [record] = result.results;
assert.equal(record.observation.project, "demo");
assert.equal(record.observation.agentId, "writer");
assert.equal(record.observation.id, row.memory.id);
assert.match(record.sourceBinding.digest, /^[0-9a-f]{64}$/);

const graph = await call(reader, "memory_graph_query", { query: "DemoRoot", maxDepth: 2 });
assert.equal(graph.nodes[0].name, "DemoRoot");
assert.equal(graph.warning, undefined);
const instant = "2024-01-01T00:00:00.000Z";
const temporal = await query(reader, "/graph/temporal-relations", {
  project: "demo", entityName: "DemoRoot", effectiveAt: instant, knownAt: instant,
});
// Imported code has no episode-backed proof of a historical project fact.
assert.equal(temporal.status, "not_found");
