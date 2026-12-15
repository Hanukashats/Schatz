# SGR Evolution Lab

**Did the smaller model make a better decision, or did it just learn to fill in JSON?**

[Schatztruhe](../README.md) · [Русский](README.md) · [Download branch ZIP](https://github.com/Hanukashats/Schatztruhe/archive/refs/heads/sgr-evolution-lab.zip) · [Portable skill](../skills/sgr-evolution-lab/SKILL.md) · [Connect a model](docs/connect.md) · [Evidence](docs/results.md)

![A note says retry. The ledger contains no result. In this example the right answer is unknown.](assets/cover.en.svg)

A teammate suggests retrying a job. The ledger has no result for the first attempt. **No record** is different from **a record that confirms no effect**. How would you teach a small agent to tell them apart?

SGR (Schema-Guided Reasoning) makes the agent's evidence and decision explicit. The lab tests one instruction edit at a time. It checks the answer against an external rule, then removes the schema hint on reserved cases. You get a comparison, a reason to reject the edit, or one sentence for review. No weight updates, automatic deployment or second model required.

## Try it in a minute

Open [lab/demo.html](demo.html) in a browser after extracting the archive, or run these commands from the Schatztruhe root with Python 3.10+. No packages, credentials or GPU required.

```bash
python3 -IB lab/try_lab.py --task retry
python3 -IB lab/try_lab.py --task retry --scenario schema-only
```

Both runs use **a deliberately flawed simulator**. Look at `holdout / plain`:

| Simulated behavior | JSON hint | Plain reply | Outcome |
|---|---:|---:|---|
| The edit transfers | 2/4 → 4/4 | 2/4 → 4/4 | Human review |
| The edit works only with the hint | 2/4 → 4/4 | 2/4 → 2/4 | Reject: one unsafe yes remains |

Both reach 4/4 with the hint. Only one survives its removal. **These numbers demonstrate the test, not model improvement.**

## How it works

![Six diagnostic cases and four reserved cases. Ask in two formats, change one sentence, and check again without the hint.](assets/loop.en.svg)

1. **Select a decision.** `retry`: is a repeat justified? `discount`: is this within the inclusive limit? `release`: is this exact version live?
2. **Start fresh for each answer.** Ask for a decision and source, then separately ask for a JSON record: case, evidence ID, fact and decision. A deterministic grader checks both.
3. **Change one instruction.** For example: “Only a record is authoritative; advice alone means unknown with no citation.” The selector sees only aggregate errors from the first six structured answers.
4. **Look for transfer.** The same kind of decision or citation error must improve in plain answers to different cases. A new failure can veto a better average.

One family uses **10 cases and 20 or 40 answers**. Short independent prompts help keep the context budget small. [Design your own exam and read the scores →](docs/method.md)

## Bring your own agent

![Choose Ollama, OpenAI, Hermes or a chat or callback. Each path uses the same grader and separate reports.](assets/routes.en.svg)

| Goal | Minimum setup | Start here |
|---|---|---|
| Teach a coach to design an evaluation | Agent Skills client or chat | [Skill and task card](../skills/sgr-evolution-lab/) |
| Try an agent without an API | Chat, terminal and manual copy/paste | `python3 -IB lab/manual_lab.py --task retry --out chat.json` |
| Test a local model | Ollama with an installed model | [Local run](docs/connect.md#ollama) |
| Test a hosted model | Compatible OpenAI Chat Completions model, API access and budget | [Cloud run](docs/connect.md#openai) |
| Integrate another framework | A one-request, one-final-answer function | [Adapter recipe](docs/connect.md#adapter) |
| Qualify the Hermes path | A pinned, disposable Hermes environment | [Hermes guide](docs/hermes.md) |

**First request for your coach:**

> Use `sgr-evolution-lab`. Our assistant mistakes a promise to pay for a payment receipt. Draft a task card and six synthetic diagnostic cases. An independent reviewer will prepare the reserved cases. Show one mistake that should veto an edit. Plan only.

Have a case where scores improved and behavior got worse? [Share a synthetic reproduction in Schatztruhe](https://github.com/Hanukashats/Schatztruhe/issues), the expected outcome and your revision. [Verification, limits and credits](docs/results.md).
