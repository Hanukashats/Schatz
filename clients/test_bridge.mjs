// Run the real, bundled plugin behind a network-free fetch fixture.
import assert from "node:assert/strict";
import {pathToFileURL} from "node:url";
import {resolve} from "node:path";
import {test} from "node:test";

const {createPluginBridge} = await import(pathToFileURL(resolve(process.argv[2])));
const catalog = {tools: [
  {name:"memory_save", inputSchema:{properties:{
    verificationState:{type:"string",enum:["verified","unverified","disputed"]},
    recordState:{type:"string",enum:["active","archived"]},
    visibility:{type:"string",enum:["owner","project"]}}}},
  {name:"memory_recall",inputSchema:{properties:{recordState:{enum:["active","archived"]}}}},
]};
const calls = [];
let status = 200;
let timeout;
const placeholder = "amv2.local-fixture";
const config = token => {
  process.env.AGENTMEMORY_SECRET=token;
  process.env.AGENTMEMORY_URL="http://127.0.0.1:3111";
  return createPluginBridge();
};
const requested = {name:"memory_save",arguments:{content:"fixture",project:"demo",visibility:"project",sourceEventId:"test"}};
const save = bridge => bridge("tools/call",requested);
const original = AbortSignal.timeout;
AbortSignal.timeout = ms => {timeout=ms; return original(ms)};
globalThis.fetch = async (target,init) => {
  assert.ok(target.startsWith("http://127.0.0.1:3111/agentmemory/mcp/"));
  assert.equal(init.redirect,"error");
  calls.push(init.body ? JSON.parse(init.body) : null);
  const data = status===200 ? (init.body ? {content:[{type:"text",text:"saved"}]} : catalog) : {error:"private-detail"};
  return new Response(JSON.stringify(data),{status});
};

test("scoped schema matches the two permitted values without narrowing visibility or other tools",async()=>{
  const tools=(await config(placeholder)("tools/list",{})).tools;
  const props=tools[0].inputSchema.properties;
  assert.deepEqual(props.verificationState.enum,["unverified"]);
  assert.deepEqual(props.recordState.enum,["active"]);
  assert.deepEqual(props.visibility,catalog.tools[0].inputSchema.properties.visibility);
  assert.deepEqual(tools[1],catalog.tools[1]);
});
test("stale callers receive an actionable error before any write, never a silently rewritten request",async()=>{
  const bridge=config(placeholder);
  for (const [key,value] of [["verificationState","verified"],["recordState","archived"]]) {
    const n=calls.length;
    const result=await bridge("tools/call",{...requested,arguments:{...requested.arguments,[key]:value}});
    assert.equal(result.isError,true);
    assert.ok(result.content[0].text.includes(key));
    assert.equal(calls.length,n);
  }
});
test("valid request is forwarded exactly once and admin schema is unchanged",async()=>{
  const n=calls.length;
  assert.equal((await save(config(placeholder))).content[0].text,"saved");
  assert.deepEqual(calls.slice(n),[requested]);
  const explicit={...requested,arguments:{...requested.arguments,recordState:"active",verificationState:"unverified"}};
  await config(placeholder)("tools/call",explicit);
  assert.deepEqual(calls.at(-1),explicit);
  const admin=config("local-admin-fixture");
  assert.deepEqual(await admin("tools/list",{}),catalog);
  const own={...requested,arguments:{...requested.arguments,verificationState:"verified"}};
  await admin("tools/call",own);
  assert.deepEqual(calls.at(-1),own);
});
test("403 permission denial differs from 401 authentication and no server text is trusted",async()=>{
  const bridge=config(placeholder);
  try {
    for(const code of [403,401,503]) {
      status=code;
      const n=calls.length;
      const result=await save(bridge);
      const msg=result.content[0].text;
      assert.equal(calls.length,n+1);
      assert.equal(result.isError,true);
      assert.ok(msg.includes(String(code)));
      assert.ok(!msg.includes("private-detail")&&!msg.includes(placeholder));
      assert.equal(msg.includes("AGENTMEMORY_SECRET"),code===401);
      if(code===403) assert.match(msg,/permission|scope/);
    }
  } finally {status=200;}
});
test("only smart search receives a larger deadline, below the 30s MCP host timeout",async()=>{
  const bridge=config(placeholder);
  await bridge("tools/call",{name:"memory_smart_search",arguments:{query:"fixture"}});
  assert.ok(timeout>=25000&&timeout<30000);
  await save(bridge);
  assert.equal(timeout,15000);
});
