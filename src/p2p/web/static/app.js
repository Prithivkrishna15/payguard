// All text reaches the page through textContent, never as HTML.
const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null));
  return node;
};
const number = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const percent = (v) => `${Math.round(v * 100)}%`;
const when = (iso) => new Date(iso).toLocaleString("en-GB", { timeZone: "UTC", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const dayName = (iso) => new Date(iso).toLocaleDateString("en-GB", { timeZone: "UTC", weekday: "short", day: "numeric", month: "short", year: "numeric" });
const STATUS = { open: "Open", waiting: "Waiting", problem: "Problem", no_problem: "No problem" };

let user = null, days = [], queue = null, current = null;

async function api(path, body) {
  const response = await fetch(`/api${path}`, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (response.status === 401 && path !== "/login") showLogin();
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail[0].msg.replace("Value error, ", "") : data.detail;
    throw Object.assign(new Error(detail || "Something went wrong. Try again."), { status: response.status });
  }
  return data;
}

let messageTimer;
function say(text) {
  $("message").textContent = text;
  clearTimeout(messageTimer);
  messageTimer = setTimeout(() => ($("message").textContent = ""), 5000);
}
const attempt = (action) => async (...args) => {
  try { await action(...args); } catch (error) { if (error.status !== 401) say(error.message); }
};

function showLogin() {
  user = current = null;
  $("workspace").hidden = true;
  $("login").hidden = false;
  $("detail").replaceChildren();
  $("queue").replaceChildren();
  api("/demo").then((demo) => ($("demo").hidden = !demo.available)).catch(() => {});
}

async function start() {
  user = await api("/me");
  $("login").hidden = true;
  $("workspace").hidden = false;
  $("who").textContent = user.username === user.role ? user.username : `${user.username} (${user.role})`;
  $("show-audit").hidden = user.role === "reviewer";
  days = await api("/days");
  if (!days.length) { $("summary").textContent = "No queue has been published yet."; return; }
  $("day").replaceChildren(...days.map((d) => el("option", { value: d.day, textContent: dayName(d.day) })));
  $("day").value = (days.find((d) => d.open > 0) ?? days[0]).day;
  await openDay();
}

async function openDay() {
  queue = await api(`/queue/${$("day").value}`);
  const i = $("day").selectedIndex;
  $("previous-day").disabled = i <= 0;
  $("next-day").disabled = i >= days.length - 1;
  drawQueue();
  const next = queue.cases.find((c) => c.status === "open") ?? queue.cases[0];
  if (next) await openCase(next.case_id); else $("detail").replaceChildren(el("p", { textContent: "Nothing to review on this day." }));
}

function reason(c) {
  if (c.lane === "control") return "High-severity control alert";
  const { vendor_unblocks: blocks, vendor_receipts: receipts } = c.reason;
  const past = receipts ? `${number.format(blocks)} blocks cleared by hand in ${number.format(receipts)} past receipts` : "new vendor, no history";
  return `${c.item.vendor}: ${past}${c.alerts ? `; ${c.alerts} control alert${c.alerts > 1 ? "s" : ""}` : ""}`;
}

function drawQueue() {
  const risk = queue.cases.filter((c) => c.lane === "risk"), control = queue.cases.filter((c) => c.lane === "control");
  const done = queue.cases.filter((c) => c.status in { problem: 1, no_problem: 1 }).length;
  $("summary").textContent = `${done} of ${queue.cases.length} decided. ${number.format(queue.candidates)} items were received; ` +
    `the ${risk.length} ranked here hold about ${percent(queue.expected_share)} of the estimated value at risk.`;
  const list = (title, cases) => cases.length ? [
    el("h2", { textContent: `${title} (${cases.length})` }),
    el("ol", {}, ...cases.map((c) => {
      const button = el("button", { className: "case", onclick: attempt(() => openCase(c.case_id)) },
        el("span", { className: "rank", textContent: c.rank }),
        el("span", { textContent: `${c.item_key} · value ${number.format(c.order_value)}` }),
        el("span", { className: `status-${c.status}`, textContent: c.status === "open" ? "" : STATUS[c.status] }),
        el("span", { className: "why", textContent: reason(c) }));
      button.dataset.id = c.case_id;
      return el("li", {}, button);
    })),
  ] : [];
  $("queue").replaceChildren(...list("Control alerts", control), ...list("Ranked by estimated value at risk", risk));
  mark();
}

function mark() {
  for (const b of $("queue").querySelectorAll(".case")) b.setAttribute("aria-current", String(Number(b.dataset.id) === current?.case_id));
}

async function openCase(id) {
  current = await api(`/cases/${id}`);
  mark();
  drawCase();
}

function drawCase() {
  const c = current, decided = "needed_manual_unblock" in c;
  const triggers = new Set(c.alerts.flatMap((a) => a.trigger_ids));
  const facts = { Vendor: c.item.vendor, "Order value": `${number.format(c.order_value)} (scaled units, not currency)`, "Matching policy": c.item.policy,
    Spend: [c.item.spend_area, c.item.sub_spend_area].filter(Boolean).join(" / ") || "Not recorded" };
  if (c.lane === "risk") facts["Why it is here"] = `${reason({ ...c, alerts: 0 })}. Estimated chance of a manual unblock: ${percent(c.reason.vendor_rate)}, times order value.`;
  $("detail").replaceChildren(
    el("h2", { textContent: c.item_key }),
    el("span", { className: `status-${c.status}`, textContent: STATUS[c.status] }),
    el("dl", {}, ...Object.entries(facts).flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", { textContent: v })])),
    ...(c.alerts.length ? [el("h3", { textContent: "Control alerts" }), ...c.alerts.map((a) => el("p", {},
      el("span", { className: `severity-${a.severity}`, textContent: a.title }),
      el("span", { className: "muted", textContent: ` (${a.severity} severity). Rule out first: ${a.innocent_explanation.toLowerCase()}.` })))] : []),
    el("h3", { textContent: "Events" }),
    el("table", {}, el("thead", {}, el("tr", {}, ...["When (UTC)", "What", "Who"].map((t) => el("th", { scope: "col", textContent: t })))),
      el("tbody", {}, ...c.events.map((e) => el("tr", { className: `${triggers.has(e.event_id) ? "trigger" : ""} ${e.later ? "later" : ""}` },
        el("td", { className: "number", textContent: when(e.event_ts) }),
        el("td", { textContent: e.activity + (triggers.has(e.event_id) ? " (broke the control)" : "") + (e.later ? " (known later)" : "") }),
        el("td", { textContent: e.user_id }))))),
    decided ? afterwards(c) : decisionForm(c),
    ...(c.history.length ? [el("h3", { textContent: "Review history" }), ...c.history.map((h) =>
      el("p", { textContent: `${when(h.at)}, ${h.actor}: ${h.action}${h.detail.outcome ? ` "${STATUS[h.detail.outcome]}"` : ""}${h.detail.note ? `. ${h.detail.note}` : ""}` }))] : []),
  );
  $("detail").scrollTop = 0;
  // On a phone the page itself scrolls, so the next case could otherwise open above the screen.
  if ($("detail").getBoundingClientRect().top < 0) $("detail").scrollIntoView();
}

function decisionForm(c) {
  if (user.role === "auditor") return el("p", { className: "muted", textContent: "Auditors can read cases but not decide them." });
  const note = el("textarea", { rows: 3, maxLength: 1000, id: "note" });
  const error = el("p", { className: "error" });
  error.setAttribute("role", "alert");
  const button = (outcome, label) => el("button", { type: "button", textContent: label, onclick: async (event) => {
    const all = event.target.parentElement.querySelectorAll("button");
    all.forEach((b) => (b.disabled = true));
    try {
      await api(`/cases/${c.case_id}/decision`, { outcome, note: note.value, version: c.version });
      say(`${c.item_key}: ${STATUS[outcome].toLowerCase()}`);
      await refresh(c.case_id);
    } catch (e) { error.textContent = e.message; all.forEach((b) => (b.disabled = false)); }
  } });
  return el("form", { className: "decision", onsubmit: (e) => e.preventDefault() },
    el("h3", { textContent: "Your decision" }),
    el("label", { htmlFor: "note", textContent: "Note (required unless there is no problem)" }), note, error,
    el("div", { className: "actions" }, button("problem", "Problem"), button("no_problem", "No problem"), button("waiting", "Waiting for information")));
}

function afterwards(c) {
  const known = c.needed_manual_unblock;
  const text = known === null ? "Later events are now shown above."
    : known ? "In the real records, a person did remove a payment block on this item within 60 days."
    : "In the real records, nobody removed a payment block by hand on this item within 60 days.";
  const next = queue.cases.find((x) => x.status === "open");
  return el("div", {}, el("h3", { textContent: "What happened next" }), el("p", { textContent: text }),
    el("div", { className: "actions" },
      next && user.role !== "auditor" ? el("button", { className: "primary", textContent: "Next open case", onclick: attempt(() => openCase(next.case_id)) }) : null,
      user.role === "lead" ? el("button", { textContent: "Reopen", onclick: (e) => e.target.replaceWith(reopenForm(c)) }) : null));
}

function reopenForm(c) {
  const note = el("input", { required: true, minLength: 5, maxLength: 1000, placeholder: "Why reopen it?" });
  note.setAttribute("aria-label", "Why reopen it?");
  return el("form", { className: "actions", onsubmit: (e) => { e.preventDefault(); attempt(async () => {
    await api(`/cases/${c.case_id}/reopen`, { note: note.value, version: c.version });
    await refresh(c.case_id);
  })(); } }, note, el("button", { textContent: "Reopen case" }));
}

async function refresh(id) {
  queue = await api(`/queue/${queue.day}`);
  drawQueue();
  await openCase(id);
}

async function showAudit(before) {
  const rows = await api(`/audit${before ? `?before=${before}` : ""}`);
  current = null; mark();
  $("detail").replaceChildren(el("h2", { textContent: "Audit log" }), el("p", { className: "muted", textContent: "Newest first. Entries cannot be changed or deleted." }),
    el("table", {}, el("tbody", {}, ...rows.map((r) => el("tr", {},
      el("td", { className: "number", textContent: when(r.at) }), el("td", { textContent: r.actor }),
      el("td", { textContent: [r.action, r.item_key, r.detail.outcome && STATUS[r.detail.outcome], r.detail.note].filter(Boolean).join(" · ") }))))),
    ...(rows.length === 50 ? [el("button", { textContent: "Older entries", onclick: attempt(() => showAudit(rows.at(-1).entry_id)) })] : []));
}

$("login-form").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target, error = form.querySelector(".error");
  error.textContent = "";
  try {
    await api("/login", { username: form.username.value, password: form.password.value });
    form.reset();
    await start();
  } catch (e) { error.textContent = e.message; }
};
$("start-demo").onclick = async () => {
  const error = $("login-form").querySelector(".error");
  error.textContent = "";
  try { await api("/demo", {}); await start(); } catch (e) { error.textContent = e.message; }
};
$("logout").onclick = attempt(async () => { await api("/logout", {}); showLogin(); });
$("day").onchange = attempt(openDay);
const step = (by) => attempt(async () => { $("day").selectedIndex += by; await openDay(); });
$("previous-day").onclick = step(-1);
$("next-day").onclick = step(1);
$("show-audit").onclick = attempt(() => showAudit());
start().catch(showLogin);
