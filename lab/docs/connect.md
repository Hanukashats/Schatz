# Connect an agent or a model

[Overview](../README.en.md) · [Русский](connect.ru.md) · [Method](method.md) · [Evidence](results.md)

The **coach** designs an exam. The **subject** answers one request at a time. Never give the subject the coach's history, grader, answer key or report.

![Choose one response source and keep the examiner and human review separate](../assets/routes.en.svg)

## Install the coach skill

Extract the `sgr-evolution-lab` branch and start at the Schatztruhe root. Inspect [SKILL.md](../../skills/sgr-evolution-lab/SKILL.md) and its [task card](../../skills/sgr-evolution-lab/references/task-card.md). Copy the entire `skills/sgr-evolution-lab` directory into a disposable project's [Agent Skills](https://agentskills.io/specification) discovery folder. Keep `references/` next to `SKILL.md`. Do not overwrite another version. Reload the client and ask it to open the task card and design an exam for a fictional invoice. Verify that both files actually loaded. If the client has no skill discovery, give their text to the coach as task context. Remove the test folder or close the disposable session to revert.

For Hermes, `python3 -IB lab/sgr_skill.py --new-profile ./sgr-training-profile` checks the two files against their expected hashes and stages them in a new directory. Select this as `HERMES_HOME` only in your test process. [Hermes instructions](hermes.md).

## Chat without an API

From the extracted root with Python 3.10+, run `python3 -IB lab/manual_lab.py --task discount --out chat.json`. Copy only the SYSTEM and USER blocks to a fresh, tool-free chat. Paste the final reply on one line. If you cannot set a system role, record that limitation. Repeat with a clean context. Use `:stop` to abort. Do not repair answers by hand. Results are marked `manual_unverified`. The 20-minute cycle deadline is checked between responses.

## Ollama

Use a trusted local server at `127.0.0.1:11434` with an installed chat model. For local-only operation, [disable cloud features on the server](https://docs.ollama.com/faq) and independently check routing. Replace the example tag with the exact installed tag:

```bash
ollama list
python3 -IB lab/model_lab.py --provider ollama --model qwen3:4b --task retry --max-calls 40 --out local.json --confirm
```

The runner probes `/api/show` once, rejects names containing `cloud` and explicit remote fields, then sends non-streaming [Ollama chat](https://docs.ollama.com/api/chat) requests with `think=false`, `temperature=0`, `num_predict=256`. It expects `done_reason=stop`. Loopback is not proof of where inference happens. This path does not send an OpenAI key.

## OpenAI

This opt-in path sends the synthetic question and instruction to `api.openai.com`. Check data handling and billing first. Supply `OPENAI_API_KEY` via a secret manager, set `SGR_MODEL` to an available [Chat Completions model](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) supporting `temperature=0`, `store=false` and `max_completion_tokens=256`. Bash example:

```bash
python3 -IB lab/model_lab.py --provider openai --model "${SGR_MODEL:?set model id}" --task retry --max-calls 40 --out cloud.json --confirm
```

**Budget for either runner:** 20 generations without a patch, 40 with one. `--max-calls` is not a monetary cap. A lower cap may leave the experiment incomplete. Use a new report path. Create `cloud.json.STOP` or `local.json.STOP` next to the expected report to stop between turns. A request already in flight may still finish and incur a charge. Truncation, a change in reported model name or a transport error stops the run. Check usage before restarting; no automatic retry or fallback. Trust only a complete report and a successful exit. Compare baseline and candidate within the same model before comparing providers. A direct run evaluates model answers, not agent tools or memory.

## Adapter

Use a trusted one-turn callback. Example from `lab/`:

```python
import sgr_lab as lab
import sgr_control as control

def ask(req):
    # Replace with ONE call in a clean session on your platform.
    return control.reply(req)

report = lab.cycle(ask, task='retry')
print(report['gate'], report['review_edit'])
```

This snippet uses the simulator. To integrate an agent, pass only `req.system` and `req.prompt`. Return a final string, or raise on incomplete turns. Use the same model and settings for both formats. Keep tools, side effects, shared history, retries and fallbacks disabled. Do not give the subject access to the package or answers. A Python callback is trusted code, not a sandbox. Record provenance, revision, request count, cost and limits outside the scorer. For another language, exchange the two strings with a separate worker; never execute output as code.

**For a small model**, start with one family. Check truncation before diagnosing bad formatting. If the structure is correct but the decision is wrong, sharpen the rule. Avoid changing the token budget, model size and instruction in the same experiment.
