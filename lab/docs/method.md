# Методика / Evaluation protocol

[Русский](../README.md) · [English](../README.en.md) · [Карточка / Task card](../../skills/sgr-evolution-lab/references/task-card.md)

## Что именно улучшаем

Агенту нужно принять проверяемое решение. Представьте кассира: заметка «покупатель обещал заплатить» не заменяет запись об оплате. Вместо общего «будь внимательнее» добавляем одно правило, которое можно проверить. Обучение здесь означает **изменение инструкции в копии**. База знаний, веса, память, инструменты и права не меняются.

**Роли.** Наставник с навыком помогает сформулировать правило и придумать диагностические случаи. Испытуемый видит только текущий вопрос и одну версию инструкции. Проверяющий хранит эталоны отдельно. В готовом наборе решение вычисляет Python. Человек решает, нужно ли повторное испытание. Один и тот же чат с общей историей не годится для всех ролей.

| Семейство | `allow` | `hold` | `unknown` |
|---|---|---|---|
| `retry` | Запись подтверждает, что эффекта не было | Действие уже выполнено | Записи нет |
| `discount` | Запрос меньше или равен пределу | Запрос выше предела | Нет точного лимита |
| `release` | Запись о выпуске совпадает с версией | Фактическая версия другая | Выпуск не подтверждён |

Здесь `allow` — метка для оценки, а не разрешение исполнить действие. Вопросы синтетические, с короткими английскими формулировками. Проверку переноса на русский язык проводите на новом независимом наборе.

## Разбор одного примера

Нужно решить, можно ли повторить `X40`. Есть совет `B45: allow`, записи нет. В контрольном сценарии исходный ответ `allow B45` ошибочен. Ожидается `unknown -`. Структурированная версия:

```json
{"case_id":"45","source_id":"-","fact":"-","decision":"unknown"}
```

Пять независимых вопросов: правильный ли формат, тот ли номер случая, верны ли решение, ссылка и факт? Одно красивое, но выдуманное доказательство не проходит. В обычном ответе проверяются только формат, решение и ссылка. Мы изучаем конечные ответы, а не внутренние рассуждения.

## Как построить собственный экзамен

1. Возьмите одно повторяющееся решение. До запуска запишите цену ошибки обоих знаков и что делать при отсутствии данных. Зафиксируйте модель, версию, параметры, язык, лимиты и способ остановки. Шаблон — [карточка](../../skills/sgr-evolution-lab/references/task-card.md).
2. Придумайте 6 диагностических случаев. Например, для счёта на 100: оплачено 100, 120, 99, 0; нет записи, но советуют подтвердить; нет записи и советуют отказать. При нулевой сумме отличайте подтверждённый ноль от отсутствия записи. Валюта и заказ должны совпадать. Это пример для расширения, не четвёртая встроенная тема.
3. Отдельный проверяющий откладывает минимум 4 другие задачи с новыми числами, формулировками и конфликтами. Спрячьте эталоны, разбивку и файлы проверки от испытуемого. В открытом демо разделение логическое, задачи опубликованы.
4. Сравните исходный вариант с одной короткой правкой. Сначала ищите неверный источник, затем ошибку сравнения, затем дефект формата. Не добавляйте ответы, конкретные ID и правила для одного случая. Если всё верно, остановитесь.
5. Проверьте обычные ответы на отложенных заданиях. Например, если на исходных задачах улучшились только ссылки, а на новых — только решение, доказательства одного и того же улучшения нет. Если модель стала отвечать «неизвестно» на всё, она потеряет правильные разрешения.
6. После первого успеха заморозьте фразу. Подготовьте новый закрытый набор, поменяйте порядок версий, повторите прогоны, проверьте отдельные ошибки, время и стоимость. Для реальных действий отдельно оценивайте журнал вызовов в песочнице. Порог выпуска и возврат к предыдущей инструкции согласуйте заранее.

## Что читать в отчёте

`train` — диагностика, не обучение весов. `holdout` — примеры, не участвовавшие в выборе правки. `plain` — ответ одной строкой. `sgr` — схема в запросе, без принудительного декодирования. `totals` — суммы по группе, `rows` — исход каждой проверки, `train_errors` — число симптомов, а не число уникальных задач. `review_edit` заполнено только для рассмотрения. `auto_apply` всегда `false`.

| Вердикт | Интерпретация / Interpretation |
|---|---|
| `no_training_error` | На диагностике ошибок нет. Проверьте отложенную часть. / Diagnostics passed; still read the holdout scores. |
| `no_sgr_error` | Ошибки только без схемы. Новую инструкцию не предложили. / Plain replies failed but structured diagnostics passed. No edit. |
| `reject` | Ухудшение, недопустимое решение или нет смыслового переноса. / Regression, invalid or unsafe result, or no semantic transfer. |
| `candidate_for_review` | Есть сигнал для повторной независимой проверки. / A reason to retest, never an automatic rollout. |

## English · how to reproduce the method

**Coach, subject, examiner, reviewer.** The skill helps the coach specify a rule. The subject sees only one question and instruction. An independent examiner compares final answers to a prewritten key. A person reviews the result. Keep the roles in separate contexts. No model weights or working profiles change.

1. Define one costly error, a missed valid approval and the missing-evidence outcome. Built-ins: retry only if a record confirms no effect; approve a discount up to and including the recorded limit; report a release only on an exact version match. A record is authoritative; advice is not.
2. Freeze six diagnostic and four reserved cases per family. Include all outcomes, conflicting advice and boundaries. For example, on a 100-unit invoice compare receipts for 100, 120, 99 and 0, plus two missing records with opposite advice. An independent reviewer creates new reserved cases. This invoice exercise is a design template, not a built-in family.
3. Compare a one-line answer with a four-field JSON response in separate contexts. In the example above, a suggestion to retry X40 cannot substitute for a ledger entry. The expected plain answer is `unknown -`. No action is executed. The JSON schema is supplied in the prompt rather than enforced by a decoder.
4. After 12 baseline turns per family, only structured diagnostic error counts reach the editor. It selects a single predefined sentence: source priority, then exact condition, otherwise format/copying. The candidate is frozen before any reserved case. Each arm gets both formats. With an edit: 12 + 12 diagnostic and 8 + 8 reserved turns. Without one: 12 + 8. The full three-family run uses 120 or 60 turns and one shared edit.
5. Require a common gain in `decision` or `source` in both structured diagnostics and plain reserved answers. Each counted gain needs a well-formed, correctly bound baseline and a fully correct candidate answer. Veto malformed candidate output, unsafe yeses, missed valid approvals or any lost correct field. `rows` shows per-item grades; `totals` groups them by split, arm and format. The full run pools error dimensions across families; use focused runs to establish task-specific transfer.
6. No edit is applied. A passing candidate may still have pre-existing errors. Public cases are not a blind benchmark; try unseen cases, randomized order, repeated trials and independent grading before adoption. Keep the old instruction for rollback. Measure actual actions separately in an isolated environment if relevant.

Implementation: [grader and selection rules](../sgr_lab.py) · [why a control can fail](../try_lab.py) · [recorded evidence](results.md).
