// Everything shown here can contain text from players and mods, so it is only ever added to the
// page as text (never as HTML).

const $ = (id) => document.getElementById(id);
const VIEWS = ["console", "world", "players", "mods", "settings", "backups"];
const STATE_LABELS = {
  running: "Running", starting: "Starting", stopping: "Stopping", stopped: "Stopped",
  updating: "Updating", "backing up": "Backing up", restoring: "Restoring", wiping: "Wiping the world", crashed: "Crashed", error: "Error", offline: "Panel unreachable",
};
let status = null;
let view = "";

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined && child !== ""));
  return node;
}

function toast(text, bad = false) {
  const node = el("div", { className: bad ? "toast bad" : "toast", textContent: text });
  $("toasts").append(node);
  setTimeout(() => node.remove(), bad ? 10000 : 4000);
}

async function api(path, { method = "GET", data } = {}) {
  const headers = { "X-Panel-Request": "1" };
  if (data !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(`/api/${path}`, { method, headers, body: data && JSON.stringify(data) });
  } catch {
    throw new Error("The panel cannot be reached.");
  }
  const text = await response.text();
  let result = {};
  try { result = JSON.parse(text); } catch { result = { error: text }; }
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);
  return result;
}

// Runs an action from a click or submit, and reports a failure instead of losing it.
const attempt = (action) => async (event) => {
  try { await action(event); } catch (error) { toast(error.message, true); }
};

function ask({ title, text = "", ok, fields = [] }) {
  const dialog = $("dialog");
  $("dialog-title").textContent = title;
  $("dialog-text").textContent = text;
  $("dialog-ok").textContent = ok;
  $("dialog-fields").replaceChildren(...fields);
  dialog.returnValue = "cancel";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
  });
}

function bytes(n) {
  if (n == null) return "–";
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`;
  return n >= 1024 ** 2 ? `${Math.round(n / 1024 ** 2)} MB` : `${Math.ceil(n / 1024)} KB`;
}

function duration(seconds) {
  const m = Math.max(0, Math.floor(seconds / 60));
  if (m < 60) return `${m} min`;
  if (m < 1440) return `${Math.floor(m / 60)} h ${m % 60} min`;
  return `${Math.floor(m / 1440)} d ${Math.floor((m % 1440) / 60)} h`;
}

// ---- status -------------------------------------------------------------------------------

function showStatus() {
  const state = status?.state ?? "offline";
  $("state").dataset.state = state;
  $("state-text").textContent = STATE_LABELS[state] + (status?.message ? `. ${status.message}` : "");
  const running = status?.running ?? false;
  const busy = status?.busy ?? true;
  for (const button of document.querySelectorAll("[data-action]")) {
    const action = button.dataset.action;
    button.disabled = busy;
    if (action === "start") button.hidden = !status || running || !status.installed;
    else if (action === "update") button.hidden = !status;
    else button.hidden = !status || !running;
  }
  $("restart-banner").hidden = !status?.restart_needed;
  if (!status) return;
  const facts = [
    ["Game version", status.version || "–"],
    ["Steam build", status.build ? `${status.build} (${status.branch})` : "–"],
    ["Uptime", running && status.started_at ? duration(Date.now() / 1000 - status.started_at) : "–"],
    ["Processor", status.usage.cpu == null ? "–" : `${status.usage.cpu}%`],
    ["Memory", bytes(status.usage.memory)],
    ["Free disk space", bytes(status.usage.disk_free)],
    ["Game port", String(status.game_port)],
  ];
  $("facts").replaceChildren(...facts.map(([k, v]) => el("div", {}, el("dt", { textContent: k }), el("dd", { textContent: v }))));
}

async function refreshStatus() {
  const { finished: before, state: stateBefore } = status ?? {};
  try { status = await api("status"); } catch { status = null; }
  showStatus();
  // An update, backup or restore has ended: what the page shows may be out of date.
  if (before !== undefined && status && status.finished !== before) {
    if (view !== "settings") await loaders.settings();
    if (loaders[view]) await loaders[view]();
  } else if (view === "world" && stateBefore !== undefined && status?.state !== stateBefore) {
    await loadWorld();
  }
}

const CONFIRM = {
  restart: ["Restart the server?", "The world is saved first. Players are disconnected.", "Restart"],
  stop: ["Stop the server?", "The world is saved first. Players are disconnected.", "Stop"],
  update: ["Update the game?", "The server stops while SteamCMD checks and updates the files, then starts again if it was running.", "Update"],
};

document.addEventListener("click", attempt(async (event) => {
  const action = event.target.closest?.("[data-action]")?.dataset.action;
  if (!action) return;
  if (CONFIRM[action]) {
    const [title, text, ok] = CONFIRM[action];
    if (!(await ask({ title, text, ok }))) return;
  }
  await api(`server/${action}`, { method: "POST" });
  await refreshStatus();
}));

// ---- console ------------------------------------------------------------------------------

const MAX_LINES = 3000;
const matches = (node) => node.textContent.toLowerCase().includes($("log-filter").value.toLowerCase());

function lineClass({ source, text }) {
  if (source !== "game") return source;
  if (/ (ERR|EXC) /.test(text)) return "err";
  if (/ WRN /.test(text)) return "warn";
  return "";
}

let pending = [];
function flushLog() {
  const box = $("log");
  const nodes = pending.map((item) => el("div", { className: lineClass(item), textContent: item.text }));
  pending = [];
  if ($("log-filter").value) nodes.forEach((node) => { node.hidden = !matches(node); });
  box.append(...nodes);
  while (box.childElementCount > MAX_LINES) box.firstChild.remove();
  if ($("follow").checked) box.scrollTop = box.scrollHeight;
}

new EventSource("/api/log").onmessage = (event) => {
  if (!pending.length) setTimeout(flushLog, 100);
  pending.push(JSON.parse(event.data));
};

$("log-filter").addEventListener("input", () => {
  for (const node of $("log").children) node.hidden = !matches(node);
});
$("follow").addEventListener("change", flushLog);

const history = [];
let historyAt = 0;
$("command").addEventListener("keydown", (event) => {
  if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
  event.preventDefault();
  historyAt = Math.min(history.length, Math.max(0, historyAt + (event.key === "ArrowUp" ? -1 : 1)));
  $("command").value = history[historyAt] ?? "";
});
$("command-form").addEventListener("submit", attempt(async (event) => {
  event.preventDefault();
  const command = $("command").value.trim();
  if (!command) return;
  $("command").value = "";
  history.push(command);
  historyAt = history.length;
  await api("command", { method: "POST", data: { command } });
}));

// ---- world --------------------------------------------------------------------------------

const run = async (command, quiet = false) => (await api("command", { method: "POST", data: { command, quiet } })).output;
// The game's console cannot escape quotes, so they are replaced.
const quoted = (text) => `"${text.replace(/["\x00-\x1f\x7f]/g, "'")}"`;

async function runAndTell(command, message) {
  const output = await run(command);
  toast(message || output.join(" ") || "Done.");
}

const WORLD_ACTIONS = [
  ["Save world", "saveworld", "The world is saved."],
  ["Call an airdrop", "spawnairdrop", "An airdrop is on its way."],
  ["Send a wandering horde", "spawnwandering h", "", "Send a wandering horde?", "Zombies come for the players who are online."],
  ["Kill all enemies", "killall", "The enemies in loaded areas are gone.", "Kill all enemies?", "This removes every zombie and hostile animal in the loaded parts of the world."],
];
$("world-actions").append(...WORLD_ACTIONS.map(([label, command, message, title, text]) =>
  el("button", { type: "button", textContent: label, onclick: attempt(async () => {
    if (title && !(await ask({ title, text, ok: label }))) return;
    await runAndTell(command, message);
  }) })));

$("say-form").addEventListener("submit", attempt(async (event) => {
  event.preventDefault();
  await runAndTell(`say ${quoted($("say").value)}`, "The message was sent.");
  $("say").value = "";
}));

async function readTime() {
  const match = /Day (\d+), (\d+):(\d+)/.exec((await run("gettime", true)).join(" "));
  if (!match) throw new Error("The game did not tell the time.");
  $("time-now").textContent = `day ${match[1]}, ${match[2]}:${match[3]}`;
  return match.slice(1).map(Number);
}
async function setTime(day, hour, minute) {
  await run(`settime ${day} ${hour} ${minute}`);
  await readTime();
  toast(`It is now ${$("time-now").textContent}.`);
}
// "settime day" and "settime night" would send the world back to day 1 or 2, so this works out
// the next morning or night from the current day instead.
const skipTo = (target) => attempt(async () => {
  const [day, hour] = await readTime();
  await setTime(hour < target ? day : day + 1, target, 0);
});
$("time-morning").addEventListener("click", skipTo(7));
$("time-night").addEventListener("click", skipTo(22));
$("time-form").addEventListener("submit", attempt(async (event) => {
  event.preventDefault();
  await setTime($("time-day").valueAsNumber, $("time-hour").valueAsNumber, $("time-minute").valueAsNumber);
}));

$("weather-form").addEventListener("submit", attempt(async (event) => {
  event.preventDefault();
  await runAndTell(`weather ${$("weather-kind").value} ${$("weather-value").valueAsNumber}`, "The weather is changing.");
}));
$("weather-reset").addEventListener("click", attempt(() => runAndTell("weather defaults", "The weather is back to normal.")));

let rules = new Map();
function showRule() { $("rule-value").value = rules.get($("rule-name").value) ?? ""; }
$("rule-name").addEventListener("change", showRule);
$("rule-form").addEventListener("submit", attempt(async (event) => {
  event.preventDefault();
  const name = $("rule-name").value;
  const value = $("rule-value").value.trim();
  await runAndTell(`setgamepref ${name} ${/^[\w.-]+$/.test(value) ? value : quoted(value)}`);
  rules.set(name, value);
}));

async function loadWorld() {
  const on = status?.state === "running";
  $("world-on").hidden = !on;
  $("world-off").hidden = on;
  if (!on) return;
  const [day, hour, minute] = await readTime();
  $("time-day").value = day;
  $("time-hour").value = hour;
  $("time-minute").value = minute;
  rules = new Map((await run("getgamepref", true)).map((line) => /^GamePref\.(\w+) = ?(.*)$/.exec(line)?.slice(1))
    // Client-only values, and those that only make sense before the start.
    .filter((rule) => rule && !/^(UNUSED|Discord|Debug|Web|Server|Connect|Create|Eula|Game(Mode|Name|World|Version|Guid|Save)|World|UserWorld|Language|Player(Name|Auto)|Selection|Favorite|NoGraphics|Terminal|SandboxCode|SandboxPreset|Region|EAC|DynamicSpawner)/.test(rule[0])));
  $("rule-name").replaceChildren(...[...rules.keys()].map((name) => el("option", { value: name, textContent: name })));
  showRule();
}

$("wipe").addEventListener("click", attempt(async () => {
  const { saves } = await api("world/saves");
  if (!saves.length) throw new Error("There is no saved world to wipe.");
  const word = el("input", { required: true, pattern: "DELETE", autocomplete: "off", spellcheck: false, title: "DELETE, in capital letters" });
  const backup = el("input", { type: "checkbox", checked: true });
  const text = `This deletes ${saves.join(" and ")}: all buildings, items, characters and progress. Players are disconnected. The map stays the same; for another random map, change WorldGenSeed in the settings first.`;
  const fields = [el("label", { className: "check" }, backup, "Create a backup first"), el("label", {}, "Type DELETE to confirm", word)];
  if (!(await ask({ title: "Wipe the world?", text, ok: "Wipe world", fields }))) return;
  await api("world/wipe", { method: "POST", data: { confirm: word.value, saves, backup: backup.checked } });
  await refreshStatus();
}));

// ---- players ------------------------------------------------------------------------------

async function banFields(name, player) {
  const amount = el("input", { type: "number", min: 1, max: 1000, value: 1, required: true });
  const unit = el("select", {}, ...["hours", "days", "weeks", "months", "years"].map((u) => el("option", { value: u, textContent: u })));
  unit.value = "days";
  const reason = el("input", { maxLength: 200 });
  const fields = [el("label", {}, "Length", amount), el("label", {}, "Unit", unit), el("label", {}, "Reason", reason)];
  if (!(await ask({ title: `Ban ${name}?`, ok: "Ban", fields }))) return;
  await playerAction("ban", { player, amount: amount.valueAsNumber, unit: unit.value, reason: reason.value });
}

async function kick(name, player) {
  const reason = el("input", { maxLength: 200 });
  if (!(await ask({ title: `Kick ${name}?`, text: "They can join again right away.", ok: "Kick", fields: [el("label", {}, "Reason", reason)] }))) return;
  await playerAction("kick", { player, reason: reason.value });
}

async function message(name, player) {
  const text = el("input", { maxLength: 200, required: true });
  if (!(await ask({ title: `Message to ${name}`, ok: "Send", fields: [el("label", {}, "Message", text)] }))) return;
  await runAndTell(`sayplayer ${player} ${quoted(text.value)}`, "The message was sent.");
}

async function give(name, player) {
  const item = el("input", { required: true, pattern: "[A-Za-z0-9_:.\\-]+", spellcheck: false, placeholder: "for example drinkJarBoiledWater" });
  const amount = el("input", { type: "number", min: 1, max: 100000, value: 1, required: true });
  const quality = el("input", { type: "number", min: 1, max: 6, placeholder: "only for tools, weapons and armor" });
  const fields = [el("label", {}, "Item name", item), el("label", {}, "Amount", amount), el("label", {}, "Quality", quality)];
  const text = "The item is dropped in front of the player. To look up a name, type listitems and a part of it in the console.";
  if (!(await ask({ title: `Give ${name} an item`, text, ok: "Give", fields }))) return;
  await runAndTell(`give ${player} ${item.value} ${amount.value} ${quality.value}`.trim());
}

async function makeAdmin(name, player) {
  if (!(await ask({ title: `Make ${name} an admin?`, text: "They get full access to every console command in the game.", ok: "Make admin" }))) return;
  await playerAction("admin", { player, level: 0 });
}

async function playerAction(action, data) {
  const { output } = await api(`players/${action}`, { method: "POST", data });
  toast(output.join(" ") || "The command was sent.");
  // The game rewrites its access file a moment after the command.
  setTimeout(() => { if (view === "players") loadPlayers().catch(() => {}); }, 1000);
}

const LISTS = [
  ["admins", "Admins", "unadmin", "Remove admin", (e) => `Permission level ${e.level}`],
  ["bans", "Banned players", "unban", "Remove ban", (e) => [e.until && `Until ${e.until}`, e.reason].filter(Boolean).join(". ")],
];

function showAccess(data) {
  $("access").replaceChildren(...LISTS.filter(([key]) => data[key].length).map(([key, title, action, label, about]) =>
    el("div", { className: "group" }, el("h3", { textContent: title }),
      el("ul", { className: "list" }, ...data[key].map((entry) => el("li", {},
        el("div", { className: "what" }, el("strong", { textContent: entry.name || entry.id }),
          el("p", { className: "meta", textContent: [entry.name && entry.id, about(entry)].filter(Boolean).join(" · ") })),
        el("button", { type: "button", textContent: label, onclick: attempt(() => playerAction(action, { player: entry.id })) })))))));
}

async function loadPlayers() {
  const data = await api("players");
  const { players } = data;
  showAccess(data);
  showWhitelist(data.whitelist);
  const listed = new Set(data.whitelist?.entries.map((e) => e.id));
  if (!players.length) {
    const text = status?.state === "running" ? "Nobody is online." : "The server is not running.";
    $("players").replaceChildren(el("p", { className: "empty", textContent: text }));
    return;
  }
  $("players").replaceChildren(el("ul", { className: "list" }, ...players.map((p) => {
    // The platform id survives a reconnect; the entity id is the fallback.
    const id = p.platform_id || String(p.entity_id);
    return el("li", {},
      el("div", { className: "what" },
        el("h3", { textContent: p.name }),
        el("p", { className: "meta", textContent: `Level ${p.level}, health ${p.health}, ${p.zombies} zombie kills, ${p.deaths} deaths, ping ${p.ping} ms` }),
        el("p", { className: "meta", textContent: id })),
      el("div", { className: "do" },
        el("button", { type: "button", textContent: "Message", onclick: attempt(() => message(p.name, p.entity_id)) }),
        el("button", { type: "button", textContent: "Give item", onclick: attempt(() => give(p.name, p.entity_id)) }),
        el("button", { type: "button", textContent: "Kick", onclick: attempt(() => kick(p.name, id)) }),
        el("button", { type: "button", textContent: "Ban", onclick: attempt(() => banFields(p.name, id)) }),
        el("button", { type: "button", textContent: "Make admin", onclick: attempt(() => makeAdmin(p.name, id)) }),
        data.whitelist && p.platform_id && !listed.has(id)
          ? el("button", { type: "button", textContent: "Whitelist", onclick: attempt(() => changeWhitelist("add", { player: id, name: p.name })) }) : null));
  })));
}

$("offline-form").addEventListener("submit", attempt(async (event) => {
  event.preventDefault();
  const player = $("offline-id").value.trim();
  const action = event.submitter?.value;
  if (action === "ban") await banFields(player, player);
  else await makeAdmin(player, player);
}));

async function changeWhitelist(action, data = {}) {
  const { message } = await api(`whitelist/${action}`, { method: "POST", data });
  toast(message);
  await loadPlayers();
}

function showWhitelist(list) {
  const button = $("whitelist-switch");
  $("whitelist-form").hidden = !list;
  button.hidden = !list?.entries.length;
  $("whitelist").replaceChildren();
  if (!list) {
    $("whitelist-state").textContent = "Start the server to see and change the whitelist.";
    return;
  }
  const { on, entries } = list;
  $("whitelist-state").textContent = on
    ? "On. Only these players and admins can join."
    : `Off. It does not limit who can join. ${entries.length ? "These entries are kept for when you turn it on." : "Add a player to be able to turn it on."}`;
  button.textContent = on ? "Turn off" : "Turn on";
  button.onclick = attempt(async () => {
    const [title, text] = on
      ? ["Turn the whitelist off?", "Players who are not on it can join too. The entries are kept, so you can turn it on again."]
      : ["Turn the whitelist on?", "From then on, only the players on it and admins can join."];
    if (await ask({ title, text, ok: button.textContent })) await changeWhitelist(on ? "off" : "on");
  });
  if (!entries.length) return;
  const active = entries.filter((e) => e.active).length;
  $("whitelist").append(el("ul", { className: "list" }, ...entries.map((entry) => el("li", {},
    el("div", { className: "what" }, el("strong", { textContent: entry.name || entry.id }),
      el("p", { className: "meta", textContent: [entry.name && entry.id, entry.group && "Steam group", on && !entry.active && "Saved, but not active"].filter(Boolean).join(" · ") })),
    el("button", { type: "button", textContent: "Remove", onclick: attempt(async () => {
      const last = entry.active && active === 1;
      if (last && !(await ask({ title: `Remove ${entry.name || entry.id}?`, text: "This is the last active entry. The whitelist turns off, and does not limit who can join anymore.", ok: "Remove" }))) return;
      await changeWhitelist("remove", { player: entry.id });
    }) })))));
}

$("whitelist-form").addEventListener("submit", attempt(async (event) => {
  event.preventDefault();
  await changeWhitelist("add", { player: $("whitelist-id").value.trim(), name: $("whitelist-name").value });
  event.target.reset();
}));

// ---- mods ---------------------------------------------------------------------------------

function modRow(mod) {
  const about = [mod.version && `Version ${mod.version}`, mod.author && `by ${mod.author}`].filter(Boolean).join(" ");
  const title = mod.display_name || mod.name || mod.folder;
  const facts = [about, `Folder ${mod.folder}`, mod.has_code && "Contains code"].filter(Boolean).join(" · ");
  const change = (action) => attempt(async () => {
    try { await api(`mods/${action}`, { method: "POST", data: { folder: mod.folder } }); }
    finally { await Promise.all([loadMods(), refreshStatus()]); }
  });
  const website = /^https?:\/\//i.test(mod.website)
    ? el("a", { href: mod.website, target: "_blank", rel: "noopener noreferrer", textContent: "Website" }) : null;
  return el("li", { className: mod.enabled ? "" : "off" },
    el("div", { className: "what" },
      el("h3", { textContent: title }),
      mod.description ? el("p", { textContent: mod.description }) : null,
      el("p", { className: "meta" }, facts, website ? " · " : null, website),
      mod.error ? el("p", { className: "problem", textContent: mod.error }) : null),
    mod.builtin ? el("span", { className: "muted", textContent: "Part of the game" })
      : el("div", { className: "do" },
        el("label", { className: "check" },
          el("input", { type: "checkbox", checked: mod.enabled, onchange: change(mod.enabled ? "disable" : "enable") }), "Enabled"),
        el("button", { type: "button", textContent: "Delete", onclick: attempt(async () => {
          if (await ask({ title: `Delete ${title}?`, text: "The mod's files are removed from the server, including settings stored in its folder. Worlds that use its blocks or items may stop loading.", ok: "Delete" })) await change("delete")();
        }) })));
}

function loaderRow({ active }) {
  const change = (action) => attempt(async () => {
    try { await api(`loader/${action}`, { method: "POST" }); }
    finally { await Promise.all([loadMods(), refreshStatus()]); }
  });
  return el("li", { className: active ? "" : "off" },
    el("div", { className: "what" },
      el("h3", { textContent: "BepInEx mod loader" }),
      el("p", { textContent: "Came with one of your mods and starts together with the game. Mods that need it do not work without it." })),
    el("div", { className: "do" },
      el("label", { className: "check" },
        el("input", { type: "checkbox", checked: active, onchange: change(active ? "disable" : "enable") }), "Enabled"),
      el("button", { type: "button", textContent: "Delete", onclick: attempt(async () => {
        if (await ask({ title: "Delete the BepInEx mod loader?", text: "Its settings are deleted too. Mods that need it stop working until you upload it again.", ok: "Delete" })) await change("delete")();
      }) })));
}

async function loadMods() {
  const { mods, eac_enabled, loader } = await api("mods");
  const own = mods.filter((mod) => !mod.builtin);
  $("eac-note").hidden = !(eac_enabled && own.some((mod) => mod.enabled && mod.has_code));
  const builtin = mods.filter((mod) => mod.builtin);
  $("mods").replaceChildren(
    own.length || loader.installed ? el("ul", { className: "list" }, loader.installed ? loaderRow(loader) : null, ...own.map(modRow)) : el("p", { className: "empty", textContent: "No mods are installed yet." }),
    builtin.length ? el("details", {}, el("summary", { textContent: `Included with the game (${builtin.length})` }), el("ul", { className: "list" }, ...builtin.map(modRow))) : "");
}

$("eac-off").addEventListener("click", attempt(async () => {
  await api("config", { method: "PUT", data: { values: { EACEnabled: "false" } } });
  toast("Easy Anti-Cheat is turned off from the next restart.");
  await Promise.all([loadMods(), refreshStatus()]);
}));

// Sends one file and resolves to the answer, or to null after reporting a failure.
function upload(file, path, list, busyText) {
  const text = el("span", { textContent: file.name });
  const bar = el("progress", { max: 1, value: 0 });
  const row = el("li", {}, text, bar);
  $(list).append(row);
  // fetch() cannot report upload progress, so this uses XMLHttpRequest.
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    xhr.setRequestHeader("X-Panel-Request", "1");
    xhr.setRequestHeader("X-Filename", encodeURIComponent(file.name));
    xhr.upload.onprogress = (event) => { bar.value = event.loaded / event.total; };
    xhr.upload.onload = () => { bar.removeAttribute("value"); text.textContent = `${file.name}: ${busyText}`; };
    xhr.onloadend = () => {
      row.remove();
      let result = {};
      try { result = JSON.parse(xhr.responseText); } catch { /* handled below */ }
      if (xhr.status !== 200) {
        toast(`${file.name}: ${result.error || "the upload failed."}`, true);
        result = null;
      }
      resolve(result);
    };
    xhr.send(file);
  });
}

async function uploadAll(files) {
  for (const file of files) {
    const result = await upload(file, "/api/mods", "uploads", "unpacking");
    if (!result) continue;
    const parts = [];
    if (result.installed.length) parts.push(`installed ${result.installed.join(", ")}`);
    if (result.updated.length) parts.push(`replaced ${result.updated.join(", ")}`);
    if (result.skipped.length) parts.push(`skipped ${result.skipped.join(", ")} (already part of the game)`);
    toast(`${file.name}: ${parts.join("; ")}`);
  }
  await Promise.all([loadMods(), refreshStatus()]);
}
$("mod-files").addEventListener("change", attempt(async (event) => {
  const files = [...event.target.files];
  event.target.value = "";
  await uploadAll(files);
}));
for (const type of ["dragover", "dragleave", "drop"]) {
  $("drop").addEventListener(type, (event) => {
    event.preventDefault();
    $("drop").classList.toggle("over", type === "dragover");
    if (type === "drop") attempt(uploadAll)([...event.dataTransfer.files]);
  });
}

// ---- backups ------------------------------------------------------------------------------

function backupRow(backup) {
  const when = new Date((backup.created ?? backup.modified) * 1000).toLocaleString();
  const facts = [bytes(backup.size), backup.world && `World ${backup.world}`, backup.game_version && `Game ${backup.game_version}`];
  return el("li", {},
    el("div", { className: "what" },
      el("h3", { textContent: [when, backup.server_name].filter(Boolean).join(" · ") }),
      el("p", { className: "meta", textContent: facts.filter(Boolean).join(" · ") }),
      el("p", { className: "meta", textContent: backup.file }),
      backup.error ? el("p", { className: "problem", textContent: backup.error }) : null),
    el("div", { className: "do" },
      el("a", { className: "button", href: `/api/backups/${encodeURIComponent(backup.file)}`, textContent: "Download" }),
      backup.error ? null : el("button", { type: "button", textContent: "Restore", onclick: attempt(async () => {
        const text = "This replaces the worlds, players, settings and mods on this server. Create a backup first if you want to keep them. Players are disconnected.";
        if (!(await ask({ title: `Restore the backup from ${when}?`, text, ok: "Restore" }))) return;
        await api("backups/restore", { method: "POST", data: { file: backup.file } });
        await refreshStatus();
      }) }),
      el("button", { type: "button", textContent: "Delete", onclick: attempt(async () => {
        if (!(await ask({ title: `Delete the backup from ${when}?`, text: "This cannot be undone.", ok: "Delete" }))) return;
        await api("backups/delete", { method: "POST", data: { file: backup.file } });
        await loadBackups();
      }) })));
}

async function loadBackups() {
  const { backups } = await api("backups");
  $("backups").replaceChildren(backups.length
    ? el("ul", { className: "list" }, ...backups.map(backupRow))
    : el("p", { className: "empty", textContent: "There are no backups yet." }));
}

$("backup-create").addEventListener("click", attempt(async () => {
  const text = status?.running ? "The server saves and stops while the backup is made, then starts again. Players are disconnected." : "";
  if (!(await ask({ title: "Create a backup?", text, ok: "Create backup" }))) return;
  await api("backups", { method: "POST" });
  await refreshStatus();
}));
$("backup-file").addEventListener("change", attempt(async (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (file && (await upload(file, "/api/backups/import", "backup-uploads", "checking"))) {
    toast(`${file.name} is imported. Restore it to use it.`);
    await loadBackups();
  }
}));

// ---- settings -----------------------------------------------------------------------------

let settings = [];
const controls = new Map();
const readControl = (input) => (input.type === "checkbox" ? String(input.checked) : input.value);

function changedValues() {
  return Object.fromEntries(settings.filter((s) => controls.has(s.name) && readControl(controls.get(s.name)) !== s.value)
    .map((s) => [s.name, readControl(controls.get(s.name))]));
}

function showChanges() {
  const changed = changedValues();
  const count = Object.keys(changed).length;
  $("savebar").hidden = !count;
  $("save-count").textContent = `${count} unsaved ${count === 1 ? "change" : "changes"}`;
  for (const [name, input] of controls) input.closest(".setting").classList.toggle("changed", name in changed);
}

// A password box with an eye button that shows what is in it.
function withEye(input) {
  input.type = "password";
  input.autocomplete = "new-password"; // keeps the browser from filling in one of its own
  const eye = el("button", { type: "button", className: "eye", title: "Show password", "aria-label": "Show password" });
  eye.addEventListener("click", () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    eye.classList.toggle("off", show);
    eye.title = show ? "Hide password" : "Show password";
    eye.setAttribute("aria-label", eye.title);
  });
  return el("div", { className: "secret" }, input, eye);
}

function settingRow(setting) {
  const id = `setting-${setting.name}`;
  let input;
  if (setting.type === "bool") input = el("input", { type: "checkbox", id, checked: setting.value === "true" });
  else if (setting.options) {
    input = el("select", { id }, ...setting.options.map((o) => el("option", { value: o.value, textContent: `${o.value}: ${o.label}` })));
    input.value = setting.value;
  } else if (setting.type === "int") input = el("input", { type: "number", step: 1, id, value: setting.value });
  else input = el("input", { type: "text", id, value: setting.value, spellcheck: false, autocomplete: "off" });
  let list = null;
  if (setting.suggestions) {
    list = el("datalist", { id: `${id}-list` }, ...setting.suggestions.map((value) => el("option", { value })));
    input.setAttribute("list", list.id);
  }
  if (setting.locked) input.disabled = true;
  else controls.set(setting.name, input);
  const note = setting.extra ? "" : setting.locked ? "Managed by the container." : setting.value !== setting.default ? `Default: ${setting.default || "empty"}` : "";
  return el("div", { className: "setting" },
    el("div", {},
      el("label", { htmlFor: id, textContent: setting.name }),
      el("p", { textContent: [setting.description, note].filter(Boolean).join(" ") }),
      setting.extra ? el("button", { type: "button", textContent: "Remove", onclick: attempt(() => changeExtra("remove", { name: setting.name })) }) : null),
    /password$/i.test(setting.name) && !setting.locked && input.type === "text" ? withEye(input) : input, list ?? "");
}

async function changeExtra(action, data) {
  if (Object.keys(changedValues()).length) throw new Error("Save or discard your other changes first.");
  const result = await api(`config/extra/${action}`, { method: "POST", data });
  await Promise.all([loadSettings(), refreshStatus()]);
  return result;
}

function showExtra(open) {
  $("extra").hidden = !open;
  $("extra-open").hidden = open;
  if (open) $("extra-text").focus();
}
$("extra-open").addEventListener("click", () => showExtra(true));
$("extra-close").addEventListener("click", () => showExtra(false));
$("extra-add").addEventListener("click", attempt(async () => {
  const { added } = await changeExtra("add", { text: $("extra-text").value });
  $("extra-text").value = "";
  showExtra(false);
  toast(`Added ${added.join(", ")}.`);
}));

async function loadSettings() {
  const result = await api("config");
  settings = result.settings;
  controls.clear();
  if (!settings.length) {
    $("config").replaceChildren(el("p", { className: "empty", textContent: "The settings appear here once the game is installed." }));
  } else {
    const groups = Map.groupBy(settings, (s) => s.section);
    $("config").replaceChildren(...[...groups].map(([name, items]) =>
      el("div", { className: "group" }, name ? el("h3", { textContent: name }) : null,
        items[0].extra && !result.extras_active ? el("p", { className: "muted intro", textContent: "Not in use: the game only gets these while the BepInEx mod loader is installed and enabled, because it does not start with settings it does not know." }) : null,
        ...items.map(settingRow))));
  }
  showName();
  showChanges();
  filterSettings();
}

function showName() {
  const name = settings.find((s) => s.name === "ServerName")?.value;
  if (name) { $("server-name").textContent = name; document.title = `${name} · 7 Days to Die`; }
}

function filterSettings() {
  const query = $("config-filter").value.toLowerCase();
  for (const group of document.querySelectorAll("#config .group")) {
    const rows = [...group.querySelectorAll(".setting")];
    for (const row of rows) row.hidden = !row.textContent.toLowerCase().includes(query);
    group.hidden = rows.every((row) => row.hidden);
  }
}

$("config-filter").addEventListener("input", filterSettings);
$("config-form").addEventListener("input", showChanges);
$("config-reset").addEventListener("click", attempt(loadSettings));
$("config-form").addEventListener("submit", attempt(async (event) => {
  event.preventDefault();
  const values = changedValues();
  if (!Object.keys(values).length) return;
  await api("config", { method: "PUT", data: { values } });
  toast(status?.running ? "Saved. Restart the server to apply the changes." : "Saved.");
  await Promise.all([loadSettings(), refreshStatus()]);
}));
window.addEventListener("beforeunload", (event) => {
  if (Object.keys(changedValues()).length) event.preventDefault();
});

// ---- navigation ---------------------------------------------------------------------------

const loaders = {
  world: loadWorld,
  players: loadPlayers,
  mods: loadMods,
  backups: loadBackups,
  settings: async () => { if (!Object.keys(changedValues()).length) await loadSettings(); },
};

function navigate() {
  view = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "console";
  for (const name of VIEWS) $(`view-${name}`).hidden = name !== view;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#${view}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (view === "console") flushLog();
  if (loaders[view]) attempt(loaders[view])();
}

window.addEventListener("hashchange", navigate);
await refreshStatus();
attempt(loadSettings)();
navigate();
function poll() {
  if (document.hidden) return;
  refreshStatus().catch(() => {});
  if (view === "players" && !$("dialog").open) loadPlayers().catch(() => {});
}
setInterval(poll, 4000);
document.addEventListener("visibilitychange", poll);
