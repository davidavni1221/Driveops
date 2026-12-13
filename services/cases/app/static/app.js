// DriveTrace UI: plain JavaScript, no build step (spec §4).
// Safety rule: data from the server is only ever put on the page with textContent
// (through el()), never with innerHTML, so a log line can't inject HTML or scripts.
"use strict";

const TEAMS = ["Vehicle", "Station Support", "Infrastructure", "Data Engineering"];
const STAGES = ["UPLOAD", "PIPELINE"];
const PAGE = 200; // log lines per page
const view = document.getElementById("view");
let timer = null; // auto-refresh of the current page

// --- helpers -------------------------------------------------------------------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, "");
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child == null) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function badge(value) {
  return el("span", { class: `badge s-${value}` }, value);
}

// navigator.clipboard exists only on HTTPS or localhost; the demo runs on plain HTTP,
// so fall back to the old select-and-copy trick there.
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = el("textarea", { readonly: true, style: "position:fixed;top:0;left:0;opacity:0" });
    area.value = text;
    document.body.append(area);
    area.select();
    try {
      return document.execCommand("copy");
    } catch {
      return false;
    } finally {
      area.remove();
    }
  }
}

function copyButton(label, text) {
  const button = el("button", {}, label);
  button.addEventListener("click", async () => {
    button.textContent = (await copyText(text)) ? "Copied" : "Copy failed";
    setTimeout(() => (button.textContent = label), 1500);
  });
  return button;
}

// The services store UTC with a zone ("...Z" / "+00:00"). Show it in the browser's
// local time, European style: 12.12.2026 10:15:30.
function when(ts) {
  const d = ts ? new Date(ts) : null;
  if (!d || isNaN(d)) return ts || "—";
  const two = (n) => String(n).padStart(2, "0");
  return `${two(d.getDate())}.${two(d.getMonth() + 1)}.${d.getFullYear()} ` +
    `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
}

function showError(message) {
  const box = document.getElementById("error");
  box.textContent = message || "";
  box.hidden = !message;
}

class ApiError extends Error {}

// Every call goes to Cases (the only exposed service). The cookie is sent by the browser.
async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError("Cases is not reachable");
  }
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && !path.startsWith("/auth/login")) {
    location.hash = "#/login";
    throw new ApiError("please log in");
  }
  if (!response.ok) {
    const error = data.error || {};
    const detail = Array.isArray(error.details) ? ` (${JSON.stringify(error.details)})` : "";
    throw new ApiError(`${error.code || response.status}: ${error.message || "request failed"}${detail}`);
  }
  return data;
}

// Run an action; show its error in the red bar instead of failing silently.
async function attempt(action) {
  try {
    showError("");
    await action();
  } catch (error) {
    showError(error.message);
  }
}

// --- router --------------------------------------------------------------------

async function route() {
  clearInterval(timer);
  showError("");
  const [path, query] = location.hash.slice(1).split("?");
  const parts = path.split("/").filter(Boolean);
  const params = new URLSearchParams(query || "");
  const nav = document.getElementById("nav");

  if (parts[0] === "login") {
    nav.hidden = true;
    return renderLogin();
  }
  try {
    const me = await api("GET", "/auth/me");
    document.getElementById("who").textContent = me.user;
    nav.hidden = false;
    // Mark the current page in the header (a case page belongs to the queue).
    const page = parts[0] === "simulator" ? "simulator" : "queue";
    for (const a of nav.querySelectorAll("a")) a.classList.toggle("active", a.getAttribute("href") === `#/${page}`);
  } catch (error) {
    if (error.message !== "please log in") showError(error.message);
    return;
  }
  if (parts[0] === "case" && parts[2] === "logs") return renderLogs(parts[1], parts[3], params);
  if (parts[0] === "case") return renderCase(parts[1]);
  if (parts[0] === "simulator") return renderSimulator();
  return renderQueue(params);
}

window.addEventListener("hashchange", route);
document.getElementById("logout").addEventListener("click", () =>
  attempt(async () => {
    await api("POST", "/auth/logout");
    location.hash = "#/login";
  }),
);

// --- login ---------------------------------------------------------------------

function renderLogin() {
  const user = el("input", { placeholder: "user name", autocomplete: "username" });
  const password = el("input", { type: "password", placeholder: "password", autocomplete: "current-password" });
  const form = el(
    "form",
    {
      class: "login",
      onsubmit: (event) => {
        event.preventDefault();
        attempt(async () => {
          await api("POST", "/auth/login", { username: user.value, password: password.value });
          location.hash = "#/queue";
        });
      },
    },
    el("h1", {}, "Log in"),
    user,
    password,
    el("button", { class: "primary", type: "submit" }, "Log in"),
  );
  view.replaceChildren(el("section", {}, form));
  user.focus();
}

// --- queue ---------------------------------------------------------------------

function select(name, options, value) {
  return el(
    "select",
    { name },
    el("option", { value: "" }, `all ${name}`),
    options.map((o) => el("option", { value: o, selected: o === value }, o)),
  );
}

// The statuses still being worked on. RESOLVED cases get their own table below.
const OPEN_STATUSES = ["OPEN", "INVESTIGATING", "ASSIGNED"];

// Queue columns. value() is what a column sorts by; firstDir is the direction of the
// first click (times and numbers: newest/highest first).
const QUEUE_COLUMNS = [
  { key: "id", title: "#", firstDir: "desc", value: (c) => c.case_id },
  { key: "type", title: "Type", value: (c) => c.type },
  // Workflow order, not alphabetical: OPEN → INVESTIGATING → ASSIGNED → RESOLVED.
  { key: "status", title: "Status", value: (c) => [...OPEN_STATUSES, "RESOLVED"].indexOf(c.status) },
  { key: "disk", title: "Disk", value: (c) => c.disk_id },
  { key: "station", title: "Station", value: (c) => c.station_id },
  { key: "code", title: "Stage / code", value: (c) => stageOrTeam(c) },
  { key: "summary", title: "Summary", value: (c) => c.description },
  { key: "owner", title: "Owner", value: (c) => c.owner_team },
  { key: "opened", title: "Opened", firstDir: "desc", value: (c) => c.opened_at },
  { key: "updated", title: "Updated", firstDir: "desc", value: (c) => c.updated_at },
];
const DEFAULT_SORT = { key: "updated", dir: "desc" };

function stageOrTeam(c) {
  return c.type === "ALERT" ? `${c.stage} ${c.error_code}` : c.requester_team;
}

// Empty values (no station, unassigned) always go last, in both directions.
// Times sort as text: they are all UTC ISO strings of the same shape.
function sortCases(cases, { key, dir }) {
  const column = QUEUE_COLUMNS.find((c) => c.key === key) || QUEUE_COLUMNS.find((c) => c.key === DEFAULT_SORT.key);
  const sign = dir === "asc" ? 1 : -1;
  const empty = (v) => v == null || v === "";
  return [...cases].sort((a, b) => {
    const x = column.value(a);
    const y = column.value(b);
    if (empty(x) !== empty(y)) return empty(x) ? 1 : -1;
    const order = typeof x === "number" ? x - y : String(x ?? "").localeCompare(String(y ?? ""));
    return sign * order || b.case_id - a.case_id; // ties: newest case first
  });
}

async function renderQueue(params) {
  const status = OPEN_STATUSES.includes(params.get("status")) ? params.get("status") : "";
  const sort = {
    key: QUEUE_COLUMNS.some((c) => c.key === params.get("sort")) ? params.get("sort") : DEFAULT_SORT.key,
    dir: ["asc", "desc"].includes(params.get("dir")) ? params.get("dir") : DEFAULT_SORT.dir,
  };
  const statusSelect = el(
    "select",
    { name: "status" },
    el("option", { value: "" }, "all open statuses"),
    OPEN_STATUSES.map((s) => el("option", { value: s, selected: s === status }, s)),
  );
  const filters = [
    select("type", ["ALERT", "TICKET"], params.get("type")),
    statusSelect,
    select("station_id", ["S1", "S2", "S3"], params.get("station_id")),
    select("owner_team", ["UNASSIGNED", ...TEAMS], params.get("owner_team")),
  ];
  // Filters and sort live in the URL, so a refresh or "back" keeps them.
  const go = (newSort) => {
    const query = new URLSearchParams();
    for (const g of filters) if (g.value) query.set(g.name, g.value);
    if (newSort.key !== DEFAULT_SORT.key || newSort.dir !== DEFAULT_SORT.dir) {
      query.set("sort", newSort.key);
      query.set("dir", newSort.dir);
    }
    location.hash = `#/queue?${query}`;
  };
  for (const f of filters) f.addEventListener("change", () => go(sort));

  // Clicking a header sorts by it; clicking it again flips the direction.
  const header = () =>
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        QUEUE_COLUMNS.map((c) => {
          const active = c.key === sort.key;
          const next = active ? (sort.dir === "asc" ? "desc" : "asc") : c.firstDir || "asc";
          return el(
            "th",
            { class: "sortable", title: `sort by ${c.title}`, onclick: () => go({ key: c.key, dir: next }) },
            c.title,
            active ? (sort.dir === "asc" ? " ▲" : " ▼") : "",
          );
        }),
      ),
    );

  const openTitle = el("h2", {}, "Open cases");
  const resolvedTitle = el("h2", {}, "Resolved");
  const openBody = el("tbody");
  const resolvedBody = el("tbody");
  view.replaceChildren(
    el("h1", {}, "Case queue"),
    el("div", { class: "row" }, filters, el("span", { class: "muted" }, "refreshes every 5 s · click a column to sort")),
    openTitle,
    el("table", { class: "queue" }, header(), openBody),
    resolvedTitle,
    el("table", { class: "queue" }, header(), resolvedBody),
  );

  const fill = (body, cases, emptyText) => {
    body.replaceChildren(
      ...sortCases(cases, sort).map((c) =>
        el(
          "tr",
          { class: "link", onclick: () => (location.hash = `#/case/${c.case_id}`) },
          el("td", {}, c.case_id),
          el("td", {}, c.type),
          el("td", {}, badge(c.status)),
          el("td", {}, c.disk_id),
          el("td", {}, c.station_id || "—"),
          el("td", {}, stageOrTeam(c)),
          el("td", {}, c.description.slice(0, 80)),
          el("td", {}, c.owner_team || el("span", { class: "muted" }, "unassigned")),
          el("td", {}, when(c.opened_at)),
          el("td", {}, when(c.updated_at)),
        ),
      ),
    );
    if (!cases.length) body.replaceChildren(el("tr", {}, el("td", { colspan: QUEUE_COLUMNS.length, class: "muted" }, emptyText)));
  };

  const load = () =>
    attempt(async () => {
      // Type, station and owner apply to both tables; the status filter only to the open one.
      const common = new URLSearchParams();
      for (const name of ["type", "station_id", "owner_team"]) if (params.get(name)) common.set(name, params.get(name));
      const open = new URLSearchParams(common);
      for (const s of status ? [status] : OPEN_STATUSES) open.append("status", s);
      const resolved = new URLSearchParams(common);
      resolved.set("status", "RESOLVED");
      const [openCases, resolvedCases] = await Promise.all([
        api("GET", `/cases?${open}`),
        api("GET", `/cases?${resolved}`),
      ]);
      openTitle.textContent = `Open cases (${openCases.length})`;
      resolvedTitle.textContent = `Resolved (${resolvedCases.length})`;
      fill(openBody, openCases, "No open cases.");
      fill(resolvedBody, resolvedCases, "No resolved cases.");
    });
  await load();
  timer = setInterval(load, 5000);
}

// --- case page -----------------------------------------------------------------

function details(pairs) {
  return el("dl", {}, pairs.filter(([, v]) => v != null && v !== "").flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
}

function patchCase(id, body) {
  return attempt(async () => {
    await api("PATCH", `/cases/${id}`, body);
    await renderCase(id);
  });
}

// Filled when an analysis is shown, so "Use this team" can pick the AI's suggestion.
let teamSelect = null;

function actionsFor(c) {
  const id = c.case_id;
  const team = el("select", {}, TEAMS.map((t) => el("option", { value: t, selected: t === c.owner_team }, t)));
  teamSelect = team;
  const note = el("textarea", { placeholder: "note (required to resolve)" });
  const noteValue = () => note.value.trim() || undefined;
  const buttons = [];

  if (c.status === "OPEN") {
    buttons.push(el("button", { class: "primary", onclick: () => patchCase(id, { status: "INVESTIGATING" }) }, "Start investigating"));
  }
  if (c.status === "INVESTIGATING") {
    buttons.push(team, el("button", { onclick: () => patchCase(id, { status: "ASSIGNED", owner_team: team.value, note: noteValue() }) }, "Assign"));
  }
  if (c.status === "ASSIGNED") {
    buttons.push(team, el("button", { onclick: () => patchCase(id, { owner_team: team.value, note: noteValue() }) }, "Reassign"));
  }
  buttons.push(el("button", { onclick: () => noteValue() && patchCase(id, { note: noteValue() }) }, "Add note"));

  const investigate = el(
    "button",
    {
      class: "primary",
      disabled: !c.run_id,
      title: c.run_id ? "The AI compares the upload and pipeline logs and cites the lines" : "No run linked yet",
      onclick: () =>
        attempt(async () => {
          investigate.disabled = true;
          investigate.textContent = "Investigating… (up to 50 s)";
          try {
            await api("POST", `/cases/${id}/investigate`);
          } finally {
            investigate.disabled = false;
            investigate.textContent = "Investigate with AI";
          }
          await renderCase(id);
        }),
    },
    "Investigate with AI",
  );

  return el(
    "section",
    {},
    el("h2", {}, "Actions"),
    note,
    el("div", { class: "row" }, buttons),
    el(
      "div",
      { class: "row" },
      investigate,
      el("span", { class: "muted" }, "Never changes the case; the answer appears below."),
    ),
    c.status === "INVESTIGATING" || c.status === "ASSIGNED" ? resolveForm(c, note, team) : null,
  );
}

// Resolve, and teach the incident memory what the cause and the fix were.
function resolveForm(c, note, team) {
  const id = c.case_id;
  const stage = el("select", {}, ["VEHICLE", "UPLOAD", "PIPELINE", "UNKNOWN"].map((s) => el("option", { value: s }, s)));
  const cause = el("input", { placeholder: "root cause, one sentence", style: "flex:1;min-width:260px" });
  const fix = el("input", { placeholder: "what fixed it", style: "flex:1;min-width:260px" });
  const save = el("input", { type: "checkbox", checked: true });
  stageInput = stage;
  causeInput = cause;

  const resolve = () =>
    attempt(async () => {
      const text = note.value.trim() || (cause.value.trim() && `Resolved: ${cause.value.trim()}`);
      if (!text) throw new ApiError("write a note or a cause before resolving");
      if (save.checked && (cause.value.trim().length < 5 || fix.value.trim().length < 5)) {
        throw new ApiError("to save to the memory, write the cause and the fix (5+ characters)");
      }
      await api("PATCH", `/cases/${id}`, { status: "RESOLVED", note: text });
      if (save.checked) {
        // The case is resolved now; if the memory is down, the case page offers a retry.
        const body = { failed_stage: stage.value, cause: cause.value.trim(), fix: fix.value.trim() };
        if (!c.owner_team) body.owner_team = team.value;
        try {
          await api("POST", `/cases/${id}/remember`, body);
        } finally {
          await renderCase(id);
        }
      } else {
        await renderCase(id);
      }
    });

  return el(
    "div",
    {},
    el("h2", {}, "Resolve"),
    el("div", { class: "row" }, el("label", {}, "Failed stage "), stage, cause),
    el("div", { class: "row" }, el("label", {}, "Fix "), fix),
    el(
      "div",
      { class: "row" },
      el("label", {}, save, " save to the incident memory (the next case like this will find it)"),
      c.owner_team ? null : el("span", { class: "muted" }, "owner team: the one selected above"),
      el("button", { onclick: resolve }, "Resolve"),
    ),
  );
}

// A resolved case that is not in the memory yet (e.g. the memory was down).
function rememberLater(c) {
  if (c.status !== "RESOLVED" || c.actions.some((a) => a.type === "REMEMBERED" || a.type === "ALREADY_REMEMBERED")) return null;
  const stage = el("select", {}, ["VEHICLE", "UPLOAD", "PIPELINE", "UNKNOWN"].map((s) => el("option", { value: s }, s)));
  const cause = el("input", { placeholder: "root cause", style: "flex:1;min-width:260px" });
  const fix = el("input", { placeholder: "what fixed it", style: "flex:1;min-width:260px" });
  const team = el("select", {}, TEAMS.map((t) => el("option", { value: t, selected: t === c.owner_team }, t)));
  return el(
    "section",
    {},
    el("h2", {}, "Incident memory"),
    el("p", { class: "muted" }, "This resolved case is not in the memory yet."),
    el("div", { class: "row" }, stage, team, cause, fix),
    el(
      "button",
      {
        onclick: () =>
          attempt(async () => {
            await api("POST", `/cases/${c.case_id}/remember`, {
              failed_stage: stage.value,
              owner_team: team.value,
              cause: cause.value.trim(),
              fix: fix.value.trim(),
            });
            await renderCase(c.case_id);
          }),
      },
      "Save to memory",
    ),
  );
}

// --- AI investigation ----------------------------------------------------------

let stageInput = null; // resolve form fields the analysis can prefill
let causeInput = null;

function list(title, items, show = (x) => x) {
  if (!items || !items.length) return null;
  return [el("h3", {}, title), el("ul", {}, items.map((x) => el("li", {}, show(x))))];
}

function memoryBadge(a) {
  const m = a.memory;
  if (!m.available) return el("span", { class: "badge s-FAILED", title: "RAGFlow did not answer" }, "memory unavailable");
  if (m.seen_before) return el("span", { class: "badge s-RESOLVED", title: "same fault fingerprint as a past case" }, `seen before: ${m.past_cases.join(", ")}`);
  return el("span", { class: "badge s-OPEN", title: "no past case with this fingerprint" }, "new problem");
}

function analysisSection(c, a) {
  const id = c.case_id;
  const o = a.output;
  const head = el("h2", {}, "AI investigation ", badge(a.status), " ", memoryBadge(a));
  const meta = el(
    "p",
    { class: "muted" },
    `${when(a.created_at)} · ${a.model} · prompt ${a.prompt_version} · attempts ${a.attempts}` +
      (a.usage.cost_usd != null ? ` · $${a.usage.cost_usd}` : "") +
      (a.usage.seconds != null ? ` · ${a.usage.seconds} s` : "") +
      (a.trace_id ? ` · trace ${a.trace_id}` : ""),
  );
  if (a.status === "REJECTED") {
    return el(
      "section",
      {},
      head,
      el("div", { class: "warning" }, "The AI answer failed verification twice, so it is not shown as fact. Investigate by hand or try again."),
      list("Problems found", a.problems),
      meta,
    );
  }
  const draft = el("textarea", { readonly: true }, o.reply_draft);
  return el(
    "section",
    {},
    head,
    el("p", {}, o.summary),
    details([
      ["Failed stage", badge(o.failed_stage)],
      ["Suggested owner", `${o.suggested_owner.team} — ${o.suggested_owner.reason}`],
    ]),
    el(
      "div",
      { class: "row" },
      el(
        "button",
        {
          disabled: !TEAMS.includes(o.suggested_owner.team),
          onclick: () => teamSelect && (teamSelect.value = o.suggested_owner.team),
        },
        "Use this team",
      ),
      el(
        "button",
        {
          onclick: () => {
            if (stageInput) stageInput.value = o.failed_stage;
            if (causeInput && !causeInput.value) causeInput.value = o.summary;
          },
        },
        "Fill the resolve form",
      ),
    ),
    list("Evidence (checked against the logs)", o.evidence, (e) =>
      el("a", { href: `#/case/${id}/logs/${e.stage}?line=${e.line}` }, `${e.stage} line ${e.line}: `, el("code", {}, e.quote)),
    ),
    list("Ruled out", o.ruled_out, (r) => `${r.stage}: ${r.reason}`),
    list("Other hypotheses", o.hypotheses),
    list("Missing evidence", o.missing_evidence),
    list("Next checks", o.next_checks),
    list("Runbook sections", o.runbook_refs),
    list("Similar past cases", o.past_cases),
    el("h3", {}, "Reply draft"),
    draft,
    copyButton("Copy reply", o.reply_draft),
    meta,
  );
}

async function loadAnalysis(c, box) {
  try {
    const analyses = await api("GET", `/cases/${c.case_id}/analyses`);
    if (!analyses.length) {
      box.replaceChildren(el("section", {}, el("h2", {}, "AI investigation"), el("p", { class: "muted" }, "Not investigated yet.")));
      return;
    }
    box.replaceChildren(analysisSection(c, analyses[0]));
  } catch (error) {
    box.replaceChildren(el("section", {}, el("h2", {}, "AI investigation"), el("div", { class: "warning" }, `Analyses unavailable: ${error.message}`)));
  }
}

function runSection(c) {
  const box = el("section", {}, el("h2", {}, "Run"));
  if (c.run_data === "no_run") {
    box.append(el("p", { class: "muted" }, "No run found for this disk yet. It is linked automatically when one arrives."));
    return box;
  }
  if (c.run_data === "unavailable") {
    box.append(el("div", { class: "warning" }, "Run data unavailable: Telemetry did not answer. The case itself is fine; try again shortly."));
    return box;
  }
  if (c.run_data === "not_found") {
    box.append(el("div", { class: "warning" }, `Run ${c.run_id} was not found in Telemetry.`));
    return box;
  }
  const { run, events, logs } = c.run_context;
  const pct = run.bytes_total ? `${((100 * run.bytes_done) / run.bytes_total).toFixed(1)}%` : "—";
  box.append(
    details([
      ["Run", run.run_id],
      ["Status", badge(run.status)],
      ["Stage", run.stage],
      ["Progress", `${pct} (${run.bytes_done} / ${run.bytes_total ?? "?"} bytes)`],
      ["Last progress", when(run.last_progress_at)],
      ["Last report", when(run.last_report_at)],
    ]),
    el("h2", {}, "Logs"),
    el(
      "div",
      { class: "row" },
      STAGES.map((s) =>
        el("a", { href: `#/case/${c.case_id}/logs/${s}` }, `${s} (${logs[s]?.total_lines ?? 0} lines)`),
      ),
    ),
    el("h2", {}, "Events"),
    el(
      "table",
      {},
      el("thead", {}, el("tr", {}, ["seq", "Stage", "Status", "Bytes", "Error", "Message", "Station time"].map((h) => el("th", {}, h)))),
      el(
        "tbody",
        {},
        events.map((e) =>
          el(
            "tr",
            {},
            el("td", {}, e.seq),
            el("td", {}, e.stage),
            el("td", {}, e.status),
            el("td", {}, `${e.bytes_done} / ${e.bytes_total}`),
            el("td", {}, e.error_code || ""),
            el("td", {}, e.message),
            el("td", {}, when(e.ts)),
          ),
        ),
      ),
    ),
  );
  return box;
}

async function renderCase(id) {
  let c;
  try {
    c = await api("GET", `/cases/${encodeURIComponent(id)}`);
  } catch (error) {
    view.replaceChildren(el("p", {}, el("a", { href: "#/queue" }, "← queue")));
    return showError(error.message);
  }
  const analysisBox = el("div", {}, el("section", {}, el("h2", {}, "AI investigation"), el("p", { class: "muted" }, "loading…")));
  const alertDetails = Object.entries(c.details || {}).map(([k, v]) => [k, typeof v === "object" ? JSON.stringify(v) : String(v)]);
  view.replaceChildren(
    el("p", {}, el("a", { href: "#/queue" }, "← queue")),
    el("h1", {}, `Case ${c.case_id} · ${c.type} `, badge(c.status)),
    el(
      "section",
      {},
      details([
        ["Description", c.description],
        ["Disk", c.disk_id],
        ["Station", c.station_id],
        ["Stage / code", c.type === "ALERT" ? `${c.stage} ${c.error_code}` : null],
        ["Requester", c.requester_team],
        ["Owner team", c.owner_team || "unassigned"],
        ["Opened", when(c.opened_at)],
        ...alertDetails,
      ]),
    ),
    actionsFor(c),
    rememberLater(c) ?? "", // replaceChildren would print a null as the text "null"
    analysisBox,
    runSection(c),
    el("section", {}, el("h2", {}, "History"), el("table", {}, el("tbody", {}, c.actions.map((a) =>
      el(
        "tr",
        {},
        el("td", {}, when(a.at)),
        el("td", {}, a.user),
        el("td", {}, a.type),
        el("td", {}, [a.from_status, a.to_status].filter(Boolean).join(" → ")),
        el("td", {}, a.owner_team || ""),
        el("td", {}, a.note),
      ),
    )))),
  );
  await loadAnalysis(c, analysisBox);
}

// --- log viewer ----------------------------------------------------------------

// The search text inside a line, wrapped in <mark>; built from text nodes, never HTML.
function highlight(text, query) {
  if (!query) return [text];
  const parts = [];
  const lower = text.toLowerCase();
  const needle = query.toLowerCase();
  let at = 0;
  for (let hit = lower.indexOf(needle); hit !== -1; hit = lower.indexOf(needle, at)) {
    parts.push(text.slice(at, hit), el("mark", {}, text.slice(hit, hit + needle.length)));
    at = hit + needle.length;
  }
  parts.push(text.slice(at));
  return parts;
}

// Two modes. Reading: a range of PAGE lines. Searching (q= and/or level=): Telemetry
// returns the matching lines of the whole stage log, PAGE at a time; clicking a match
// opens the full log at that line. Everything is in the URL, so Back works.
async function renderLogs(id, stage, params) {
  stage = STAGES.includes(stage) ? stage : "UPLOAD";
  const q = params.get("q") || "";
  const level = params.get("level") || "";
  const searching = Boolean(q || level);
  const filters = Object.fromEntries(Object.entries({ q, level }).filter(([, value]) => value));
  const target = Number(params.get("line")) || null; // line to highlight
  const from = Number(params.get("from")) || (target ? Math.max(1, target - PAGE / 2) : 1);
  const link = (s, query) => `#/case/${id}/logs/${s}?${new URLSearchParams(query)}`;
  const go = (query) => (location.hash = link(stage, query));

  const searchInput = el("input", { type: "search", placeholder: "search this log", value: q, style: "width:240px" });
  const errorsOnly = el("input", { type: "checkbox", checked: Boolean(level) });
  const search = () => {
    const query = {};
    if (searchInput.value.trim()) query.q = searchInput.value.trim();
    if (errorsOnly.checked) query.level = "WARN,ERROR";
    go(query);
  };
  searchInput.addEventListener("keydown", (event) => event.key === "Enter" && search());
  errorsOnly.addEventListener("change", search);

  const lineInput = el("input", { type: "number", min: 1, placeholder: "line", style: "width:90px" });
  const header = [
    el("p", {}, el("a", { href: `#/case/${id}` }, `← case ${id}`)),
    el("h1", {}, `Logs · ${stage}`),
    el(
      "div",
      { class: "row tabs" },
      // Switching stage keeps the search: "front_cam" in UPLOAD, then in PIPELINE.
      STAGES.map((s) => el("button", { class: s === stage ? "active" : "", onclick: () => (location.hash = link(s, filters)) }, s)),
    ),
    el(
      "div",
      { class: "row" },
      searchInput,
      el("button", { onclick: search }, "Search"),
      el("label", {}, errorsOnly, " WARN/ERROR only"),
      searching ? el("button", { onclick: () => go({}) }, "Clear") : null,
    ),
  ];

  const query = new URLSearchParams({ stage, from, ...filters });
  if (searching) query.set("limit", PAGE);
  else query.set("to", from + PAGE - 1);
  let page;
  try {
    page = await api("GET", `/cases/${encodeURIComponent(id)}/logs?${query}`);
  } catch (error) {
    view.replaceChildren(...header);
    return showError(error.message);
  }

  const total = page.total_lines;
  // Both logs have a line per second of driving ("session=2 t=12:04:10"): a link on
  // such a line finds the same second in the other log, to see where data was lost.
  const other = STAGES.find((s) => s !== stage);
  const sameSecond = (text) => {
    const match = text.match(/session=\d+ t=\d\d:\d\d:\d\d/);
    return match
      ? el("a", { class: "twin", href: link(other, { q: match[0] }), title: `the same second in the ${other} log` }, `⇄ ${other}`)
      : null;
  };
  const row = (l) => {
    const cls = `${l.level || l.text.split(" ")[1]}${l.line_no === target ? " hl" : ""}`;
    const content = [el("span", { class: "no" }, l.line_no), highlight(l.text, q)];
    return searching
      ? el("a", { class: cls, href: link(stage, { line: l.line_no }), title: "open in the full log" }, ...content)
      : el("div", { id: `L${l.line_no}`, class: cls }, ...content, sameSecond(l.text));
  };

  let nav;
  if (searching) {
    const before = page.matched_before;
    const shown = page.lines.length;
    nav = el(
      "div",
      { class: "row" },
      el("button", { disabled: before === 0, onclick: () => go(filters) }, "← first matches"),
      el(
        "span",
        {},
        page.matched_total
          ? `matches ${before + 1}–${before + shown} of ${page.matched_total} (in ${total} lines) · click a line to see it in the full log`
          : `no matches in ${total} lines`,
      ),
      el("button", { disabled: page.next_from == null, onclick: () => go({ ...filters, from: page.next_from }) }, "next →"),
    );
  } else {
    nav = el(
      "div",
      { class: "row" },
      el("button", { disabled: from <= 1, onclick: () => go({ from: Math.max(1, from - PAGE) }) }, "← previous"),
      el("span", {}, total ? `lines ${from}–${Math.min(from + PAGE - 1, total)} of ${total}` : "no lines for this stage"),
      el("button", { disabled: from + PAGE > total, onclick: () => go({ from: from + PAGE }) }, "next →"),
      lineInput,
      el("button", { onclick: () => lineInput.value && go({ line: lineInput.value }) }, "Go to line"),
    );
  }
  view.replaceChildren(...header, nav, el("div", { class: "log" }, page.lines.map(row)));
  if (target) document.getElementById(`L${target}`)?.scrollIntoView({ block: "center" });
}

// --- simulator panel -----------------------------------------------------------

async function renderSimulator() {
  const scenario = el("select");
  const station = el("select", {}, ["S1", "S2", "S3"].map((s) => el("option", {}, s)));
  const seed = el("input", { type: "number", min: 0, placeholder: "seed (random)", style: "width:160px" });
  const body = el("tbody");
  const notice = el("p", { class: "muted" });

  const start = (name, extra = {}) =>
    attempt(async () => {
      const request = { station_id: station.value, ...extra };
      if (seed.value !== "") request.seed = Number(seed.value);
      await api("POST", `/simulator/scenarios/${encodeURIComponent(name)}/start`, request);
      await load();
    });

  view.replaceChildren(
    el("h1", {}, "Simulator"),
    el(
      "section",
      {},
      el("p", { class: "muted" }, "Plays a station (and, for tickets, a data team) through the real APIs."),
      el(
        "div",
        { class: "row" },
        scenario,
        station,
        seed,
        el("button", { class: "primary", onclick: () => start(scenario.value) }, "Start"),
        el("button", { onclick: () => start("healthy", { count: 10 }) }, "10 healthy runs"),
      ),
      notice,
    ),
    el(
      "table",
      {},
      el("thead", {}, el("tr", {}, ["Run", "Scenario", "Disk", "Station", "State", "Events", "Log lines", "Case", ""].map((h) => el("th", {}, h)))),
      body,
    ),
  );

  const load = async () => {
    const sims = await api("GET", "/simulator/simulations");
    body.replaceChildren(
      ...sims.map((s) =>
        el(
          "tr",
          {},
          el("td", {}, s.run_id),
          el("td", {}, s.scenario),
          el("td", {}, s.disk_id),
          el("td", {}, s.station_id),
          el("td", {}, s.state, s.error ? el("div", { class: "muted" }, s.error) : null),
          el("td", {}, `${s.events_sent} / ${s.events_total}`),
          el("td", {}, s.lines_sent),
          el("td", {}, s.ticket_case_id ? el("a", { href: `#/case/${s.ticket_case_id}` }, `#${s.ticket_case_id}`) : ""),
          el(
            "td",
            {},
            el(
              "button",
              {
                title: "Re-send the last event (FR7); Telemetry should answer 200, no change",
                onclick: () =>
                  attempt(async () => {
                    const result = await api("POST", `/simulator/simulations/${encodeURIComponent(s.run_id)}/duplicate`);
                    notice.textContent = `Duplicate of ${result.event_id} sent: Telemetry answered ${result.telemetry_status}.`;
                  }),
              },
              "Send duplicate",
            ),
          ),
        ),
      ),
    );
  };

  await attempt(async () => {
    const scenarios = await api("GET", "/simulator/scenarios");
    scenario.replaceChildren(...scenarios.map((s) => el("option", { value: s.name, title: s.description }, `${s.name} (${s.type})`)));
    await load();
  });
  timer = setInterval(() => attempt(load), 2000);
}

route();
