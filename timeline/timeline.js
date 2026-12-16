"use strict";

const form = document.querySelector("#query");
const controls = form.elements;
const status = document.querySelector("#status");
const result = document.querySelector("#result");
const access = document.querySelector("#access");
const login = document.querySelector("#login");
const logout = document.querySelector("#logout");
const workspace = document.querySelector("#workspace");
const intro = document.querySelector("#intro");
const objects = document.querySelector("#objects");
const examples = document.querySelector("#examples");
const initial = new URLSearchParams(location.search);
controls.time.value = initial.get("time") || "";
controls.known.value = initial.get("known") || "";
controls.known_from.value = initial.get("known_from") || "";
controls.from.value = initial.get("from") || new Date(0).toISOString();
controls.id.value = initial.get("id") || "";
controls.agent.value = initial.get("agent") || "";
if (initial.has("object")) controls.object.value = initial.get("object");
if (initial.has("mode")) controls.mode.value = initial.get("mode");

const labels = {
  status: "Статус", "core.status": "Статус ядра", "core.title": "Название",
  assignee: "Исполнитель", decision_reason: "Причина решения", criteria: "Критерии",
  title: "Задача", owner_version: "Версия записи", decision_actor: "Автор решения",
  symbol: "Символ", path: "Файл", line: "Строка", source_sha: "Версия Git", sha: "Коммит",
  "teams.lease_until": "Срок аренды", existence: "Существование",
  attempt: "Попытка", actor: "Участник", verification_state: "Проверка", record_state: "Состояние записи",
  native_session_id: "Сессия", coverage: "Охват", effect_time: "Время действия", agent: "Исполнитель",
  completed: "Завершена", verified: "Проверена", indexed: "Индексация", created: "Создание",
  observed: "Наблюдение", decision: "Решение", claimed: "Назначение", receipt: "Запуск",
  running: "В работе", done: "Готово", IN_PROGRESS: "В работе", COMPLETED: "Завершена"
};
const label = key => Object.hasOwn(labels, key) ? labels[key] : key;
const kindNames = new Map([...controls.object.options].map(opt => [opt.value, opt.textContent]));
const typeOf = ref => ref.source + "/" + ref.kind;
const shortId = id => id.length > 22 ? id.slice(0, 12) + "…" : id;
const text = value => value === undefined ? "неизвестно" :
  value === null ? "—" : typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
const time = value => Number.isSafeInteger(value) ? new Date(value).toISOString() : "время неизвестно";
let requestNumber = 0;

function append(parent, tag, value) {
  const element = document.createElement(tag);
  element.textContent = value;
  parent.append(element);
  return element;
}

function toggleFields() {
  const mode = controls.mode.value;
  document.querySelectorAll("[data-object]").forEach(node => { node.hidden = mode === "handoff"; });
  document.querySelector("[data-agent]").hidden = mode !== "handoff";
  document.querySelector("[data-from]").hidden = !["history", "compare"].includes(mode);
  document.querySelector("[data-compare]").hidden = mode !== "compare";
  controls.id.required = mode !== "handoff";
  controls.agent.required = mode === "handoff";
}

function link(parent, ref, cut) {
  const target = new URLSearchParams({
    mode: "state", object: ref.source + "/" + ref.kind, id: ref.id,
    time: time(cut.effective_at), known: time(cut.known_at), from: controls.from.value
  });
  const anchor = append(parent, "a", (kindNames.get(typeOf(ref)) || ref.kind) + " · " + shortId(ref.id));
  anchor.title = ref.id;
  anchor.href = "?" + target;
  anchor.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    controls.mode.value = "state";
    controls.object.value = target.get("object");
    controls.id.value = ref.id;
    controls.time.value = target.get("time");
    controls.known.value = target.get("known");
    toggleFields();
    form.requestSubmit();
  });
}

function showState(state) {
  const card = append(result, "article", "");
  const fields = state.fields;
  const title = fields["core.title"] || fields.title || fields.symbol || shortId(state.object.id);
  const stateLabel = fields.status ?? fields["core.status"] ?? fields.verification_state;
  append(card, "h2", title + (stateLabel ? " · " + label(stateLabel) : ""));
  append(card, "small", (kindNames.get(typeOf(state.object)) || state.object.source) + " · " + state.object.id);
  const latest = state.provenance.status || state.provenance["core.status"];
  if (latest) {
    append(card, "p", [
      time(latest.effective_at), state.object.source, label(latest.action), "получено " + time(latest.known_at)
    ].join(" · "));
  }
  if (fields.decision_reason) append(card, "p", fields.decision_reason);
  if (state.coverage === "unknown") append(card, "p", "Для этой даты нет сохранённого состояния.");
  for (const [key, value] of Object.entries(fields)) {
    if (!["decision_reason", "status", "core.status", "core.title", "title"].includes(key)) {
      append(card, "p", label(key) + " — " + text(value));
    }
  }
  for (const [source, coverage] of Object.entries(state.sources)) {
    if (coverage.gap) append(card, "small", source + " · последнее чтение " + time(coverage.last_read));
  }
  for (const ref of state.links) link(append(card, "p", "Связанный объект "), ref, state);
  for (const related of state.related || []) showState(related);
}

async function load(cursor = "", frozenKnown = "", frozenTime = "") {
  const request = ++requestNumber;
  const data = Object.fromEntries(new FormData(form));
  const [source, kind] = data.object.split("/");
  const query = new URLSearchParams();
  if (data.time || frozenTime) query.set("time", data.time || frozenTime);
  if (data.known || frozenKnown) query.set("known", data.known || frozenKnown);
  if (data.mode === "handoff") query.set("agent", data.agent);
  else {
    query.set("source", source);
    query.set("kind", kind);
    query.set("id", data.id);
  }
  if (["history", "compare"].includes(data.mode)) query.set("from", data.from);
  if (data.mode === "compare" && data.known_from) query.set("known_from", data.known_from);
  if (cursor) query.set("cursor", cursor);
  history.replaceState(null, "", "?" + new URLSearchParams({
    mode: data.mode, object: data.object, id: data.id, agent: data.agent,
    from: data.from, time: data.time, known: data.known, known_from: data.known_from
  }));
  for (const button of objects.children) {
    button.setAttribute("aria-current", String(button.dataset.kind === data.object &&
      button.dataset.key === data.id && data.mode !== "handoff"));
  }
  status.textContent = "Загрузка…";
  try {
    const response = await fetch("/api/" + data.mode + "?" + query, {
      headers: {Authorization: "Bearer " + access.value.trim()}, cache: "no-store"
    });
    const body = await response.json();
    if (request !== requestNumber) return;
    result.replaceChildren();
    result.classList.toggle("history", data.mode === "history");
    if (response.status === 401) signOut();
    if (!response.ok) {
      status.textContent = body.error;
      return;
    }
    status.textContent = "";
    if (data.mode === "state") showState(body);
    else if (data.mode === "handoff") {
      if (!body.cards.length) status.textContent = "Карточки за выбранный период не найдены.";
      body.cards.forEach(showState);
    } else if (data.mode === "compare") {
      for (const [key, change] of Object.entries(body.fields)) {
        const card = append(result, "article", "");
        append(card, "h2", label(key));
        append(card, "p", "Было — " + text(change.before_known ? change.before : undefined));
        append(card, "p", "Стало — " + text(change.after_known ? change.after : undefined));
      }
      if (!Object.keys(body.fields).length) status.textContent = "Изменений в доступных полях нет.";
    } else {
      for (const event of body.events) {
        const card = append(result, "article", "");
        append(card, "h2", label(event.action) + (event.version > 1 ? " · версия " + event.version : ""));
        append(card, "p", [time(event.effective_at), event.ref.source, "получено " + time(event.known_at)].join(" · "));
        for (const [key, value] of Object.entries(event.fields)) append(card, "p", label(key) + " — " + text(value));
        for (const ref of event.links) link(append(card, "p", "Связанный объект "), ref, body);
      }
      if (body.next) append(result, "button", "Следующая страница").addEventListener("click", () => load(body.next, time(body.known_at), time(body.effective_at)));
      if (!body.events.length) status.textContent = "Доступных событий за интервал нет.";
    }
  } catch {
    if (request === requestNumber) {
      result.replaceChildren();
      status.textContent = "Лента недоступна.";
    }
  }
}

controls.mode.addEventListener("change", toggleFields);
form.addEventListener("submit", event => { event.preventDefault(); load(); });
toggleFields();

function navigate(selection) {
  controls.mode.value = selection.mode || "state";
  controls.object.value = selection.object || "teams/card";
  controls.id.value = selection.id || "";
  controls.agent.value = selection.agent || "";
  controls.time.value = selection.time || "";
  controls.known.value = selection.known || "";
  controls.known_from.value = selection.known_from || "";
  controls.from.value = selection.from || new Date(0).toISOString();
  toggleFields();
  form.requestSubmit();
}

function signOut() {
  requestNumber++;
  access.value = "";
  login.hidden = intro.hidden = false;
  workspace.hidden = logout.hidden = true;
  status.textContent = "";
  result.replaceChildren();
  objects.replaceChildren();
  examples.replaceChildren();
  history.replaceState(null, "", "/");
  form.reset();
  initial.forEach((value, key) => initial.set(key, ""));
  access.focus();
}

logout.addEventListener("click", signOut);
login.addEventListener("submit", async event => {
  event.preventDefault();
  const request = ++requestNumber;
  const submit = document.querySelector("#submit");
  submit.disabled = true;
  status.textContent = "Проверка доступа…";
  try {
    const response = await fetch("/api/objects", {
      headers: {Authorization: "Bearer " + access.value.trim()}, cache: "no-store"
    });
    if (!response.ok) {
      status.textContent = response.status === 401 ? "Проверьте токен доступа." : "Каталог недоступен.";
      return;
    }
    const body = await response.json();
    if (request !== requestNumber) return;
    login.hidden = intro.hidden = true;
    workspace.hidden = logout.hidden = false;
    status.textContent = "";
    for (const ref of body.objects) {
      const kind = typeOf(ref);
      if (!kindNames.has(kind)) continue;
      const button = append(objects, "button", kindNames.get(kind));
      append(button, "small", shortId(ref.id));
      button.title = ref.id;
      button.dataset.kind = kind;
      button.dataset.key = ref.id;
      button.addEventListener("click", () => navigate({object: kind, id: ref.id}));
    }
    for (const preset of body.examples || []) {
      append(examples, "button", preset.title).addEventListener("click", () => navigate(preset));
    }
    if (initial.get("id") || initial.get("agent")) navigate(Object.fromEntries(initial));
    else if (objects.firstChild) objects.firstChild.click();
    else status.textContent = "Нет доступных объектов. Проверьте права и синхронизацию.";
  } catch {
    status.textContent = "Не удалось открыть хронологию.";
  } finally {
    submit.disabled = false;
  }
});
