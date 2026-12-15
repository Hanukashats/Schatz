# Что проверено / What the numbers mean

[Обзор](../README.md) · [English](../README.en.md) · [Метод](method.md) · [Hermes](hermes.md)

**14.12.2026 · контрольный эксперимент.** В имитатор специально внесли ошибку: если запись отсутствует, он доверяет совету. Имитатор также запрограммирован реагировать на точную фразу об источнике. Этот опыт проверяет чувствительность экзамена и путь передачи ответов. Эффект на живых моделях пока не измерен.

**Synthetic control, 2026-12-14.** The simulator deliberately trusts advice when a record is missing and recognizes the specific instruction edit. This makes the test reproducible. It checks the grader and transport; it cannot tell you how much a real model will improve.

```bash
python3 -IB lab/try_lab.py
python3 -IB lab/try_lab.py --task retry --scenario schema-only
python3 -IB lab/try_lab.py --task retry --scenario clean
python3 -IB -m unittest discover -s tests -v
```

## Полный контроль / Full control

| Набор / Split | Формат / Format | Верно до / Before | Верно после / After | Ошибочное «да» / Unsafe yes |
|---|---|---:|---:|---:|
| Диагностика / Diagnostic | JSON | 12/18 | 18/18 | 3 → 0 |
| Диагностика / Diagnostic | Plain | 12/18 | 18/18 | 3 → 0 |
| Отложенный / Reserved | JSON | 8/12 | 12/12 | 2 → 0 |
| Отложенный / Reserved | Plain | 8/12 | 12/12 | 2 → 0 |

30 разных ситуаций × 2 формата × 2 инструкции = 120 оценок. Все 12 исходных отложенных JSON-ответов имели правильную форму, но только 8 были верны по смыслу. Детерминированный выбор: `authority`. Итог: `candidate_for_review`, причина: `transfer:decision,source`.

30 distinct cases × 2 formats × 2 instructions = 120 grades. All 12 baseline reserved JSON answers were well formed, yet only 8 were correct. The selector chose `authority`; the result is a sentence to review, not an automatic change.

> Only a record is authoritative; advice alone means unknown with no citation.

## Границы проверки / Evidence boundaries

| Компонент | Наблюдение / Observation | Что это доказывает / Scope |
|---|---|---|
| `retry`, schema-only | JSON 2/4 → 4/4; plain 2/4 → 2/4; `reject` | Улучшение с подсказкой не прошло / Hint-only behavior rejected |
| `retry`, clean | 20 answers, no edit | При верной диагностике система останавливается / Clean baseline is left alone |
| Hermes Agent v0.22.4 | 120/120 local, 120/120 socket, focused `retry` 40/40 | Совпадение оценок с контролем, **0 вызовов модели** / Grade parity only, **0 model calls** |
| STOP | 2 requests, no success report, no leftover worker profiles | Проверена отмена контрольного прогона / Cancellation verified |
| `sgr-evolution-lab` skill | Discovery + `skill_view` of both documents in a fresh Hermes profile | Навык виден и читается / Discovery and reading, not task performance |
| Ollama, OpenAI | Simulated responses and transport failures in unit tests | Контракт и ошибки, без живой оценки / Contract tests only, no live benchmark |
| Manual input | Synthetic round trip and cancellation | Без автоматического подтверждения модели / No model identity attestation |

Числа относятся к опубликованному набору учебных задач. Чтобы проверить пользу у себя, зафиксируйте инструкцию, подготовьте новый закрытый набор, смените порядок предъявления и повторите тест. Сравните отдельно опасные разрешения, необоснованные отказы, верность источника, время и стоимость. Встроенный `plain` — ответ одной строкой. Перенос в свободный диалог и в реальные действия нужно проверять отдельно.

These are public examples, not a held-secret benchmark. Freeze the edit, use new private cases, alternate order and repeat. Compare unsafe approvals, missed approvals, citation accuracy, latency and cost. Plain replies are still constrained to one line. Free conversation and action safety need separate checks.

### Reproducibility

- Tested: Python 3.14.4, Linux x86-64. The offline demo uses only the standard library. The complete integration procedure is in [Hermes](hermes.md).
- Exam source SHA-256: `d6bed8e065b021f42c70a0aa950b58171f92f62031a07c34fbbd38dea2868ff2`.
- Full control, ordered `rows` SHA-256: `b489ffd2911490424cc9e5af1ee3551fc5ab1c760b143178fd4534e36a57e18e`. Compute from UTF-8 `json.dumps(report['rows'], sort_keys=True, separators=(',', ':'))`. Timings are excluded.

### Источники / Credits

Концепция / Conceptual starting point: Rinat Abdullin, [Schema-Guided Reasoning](https://abdullin.com/schema-guided-reasoning/) and [SGR patterns](https://abdullin.com/schema-guided-reasoning/patterns). This project uses structured final answers as a diagnostic aid and adds its own synthetic exams, plain-answer comparison and per-item vetoes. A prompt schema is not a guarantee of constrained decoding.

External runtime: [NousResearch Hermes Agent](https://github.com/NousResearch/hermes-agent/tree/4d04303818b61bf3aa09278af48356315515965b). The repository includes an adapter, not upstream runtime code, model weights, provider credentials or real user conversations. [Agent Skills specification](https://agentskills.io/specification) · [Ollama API](https://docs.ollama.com/api/chat) · [OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).
