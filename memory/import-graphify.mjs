/** Import a reviewed Graphify snapshot through the local native endpoint.
 * Only counts are written to stdout. Never accept a URL or key from the graph.
 */
import { readFile, mkdtemp, writeFile, rm } from "node:fs/promises";
import { join } from "node:path";

function validate(doc) {
  const edges = Array.isArray(doc?.links) ? doc.links : doc?.edges;
  if (!Array.isArray(doc?.nodes) || !Array.isArray(edges) || !doc.nodes.length) {
    throw new Error("Expected Graphify nodes and links or edges");
  }
  if (doc.nodes.length > 5000 || edges.length > 20000) {
    throw new Error("Snapshot exceeds native import limits");
  }
  const ids = new Set();
  for (const n of doc.nodes) {
    if (!n || !["string", "number"].includes(typeof n.id) || !String(n.id).trim() ||
        ids.has(String(n.id))) throw new Error("Missing or repeated node ID");
    ids.add(String(n.id));
  }
  for (const e of edges) {
    for (const id of [e?.source, e?.target]) {
      if (!["string", "number"].includes(typeof id) || !ids.has(String(id))) {
        throw new Error("Dangling or malformed Graphify edge");
      }
    }
  }
  return edges.length;
}

async function main() {
  const chunks = [];
  let size = 0;
  for await (const chunk of process.stdin) {
    size += chunk.length;
    if (size > 32 * 1024 * 1024) throw new Error("Snapshot exceeds 32 MiB");
    chunks.push(chunk);
  }
  const data = Buffer.concat(chunks);
  let graph;
  try { graph = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(data)); }
  catch { throw new Error("Expected a UTF-8 JSON document"); }
  const edgeCount = validate(graph);
  const key = (await readFile("/data/.hmac", "utf8")).trim();
  if (!/^[0-9a-f]{64}$/.test(key)) throw new Error("Signing key unavailable");
  const dir = await mkdtemp("/data/graph-import-");
  try {
    const path = join(dir, "graph.json");
    await writeFile(path, data, { mode: 0o600, flag: "wx" });
    const res = await fetch("http://127.0.0.1:3111/agentmemory/graph/import-graphify", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + key },
      redirect: "error", signal: AbortSignal.timeout(185000),
      body: JSON.stringify({ path }),
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const result = await res.json();
    if (result.success !== true || result.truncated || result.skippedEdges !== 0 ||
        result.nodesImported !== graph.nodes.length || result.edgesImported !== edgeCount ||
        !Number.isSafeInteger(result.newNodes) || !Number.isSafeInteger(result.newEdges)) {
      throw new Error("Incomplete import");
    }
    const { nodesImported, edgesImported, newNodes, newEdges } = result;
    console.log(JSON.stringify({ nodesImported, edgesImported, newNodes, newEdges }));
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

main().catch(() => {
  console.error("Graphify import failed. Check the snapshot, service and stored graph before retrying.");
  process.exitCode = 1;
});
