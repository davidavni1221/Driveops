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

// "5m ago", with the exact time on hover. Easier to scan in a queue than full dates.
function ago(ts) {
  const d = ts ? new Date(ts) : null;
  if (!d || isNaN(d)) return el("span", {}, ts || "—");
  const s = Math.max(0, Math.round((Date.now() - d) / 1000));
  const text =
    s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)}m ago` : s < 86400 ? `${Math.floor(s / 3600)}h ago` : `${Math.floor(s / 86400)}d ago`;
  return el("time", { datetime: ts, title: when(ts) }, text);
}

// The top of every page: a small breadcrumb, the title, and chips under it.
function pageHead({ crumbs = [], title, meta = [], actions = [] }) {
  return el(
    "div",
    { class: "page-head" },
    el(
      "div",
      {},
      crumbs.length
        ? el("nav", { class: "crumbs" }, crumbs.map(([text, href]) => (href ? el("a", { href }, text) : el("span", {}, text))))
        : null,
      el("h1", {}, title),
      meta.length ? el("div", { class: "meta" }, meta) : null,
    ),
    actions.length ? el("div", { class: "row" }, actions) : null,
  );
}

function typeChip(type) {
  return el("span", { class: `chip t-${type}` }, type);
}

// A card: a white panel with a title row (title + optional things on the right).
function card(title, extra, ...children) {
  return el("section", { class: "card" }, title ? el("div", { class: "card-head" }, el("h2", {}, title), extra) : null, ...children);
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
    el("div", { class: "login-mark" }, el("span", { class: "dot" })),
    el("h1", {}, "DriveTrace"),
    el("p", { class: "muted" }, "Investigate drive-data ingestion failures."),
    el("label", { class: "field" }, "User name", user),
    el("label", { class: "field" }, "Password", password),
    el("button", { class: "primary", type: "submit" }, "Log in"),
  );
  view.replaceChildren(el("section", { class: "card login-card" }, form));
  user.focus();
}

// --- queue ---------------------------------------------------------------------

const FILTER_LABELS = { type: "Any type", station_id: "Any station", owner_team: "Any owner" };

function select(name, options, value) {
  return el(
    "select",
    { name, class: value ? "set" : null },
    el("option", { value: "" }, FILTER_LABELS[name] || `all ${name}`),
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
    { name: "status", class: status ? "set" : null },
    el("option", { value: "" }, "Any open status"),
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

  // One tile per status with its count. Clicking an open status filters the table by it.
  const STAT_HINTS = { OPEN: "waiting for someone", INVESTIGATING: "being looked at", ASSIGNED: "handed to a team", RESOLVED: "closed" };
  const tiles = el("div", { class: "stats" });
  const drawTiles = (counts) =>
    tiles.replaceChildren(
      ...[...OPEN_STATUSES, "RESOLVED"].map((s) => {
        const clickable = s !== "RESOLVED";
        return el(
          clickable ? "button" : "div",
          {
            class: `stat st-${s}${s === status ? " on" : ""}`,
            type: clickable ? "button" : null,
            title: clickable ? (s === status ? "show all open statuses" : `show only ${s}`) : null,
            onclick: clickable
              ? () => {
                  statusSelect.value = s === status ? "" : s;
                  go(sort);
                }
              : null,
          },
          el("span", { class: "stat-label" }, el("i", { class: `dot-s s-${s}` }), s),
          el("strong", {}, counts[s] ?? 0),
          el("span", { class: "stat-hint" }, STAT_HINTS[s]),
        );
      }),
    );

  const openTitle = el("h2", {}, "Open cases");
  const resolvedTitle = el("h2", {}, "Resolved");
  const openBody = el("tbody");
  const resolvedBody = el("tbody");
  const cleared = filters.some((f) => f.value)
    ? el("button", { class: "ghost", onclick: () => (location.hash = "#/queue") }, "Clear filters")
    : null;
  view.replaceChildren(
    pageHead({ title: "Case queue", meta: [el("span", { class: "muted" }, "Alerts and tickets about drive-data ingestion · refreshes every 5 s")] }),
    tiles,
    el("div", { class: "toolbar" }, el("span", { class: "toolbar-label" }, "Filter"), filters, cleared),
    card(null, null, el("div", { class: "card-head" }, openTitle, el("span", { class: "muted small" }, "click a column to sort · click a row to open")),
      el("table", { class: "queue" }, header(), openBody)),
    card(null, null, el("div", { class: "card-head" }, resolvedTitle), el("table", { class: "queue" }, header(), resolvedBody)),
  );

  const fill = (body, cases, emptyText) => {
    body.replaceChildren(
      ...sortCases(cases, sort).map((c) =>
        el(
          "tr",
          { class: `link row-${c.status}`, onclick: () => (location.hash = `#/case/${c.case_id}`) },
          el("td", { class: "id" }, `#${c.case_id}`),
          el("td", {}, typeChip(c.type)),
          el("td", {}, badge(c.status)),
          el("td", { class: "mono" }, c.disk_id),
          el("td", {}, c.station_id || "—"),
          el("td", {}, stageOrTeam(c)),
          el("td", { class: "summary" }, el("div", { class: "clamp", title: c.description }, c.description)),
          el("td", {}, c.owner_team || el("span", { class: "muted" }, "unassigned")),
          el("td", { class: "muted" }, ago(c.opened_at)),
          el("td", { class: "muted" }, ago(c.updated_at)),
        ),
      ),
    );
    if (!cases.length) body.replaceChildren(el("tr", {}, el("td", { colspan: QUEUE_COLUMNS.length, class: "empty" }, emptyText)));
  };

  const load = () =>
    attempt(async () => {
      // Type, station and owner apply to both tables and the tiles; the status filter only
      // to the open table, so the tiles always show every status count.
      const common = new URLSearchParams();
      for (const name of ["type", "station_id", "owner_team"]) if (params.get(name)) common.set(name, params.get(name));
      const open = new URLSearchParams(common);
      for (const s of OPEN_STATUSES) open.append("status", s);
      const resolved = new URLSearchParams(common);
      resolved.set("status", "RESOLVED");
      const [allOpen, resolvedCases] = await Promise.all([
        api("GET", `/cases?${open}`),
        api("GET", `/cases?${resolved}`),
      ]);
      const counts = { RESOLVED: resolvedCases.length };
      for (const c of allOpen) counts[c.status] = (counts[c.status] || 0) + 1;
      drawTiles(counts);
      const openCases = status ? allOpen.filter((c) => c.status === status) : allOpen;
      openTitle.textContent = status ? `${status} cases (${openCases.length})` : `Open cases (${openCases.length})`;
      resolvedTitle.textContent = `Resolved (${resolvedCases.length})`;
      fill(openBody, openCases, status ? `No ${status} cases.` : "No open cases. All clear.");
      fill(resolvedBody, resolvedCases, "No resolved cases yet.");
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
    buttons.push(el("button", { class: "claim", title: "Marks the case as being worked on (status INVESTIGATING). Does not run the AI.", onclick: () => patchCase(id, { status: "INVESTIGATING" }) }, "Take case"));
  }
  if (c.status === "INVESTIGATING") {
    buttons.push(team, el("button", { onclick: () => patchCase(id, { status: "ASSIGNED", owner_team: team.value, note: noteValue() }) }, "Assign"));
  }
  if (c.status === "ASSIGNED") {
    buttons.push(team, el("button", { onclick: () => patchCase(id, { owner_team: team.value, note: noteValue() }) }, "Reassign"));
  }
  buttons.push(el("button", { onclick: () => noteValue() && patchCase(id, { note: noteValue() }) }, "Add note"));

  return card(
    "Actions",
    null,
    statusFlow(c.status),
    el("label", { class: "field" }, "Note", note),
    el("div", { class: "row" }, buttons),
    c.status === "INVESTIGATING" || c.status === "ASSIGNED" ? resolveForm(c, note, team) : null,
  );
}

// Where the case is in its life: OPEN → INVESTIGATING → ASSIGNED → RESOLVED.
function statusFlow(status) {
  const steps = ["OPEN", "INVESTIGATING", "ASSIGNED", "RESOLVED"];
  const at = steps.indexOf(status);
  return el(
    "ol",
    { class: "flow" },
    steps.map((s, i) => el("li", { class: i < at ? "done" : i === at ? "now" : "" }, el("i"), el("span", {}, s))),
  );
}

// Asking the AI never changes the case, so the button sits on the AI card itself.
function investigateButton(c, label = "Investigate with AI") {
  const id = c.case_id;
  const button = el(
    "button",
    {
      class: "primary",
      disabled: !c.run_id,
      title: c.run_id ? "The AI compares the upload and pipeline logs and cites the lines. Never changes the case." : "No run linked yet",
      onclick: () =>
        attempt(async () => {
          button.disabled = true;
          button.textContent = "Investigating… (up to 50 s)";
          try {
            await api("POST", `/cases/${id}/investigate`);
          } finally {
            button.disabled = false;
            button.textContent = label;
          }
          await renderCase(id);
        }),
    },
    label,
  );
  return button;
}

// Resolve, and teach the incident memory what the cause and the fix were.
function resolveForm(c, note, team) {
  const id = c.case_id;
  const stage = el("select", {}, ["VEHICLE", "UPLOAD", "PIPELINE", "UNKNOWN"].map((s) => el("option", { value: s }, s)));
  const cause = el("input", { placeholder: "one sentence" });
  const fix = el("input", { placeholder: "what fixed it" });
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
    { class: "subpanel" },
    el("h3", {}, "Resolve"),
    el("label", { class: "field" }, "Failed stage", stage),
    el("label", { class: "field" }, "Root cause", cause),
    el("label", { class: "field" }, "Fix", fix),
    el("label", { class: "check" }, save, " Save to the incident memory, so the next case like this finds it"),
    c.owner_team ? null : el("p", { class: "muted small" }, "Owner team: the one selected above."),
    el("button", { class: "primary wide", onclick: resolve }, "Resolve case"),
  );
}

// A resolved case that is not in the memory yet (e.g. the memory was down).
function rememberLater(c) {
  if (c.status !== "RESOLVED" || c.actions.some((a) => a.type === "REMEMBERED" || a.type === "ALREADY_REMEMBERED")) return null;
  const stage = el("select", {}, ["VEHICLE", "UPLOAD", "PIPELINE", "UNKNOWN"].map((s) => el("option", { value: s }, s)));
  const cause = el("input", { placeholder: "one sentence" });
  const fix = el("input", { placeholder: "what fixed it" });
  const team = el("select", {}, TEAMS.map((t) => el("option", { value: t, selected: t === c.owner_team }, t)));
  return card(
    "Incident memory",
    null,
    el("p", { class: "muted" }, "This resolved case is not in the memory yet."),
    el("label", { class: "field" }, "Failed stage", stage),
    el("label", { class: "field" }, "Owner team", team),
    el("label", { class: "field" }, "Root cause", cause),
    el("label", { class: "field" }, "Fix", fix),
    el(
      "button",
      {
        class: "primary wide",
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
  const extra = el("div", { class: "row" }, badge(a.status), memoryBadge(a), investigateButton(c, "Investigate again"));
  const meta = el(
    "p",
    { class: "foot" },
    `${when(a.created_at)} · ${a.model} · prompt ${a.prompt_version} · attempts ${a.attempts}` +
      (a.usage.cost_usd != null ? ` · $${a.usage.cost_usd}` : "") +
      (a.usage.seconds != null ? ` · ${a.usage.seconds} s` : "") +
      (a.trace_id ? ` · trace ${a.trace_id}` : ""),
  );
  if (a.status === "REJECTED") {
    return card(
      "AI investigation",
      extra,
      el("div", { class: "warning" }, "The AI answer failed verification twice, so it is not shown as fact. Investigate by hand or try again."),
      list("Problems found", a.problems),
      meta,
    );
  }
  const draft = el("textarea", { readonly: true, rows: 4 }, o.reply_draft);
  const more = [
    list("Other hypotheses", o.hypotheses),
    list("Missing evidence", o.missing_evidence),
    list("Runbook sections", o.runbook_refs),
    list("Similar past cases", o.past_cases, (p) => el("a", { href: `#/case/${p}` }, `case #${p}`)),
  ].filter(Boolean);
  return card(
    "AI investigation",
    extra,
    el("p", { class: "lead" }, o.summary),
    // The verdict: what failed and who should own it, with one-click shortcuts.
    el(
      "div",
      { class: "verdict" },
      el("div", {}, el("span", { class: "label" }, "Failed stage"), el("strong", { class: `stage-${o.failed_stage}` }, o.failed_stage)),
      el(
        "div",
        { class: "grow" },
        el("span", { class: "label" }, "Suggested owner"),
        el("strong", {}, o.suggested_owner.team),
        el("span", { class: "why" }, o.suggested_owner.reason),
      ),
      el(
        "div",
        { class: "verdict-actions" },
        el(
          "button",
          {
            class: "inverted",
            disabled: !TEAMS.includes(o.suggested_owner.team),
            onclick: () => teamSelect && (teamSelect.value = o.suggested_owner.team),
          },
          "Use this team",
        ),
        el(
          "button",
          {
            class: "ghost-dark",
            onclick: () => {
              if (stageInput) stageInput.value = o.failed_stage;
              if (causeInput && !causeInput.value) causeInput.value = o.summary;
            },
          },
          "Fill the resolve form",
        ),
      ),
    ),
    el("h3", {}, `Evidence · ${o.evidence.length} lines, checked against the logs`),
    el(
      "div",
      { class: "evidence" },
      o.evidence.map((e) =>
        el(
          "a",
          { href: `#/case/${id}/logs/${e.stage}?line=${e.line}`, title: "open this line in the log" },
          el("span", { class: `chip t-${e.stage}` }, e.stage),
          el("span", { class: "ln" }, `line ${e.line}`),
          el("code", {}, e.quote),
          el("span", { class: "go" }, "→"),
        ),
      ),
    ),
    o.ruled_out.length
      ? [
          el("h3", {}, "Ruled out · healthy"),
          el("ul", { class: "ok-list" }, o.ruled_out.map((r) => el("li", {}, el("strong", {}, r.stage), ` ${r.reason}`))),
        ]
      : null,
    list("Next checks", o.next_checks),
    more.length ? el("details", { class: "more" }, el("summary", {}, "More: hypotheses, missing evidence, references"), more) : null,
    el("div", { class: "card-head sub" }, el("h3", {}, "Reply draft"), copyButton("Copy reply", o.reply_draft)),
    draft,
    meta,
  );
}

async function loadAnalysis(c, box) {
  const empty = (...content) => box.replaceChildren(card("AI investigation", null, el("div", { class: "empty-state" }, ...content)));
  try {
    const analyses = await api("GET", `/cases/${c.case_id}/analyses`);
    if (!analyses.length) {
      empty(
        el("p", {}, "Not investigated yet."),
        el("p", { class: "muted" }, "The AI compares the upload and pipeline logs of this disk, cites the exact lines and suggests an owner team. It never changes the case."),
        investigateButton(c),
      );
      return;
    }
    box.replaceChildren(analysisSection(c, analyses[0]));
  } catch (error) {
    box.replaceChildren(card("AI investigation", null, el("div", { class: "warning" }, `Analyses unavailable: ${error.message}`)));
  }
}

function bar(done, total) {
  const pct = total ? Math.min(100, (100 * done) / total) : 0;
  return el("div", { class: "bar", title: `${pct.toFixed(1)}%` }, el("span", { style: `width:${pct}%` }));
}

function gb(bytes) {
  return bytes == null ? "?" : `${(bytes / 1e9).toFixed(2)} GB`;
}

// One box per stage (UPLOAD → PIPELINE), from the last event of each: did it finish?
function stageSteps(c, events, logs) {
  return el(
    "div",
    { class: "steps" },
    STAGES.flatMap((s, i) => {
      const last = events.filter((e) => e.stage === s).at(-1);
      const state = last ? last.status : "NOT_STARTED";
      const box = el(
        "a",
        { class: `step st-${state}`, href: `#/case/${c.case_id}/logs/${s}`, title: `open the ${s} log` },
        el("div", { class: "step-head" }, el("strong", {}, s), badge(state)),
        last ? bar(last.bytes_done, last.bytes_total) : bar(0, 0),
        el(
          "div",
          { class: "step-foot" },
          last ? `${gb(last.bytes_done)} / ${gb(last.bytes_total)}` : "no events yet",
          el("span", {}, `${logs[s]?.total_lines ?? 0} log lines →`),
        ),
        last?.error_code ? el("div", { class: "step-error" }, last.error_code, last.message ? ` · ${last.message}` : "") : null,
      );
      return i ? [el("span", { class: "arrow" }, "→"), box] : [box];
    }),
  );
}

function runSection(c) {
  const box = card("Run", null);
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
  box.querySelector(".card-head").append(el("div", { class: "row" }, el("code", {}, run.run_id), badge(run.status)));
  box.append(
    stageSteps(c, events, logs),
    el(
      "div",
      { class: "facts" },
      [
        ["Current stage", run.stage],
        ["Last progress", ago(run.last_progress_at)],
        ["Last report", ago(run.last_report_at)],
        ["Events", events.length],
      ].map(([k, v]) => el("div", {}, el("span", {}, k), el("strong", {}, v))),
    ),
    el(
      "details",
      { class: "more" },
      el("summary", {}, `All events (${events.length})`),
      el(
        "table",
        { class: "compact" },
        el("thead", {}, el("tr", {}, ["seq", "Stage", "Status", "Progress", "Error", "Message", "Station time"].map((h) => el("th", {}, h)))),
        el(
          "tbody",
          {},
          events.map((e) =>
            el(
              "tr",
              {},
              el("td", { class: "id" }, e.seq),
              el("td", {}, e.stage),
              el("td", {}, badge(e.status)),
              el("td", {}, e.bytes_total ? `${((100 * e.bytes_done) / e.bytes_total).toFixed(0)}%` : "—"),
              el("td", {}, e.error_code || ""),
              el("td", {}, e.message),
              el("td", { class: "muted" }, when(e.ts)),
            ),
          ),
        ),
      ),
    ),
  );
  return box;
}

function historySection(c) {
  return card(
    "History",
    null,
    el(
      "ol",
      { class: "timeline" },
      c.actions.map((a) =>
        el(
          "li",
          {},
          el("div", { class: "tl-head" }, el("strong", {}, a.type.replaceAll("_", " ").toLowerCase()), el("span", { class: "muted" }, ` by ${a.user} · `, ago(a.at))),
          a.from_status || a.to_status
            ? el("div", {}, a.from_status ? badge(a.from_status) : null, a.from_status && a.to_status ? " → " : null, a.to_status ? badge(a.to_status) : null)
            : null,
          a.owner_team ? el("div", {}, "owner: ", a.owner_team) : null,
          a.note ? el("div", { class: "note" }, a.note) : null,
        ),
      ),
    ),
  );
}

async function renderCase(id) {
  let c;
  try {
    c = await api("GET", `/cases/${encodeURIComponent(id)}`);
  } catch (error) {
    view.replaceChildren(el("p", {}, el("a", { href: "#/queue" }, "← queue")));
    return showError(error.message);
  }
  const analysisBox = el("div", {}, card("AI investigation", null, el("p", { class: "muted" }, "loading…")));
  const alertDetails = Object.entries(c.details || {}).map(([k, v]) => [k, typeof v === "object" ? JSON.stringify(v) : String(v)]);
  view.replaceChildren(
    pageHead({
      crumbs: [["Queue", "#/queue"], [`Case #${c.case_id}`]],
      title: c.description,
      meta: [
        typeChip(c.type),
        badge(c.status),
        el("span", {}, "disk ", el("strong", {}, c.disk_id)),
        c.station_id ? el("span", {}, "station ", el("strong", {}, c.station_id)) : null,
        el("span", {}, "owner ", el("strong", {}, c.owner_team || "unassigned")),
        el("span", {}, "opened ", ago(c.opened_at)),
      ].filter(Boolean),
    }),
    el(
      "div",
      { class: "case-grid" },
      el("div", { class: "main-col" }, analysisBox, runSection(c), historySection(c)),
      el(
        "aside",
        { class: "side-col" },
        actionsFor(c),
        rememberLater(c),
        card(
          "Details",
          null,
          details([
            ["Disk", c.disk_id],
            ["Station", c.station_id],
            ["Stage / code", c.type === "ALERT" ? `${c.stage} ${c.error_code}` : null],
            ["Requester", c.requester_team],
            ["Owner team", c.owner_team || "unassigned"],
            ["Opened", when(c.opened_at)],
            ...alertDetails,
          ]),
        ),
      ),
    ),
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
    pageHead({
      crumbs: [["Queue", "#/queue"], [`Case #${id}`, `#/case/${id}`], ["Logs"]],
      title: `${stage} log`,
      meta: [el("span", { class: "muted" }, "Hover a line and click ⇄ to see the same second of driving in the other log.")],
    }),
    el(
      "div",
      { class: "toolbar sticky" },
      el(
        "div",
        { class: "segmented" },
        // Switching stage keeps the search: "front_cam" in UPLOAD, then in PIPELINE.
        STAGES.map((s) => el("button", { class: s === stage ? "active" : "", onclick: () => (location.hash = link(s, filters)) }, s)),
      ),
      searchInput,
      el("button", { onclick: search }, "Search"),
      el("label", { class: "check" }, errorsOnly, " WARN/ERROR only"),
      searching ? el("button", { class: "ghost", onclick: () => go({}) }, "Clear") : null,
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
      { class: "row pager" },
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
      { class: "row pager" },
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
  const groups = el("div", { class: "scenario-groups" });
  const station = el("select", {}, ["S1", "S2", "S3"].map((s) => el("option", {}, s)));
  const seed = el("input", { type: "number", min: 0, placeholder: "random", style: "width:120px" });
  const body = el("tbody");
  const notice = el("p", { class: "muted" });
  const GROUPS = [
    ["ticket", "Tickets", "A data team complains in plain words; a case opens right away."],
    ["alert", "Alerts", "A stage fails or stalls; Telemetry raises an alert through SQS."],
    ["eval", "Evaluation only", "Extra faults used to measure the AI."],
  ];

  const start = (name, extra = {}) =>
    attempt(async () => {
      const request = { station_id: station.value, ...extra };
      if (seed.value !== "") request.seed = Number(seed.value);
      await api("POST", `/simulator/scenarios/${encodeURIComponent(name)}/start`, request);
      await load();
    });

  view.replaceChildren(
    pageHead({
      title: "Simulator",
      meta: [el("span", { class: "muted" }, "Plays a station (and, for tickets, a data team) through the real APIs.")],
    }),
    el(
      "div",
      { class: "toolbar" },
      el("label", { class: "inline" }, "Station", station),
      el("label", { class: "inline" }, "Seed", seed),
      el("button", { onclick: () => start("healthy", { count: 10 }) }, "10 healthy runs"),
      notice,
    ),
    groups,
    card(
      "Simulations",
      el("span", { class: "muted small" }, "refreshes every 2 s"),
      el(
        "table",
        { class: "compact" },
        el("thead", {}, el("tr", {}, ["Run", "Scenario", "Disk", "Station", "State", "Events", "Log lines", "Case", ""].map((h) => el("th", {}, h)))),
        body,
      ),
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
    groups.replaceChildren(
      ...GROUPS.map(([type, title, hint]) => {
        const items = scenarios.filter((s) => s.type === type);
        if (!items.length) return "";
        return el(
          "div",
          { class: "scenario-group" },
          el("div", { class: "card-head" }, el("h2", {}, title, el("span", { class: "count" }, items.length)), el("span", { class: "muted small" }, hint)),
          el(
            "div",
            { class: "scenarios" },
            items.map((s) =>
              el(
                "div",
                { class: "scenario" },
                el("div", { class: "scenario-name" }, typeChip(s.type.toUpperCase()), el("strong", {}, s.name)),
                el("p", {}, s.description),
                el("button", { onclick: () => start(s.name) }, "Start ▸"),
              ),
            ),
          ),
        );
      }),
    );
    await load();
  });
  timer = setInterval(() => attempt(load), 2000);
}

route();
