// DriveTrace UI: plain JavaScript, no build step (spec §4).
// Safety rule: data from the server is only ever put on the page with textContent
// (through el()), never with innerHTML, so a log line can't inject HTML or scripts.
"use strict";

const TEAMS = ["Vehicle", "Station Support", "Infrastructure", "Data Engineering"];
const STAGES = ["COPY", "UPLOAD", "PIPELINE"];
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

function when(ts) {
  return ts ? ts.replace("T", " ").slice(0, 19) : "—";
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

async function renderQueue(params) {
  const filters = [
    select("type", ["ALERT", "TICKET"], params.get("type")),
    select("status", ["OPEN", "INVESTIGATING", "ASSIGNED", "RESOLVED"], params.get("status")),
    select("station_id", ["S1", "S2", "S3"], params.get("station_id")),
    select("owner_team", ["UNASSIGNED", ...TEAMS], params.get("owner_team")),
  ];
  for (const f of filters) {
    f.addEventListener("change", () => {
      const query = new URLSearchParams();
      for (const g of filters) if (g.value) query.set(g.name, g.value);
      location.hash = `#/queue?${query}`;
    });
  }
  const body = el("tbody");
  view.replaceChildren(
    el("h1", {}, "Case queue"),
    el("div", { class: "row" }, filters, el("span", { class: "muted" }, "refreshes every 5 s")),
    el(
      "table",
      {},
      el("thead", {}, el("tr", {}, ["#", "Type", "Status", "Disk", "Station", "Stage / code", "Summary", "Owner", "Updated"].map((h) => el("th", {}, h)))),
      body,
    ),
  );

  const load = () =>
    attempt(async () => {
      const query = new URLSearchParams(params);
      const cases = await api("GET", `/cases?${query}`);
      body.replaceChildren(
        ...cases.map((c) =>
          el(
            "tr",
            { class: "link", onclick: () => (location.hash = `#/case/${c.case_id}`) },
            el("td", {}, c.case_id),
            el("td", {}, c.type),
            el("td", {}, badge(c.status)),
            el("td", {}, c.disk_id),
            el("td", {}, c.station_id || "—"),
            el("td", {}, c.type === "ALERT" ? `${c.stage} ${c.error_code}` : c.requester_team),
            el("td", {}, c.description.slice(0, 80)),
            el("td", {}, c.owner_team || el("span", { class: "muted" }, "unassigned")),
            el("td", {}, when(c.updated_at)),
          ),
        ),
      );
      if (!cases.length) body.replaceChildren(el("tr", {}, el("td", { colspan: 9, class: "muted" }, "No cases.")));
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

function actionsFor(c) {
  const id = c.case_id;
  const team = el("select", {}, TEAMS.map((t) => el("option", { value: t, selected: t === c.owner_team }, t)));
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
  if (c.status === "INVESTIGATING" || c.status === "ASSIGNED") {
    buttons.push(el("button", { onclick: () => patchCase(id, { status: "RESOLVED", note: noteValue() }) }, "Resolve"));
  }
  buttons.push(el("button", { onclick: () => noteValue() && patchCase(id, { note: noteValue() }) }, "Add note"));

  return el(
    "section",
    {},
    el("h2", {}, "Actions"),
    note,
    el("div", { class: "row" }, buttons),
    el(
      "div",
      { class: "row" },
      el("button", { disabled: true, title: "AI investigation arrives in milestone 5" }, "Investigate with AI"),
      el("span", { class: "muted" }, "coming in milestone 5"),
    ),
  );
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
}

// --- log viewer ----------------------------------------------------------------

async function renderLogs(id, stage, params) {
  stage = STAGES.includes(stage) ? stage : "COPY";
  const target = Number(params.get("line")) || null; // line to highlight
  const from = Number(params.get("from")) || (target ? Math.max(1, target - PAGE / 2) : 1);
  const go = (query) => (location.hash = `#/case/${id}/logs/${stage}?${new URLSearchParams(query)}`);

  const lineInput = el("input", { type: "number", min: 1, placeholder: "line", style: "width:90px" });
  const header = [
    el("p", {}, el("a", { href: `#/case/${id}` }, `← case ${id}`)),
    el("h1", {}, `Logs · ${stage}`),
    el(
      "div",
      { class: "row tabs" },
      STAGES.map((s) => el("button", { class: s === stage ? "active" : "", onclick: () => (location.hash = `#/case/${id}/logs/${s}`) }, s)),
    ),
  ];
  let page;
  try {
    page = await api("GET", `/cases/${encodeURIComponent(id)}/logs?stage=${stage}&from=${from}&to=${from + PAGE - 1}`);
  } catch (error) {
    view.replaceChildren(...header);
    return showError(error.message);
  }
  const total = page.total_lines;
  const lines = page.lines.map((l) => {
    const level = l.text.split(" ")[1];
    const row = el("div", { id: `L${l.line_no}`, class: `${level}${l.line_no === target ? " hl" : ""}` }, el("span", { class: "no" }, l.line_no), l.text);
    return row;
  });
  view.replaceChildren(
    ...header,
    el(
      "div",
      { class: "row" },
      el("button", { disabled: from <= 1, onclick: () => go({ from: Math.max(1, from - PAGE) }) }, "← previous"),
      el("span", {}, total ? `lines ${from}–${Math.min(from + PAGE - 1, total)} of ${total}` : "no lines for this stage"),
      el("button", { disabled: from + PAGE > total, onclick: () => go({ from: from + PAGE }) }, "next →"),
      lineInput,
      el("button", { onclick: () => lineInput.value && go({ line: lineInput.value }) }, "Go to line"),
    ),
    el("div", { class: "log" }, lines),
  );
  if (target) document.getElementById(`L${target}`)?.scrollIntoView({ block: "center" });
}

// --- simulator panel -----------------------------------------------------------

async function renderSimulator() {
  const scenario = el("select");
  const station = el("select", {}, ["S1", "S2", "S3"].map((s) => el("option", {}, s)));
  const seed = el("input", { type: "number", min: 0, placeholder: "seed (random)", style: "width:130px" });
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
