// Reachy Cat phone UI: polls /api/status, edits settings, starts/stops games.

const $ = (id) => document.getElementById(id);
const NUMBER_FIELDS = ["game_minutes", "cooldown_minutes", "max_games_per_day", "robot_height_m",
    "max_range_m", "laser_duty", "laser_yaw_offset_deg", "laser_pitch_offset_deg"];
const TEXT_FIELDS = ["quiet_start", "quiet_end", "laser_port"];
const BOOL_FIELDS = ["auto_mode", "fake_cat"];
let editing = null; // field the user is typing in: don't overwrite it from polling

function showError(msg) {
    const el = $("error");
    el.hidden = !msg;
    el.textContent = msg || "";
}

async function api(path, body) {
    const resp = await fetch(path, body === undefined ? {} : {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
    if (!resp.ok) {
        const detail = await resp.json().catch(() => ({}));
        throw new Error(JSON.stringify(detail.detail || resp.statusText));
    }
    return resp.json();
}

function fmtSeconds(s) {
    const m = Math.floor(s / 60), r = Math.floor(s % 60);
    return `${m}:${String(r).padStart(2, "0")}`;
}

function render(st) {
    const label = st.state === "playing" ? `playing${st.mode ? " · " + st.mode : ""}` : "watching";
    $("state").textContent = label;
    $("state").className = "chip " + st.state;
    $("cat-badge").textContent = st.cat_visible ? "cat in view" : "no cat";
    $("cat-badge").classList.toggle("on", st.cat_visible);
    $("laser-badge").textContent = st.laser_on ? "laser on" : "laser off";
    $("laser-badge").classList.toggle("laser", st.laser_on);
    $("games-today").textContent = st.games_today;

    $("game-info").textContent = st.state === "playing" && st.game_seconds_left != null
        ? `Game ends in ${fmtSeconds(st.game_seconds_left)}`
        : st.manual_start_pending ? "Waiting for the cat to show up…" : "";
    $("auto-info").textContent = st.settings.auto_mode
        ? (st.auto_start === "ready" ? "Ready: the next game starts when the cat appears." : `Not now: ${st.auto_start}.`)
        : "Automatic games are off.";
    $("hw-info").textContent = `Laser: ${st.laser}. Camera: ${st.camera_ok ? "ok" : "no picture"}. ` +
        `Perception: ${st.fps} Hz.` + (st.detector_error ? ` ${st.detector_error}` : "");

    for (const f of [...NUMBER_FIELDS, ...TEXT_FIELDS]) {
        if (f !== editing) $(f).value = st.settings[f];
    }
    for (const f of BOOL_FIELDS) $(f).checked = st.settings[f];
}

async function poll() {
    try {
        render(await api("/api/status"));
        showError("");
    } catch (e) {
        showError("Can't reach the app: " + e.message);
    }
}

async function save(field, value) {
    try {
        await api("/api/settings", { [field]: value });
        showError("");
    } catch (e) {
        showError(`Couldn't save ${field}: ${e.message}`);
    }
    poll();
}

for (const f of NUMBER_FIELDS) {
    $(f).addEventListener("focus", () => (editing = f));
    $(f).addEventListener("change", () => { editing = null; save(f, Number($(f).value)); });
}
for (const f of TEXT_FIELDS) {
    $(f).addEventListener("focus", () => (editing = f));
    $(f).addEventListener("change", () => { editing = null; save(f, $(f).value); });
}
for (const f of BOOL_FIELDS) {
    $(f).addEventListener("change", () => save(f, $(f).checked));
}
$("start").addEventListener("click", () => api("/api/game/start", {}).then(poll).catch((e) => showError(e.message)));
$("stop").addEventListener("click", () => api("/api/game/stop", {}).then(poll).catch((e) => showError(e.message)));

// The settings server can start before the app's routes exist: keep retrying.
poll();
setInterval(poll, 1000);
