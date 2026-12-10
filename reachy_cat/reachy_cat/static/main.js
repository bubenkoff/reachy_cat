// Reachy Cat phone UI: polls /api/status, edits settings, starts/stops games.

const $ = (id) => document.getElementById(id);
const NUMBER_FIELDS = ["game_minutes", "lure_minutes", "cooldown_minutes", "max_games_per_day", "robot_height_m",
    "max_range_m", "laser_duty", "laser_yaw_offset_deg", "laser_pitch_offset_deg", "voice_gap_s", "voice_volume"];
const TEXT_FIELDS = ["quiet_start", "quiet_end", "laser_port", "laser_mount", "cat_name", "voice_language"];
const HEAD_ON_FLOOR_M = 0.177; // head (laser) height when the robot stands on the floor
const BOOL_FIELDS = ["auto_mode", "nonstop", "quiet_hours", "daily_limit", "voice", "sounds", "record_frames", "fake_cat", "auto_recalibrate"];
let editing = null; // field the user is typing in: don't overwrite it from polling

function showError(msg) {
    const el = $("error");
    el.hidden = !msg;
    el.textContent = msg || "";
}

const CUES = { seen: "Sees the cat", start: "Game starts", chase: "Dot dashes off", near: "Cat almost caught it",
    shape: "Dot draws a shape", lost: "Cat went away" };
let phrasesShown = false;

function showPhrases(settings, defaults) {
    const box = $("phrase-editors");
    if (!defaults || (phrasesShown && box.contains(document.activeElement))) return;
    if (!phrasesShown) {
        box.innerHTML = Object.entries(CUES).map(([cue, title]) =>
            `<label>${title}<textarea id="ph-${cue}" rows="3"></textarea></label>`).join("");
    }
    for (const cue of Object.keys(CUES)) {
        const own = (settings.voice_phrases || {})[cue];
        const lines = own && own.length ? own : defaults[cue] || [];
        $("ph-" + cue).value = lines.join("\n");
        $("ph-" + cue).rows = Math.max(3, lines.length + 1);
    }
    phrasesShown = true;
}

function showVoice(v) {
    if (!v) return;
    $("voice-info").textContent = !v.key_set ? "No key saved: the built-in voice plays."
        : v.tts_error ? "⚠️ " + v.tts_error : `✓ Key saved · phrases voiced: ${v.tts_phrases}`;
}

document.addEventListener("DOMContentLoaded", () => {
    $("phrases-save").addEventListener("click", async () => {
        const own = {};
        for (const cue of Object.keys(CUES)) {
            own[cue] = $("ph-" + cue).value.split("\n").map((t) => t.trim()).filter(Boolean);
        }
        try { await api("/api/settings", { voice_phrases: own }); showError(null); } catch (e) { showError(e.message); }
    });
    $("phrases-generate").addEventListener("click", async () => {
        $("generate-info").textContent = "Writing phrases…";
        try {
            await api("/api/voice/generate", { prompt: $("voice_prompt").value });
            phrasesShown = false;
            $("generate-info").textContent = "Done: new phrases saved and being voiced.";
            showError(null);
            poll();
        } catch (e) { $("generate-info").textContent = ""; showError(e.message); }
    });
    $("phrases-reset").addEventListener("click", async () => {
        phrasesShown = false;
        try { await api("/api/settings", { voice_phrases: {} }); showError(null); } catch (e) { showError(e.message); }
    });
    const surface = $("surface_cm");
    surface.addEventListener("focus", () => { editing = "surface_cm"; });
    surface.addEventListener("blur", () => { editing = null; });
    surface.addEventListener("change", async () => {
        const h = Math.round((HEAD_ON_FLOOR_M + Number(surface.value || 0) / 100) * 1000) / 1000;
        try { await api("/api/settings", { robot_height_m: h }); showError(null); } catch (e) { showError(e.message); }
    });
    $("voice_volume").addEventListener("input", () => { $("volume-out").textContent = `${$("voice_volume").value}%`; });
    $("openai-key-save").addEventListener("click", async () => {
        try {
            showVoice(await api("/api/voice/key", { key: $("openai-key").value }));
            $("openai-key").value = "";
            showError(null);
        } catch (e) { showError(e.message); }
    });
});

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
    showVoice(st.voice);
    if (st.voice) showPhrases(st.settings, st.voice.defaults);
    if (document.activeElement !== $("voice_prompt")) $("voice_prompt").value = st.settings.voice_prompt || "";
    if (editing !== "surface_cm") {
        $("surface_cm").value = Math.max(0, Math.round((st.settings.robot_height_m - HEAD_ON_FLOOR_M) * 100));
    }
    const label = st.state === "playing" ? `playing${st.mode ? " · " + st.mode : ""}` : "watching";
    $("state").textContent = label;
    $("state").className = "chip " + st.state;
    $("cat-badge").textContent = st.cat_visible ? "cat in view" : "no cat";
    $("cat-badge").classList.toggle("on", st.cat_visible);
    $("laser-badge").textContent = st.laser_on ? "laser on" : "laser off";
    $("laser-badge").classList.toggle("laser", st.laser_on);
    const s = st.settings;
    $("games-summary").textContent = `${st.games_today} today · ` + (s.nonstop ? "non-stop" : s.auto_mode ? "automatic" : "manual");
    $("voice-summary").textContent = !s.voice && !s.sounds ? "off"
        : [s.voice ? (s.cat_name ? `${s.cat_name} · ` : "") + s.voice_language : null, s.sounds ? "sounds" : null, `${s.voice_volume}%`]
            .filter(Boolean).join(" · ");
    $("volume-out").textContent = `${s.voice_volume}%`;
    $("play-hint").textContent = s.nonstop
        ? `Starts right away. No cat in view: lures it for ${s.lure_minutes} min; with the cat it plays until you press Stop or the cat leaves.`
        : `Starts right away. No cat in view: lures it for ${s.lure_minutes} min; once the cat comes, a ${s.game_minutes}-min game.`;

    let info = st.luring_seconds_left != null ? `Luring the cat · ${fmtSeconds(st.luring_seconds_left)} left`
        : st.state === "playing" && st.game_seconds_left != null ? `Playing · ${fmtSeconds(st.game_seconds_left)} left`
        : st.state === "playing" ? "Playing (non-stop)"
        : st.manual_start_pending ? "Starting…" : "";
    if (st.state === "playing" && !st.laser_on && st.laser_off_reason) info += ` · laser off: ${st.laser_off_reason}`;
    $("game-info").textContent = info;
    $("auto-info").textContent = st.settings.nonstop ? "Non-stop: plays whenever the cat is in view."
        : st.settings.auto_mode
        ? (st.auto_start === "ready" ? "Ready: the next game starts when the cat appears." : `Not now: ${st.auto_start}.`)
        : "Automatic games are off.";
    renderAim(st);
    $("hw-info").textContent = `Laser: ${st.laser}. Camera: ${st.camera_ok ? "ok" : st.simulated_camera ? "simulated" : "no picture"}. ` +
        `Perception: ${st.fps} Hz` + (st.perf && st.perf.timings_ms.detect ? ` (detection ${Math.round(st.perf.timings_ms.detect)} ms)` : "") + "." +
        (st.perf && st.perf.recorded ? ` Saved pictures: ${Object.entries(st.perf.recorded).map(([k, v]) => `${k} ${v}`).join(", ")}.` : "") +
        (st.detector_error ? ` ${st.detector_error}` : "");

    for (const f of [...NUMBER_FIELDS, ...TEXT_FIELDS]) {
        if (f !== editing) $(f).value = st.settings[f];
    }
    for (const f of BOOL_FIELDS) $(f).checked = st.settings[f];
    $("max_games_per_day").disabled = !st.settings.daily_limit;
    for (const f of ["quiet_start", "quiet_end"]) $(f).disabled = !st.settings.quiet_hours;
}

function renderAim(st) {
    const c = st.calibration, chk = st.aim_check;
    let info;
    if (!c) info = "Not calibrated yet: the dot may land a few cm off. Mount the laser, then run steps 1 and 2.";
    else {
        info = `Calibrated ${c.when.replace("T", " ").slice(0, 16)}: the dot lands within about ${Math.max(c.rms_cm, 0.5).toFixed(1)} cm.`;
        if (!c.current) info += " Settings changed since (side or head height): calibrate again.";
    }
    if (chk && chk.samples) info += ` Live check during games: ${chk.median_cm} cm (${chk.samples} checks)` +
        (chk.drifted ? ". The aim has drifted: recalibrating when the room is clear." : ".");
    $("cal-info").textContent = info;

    const p = st.procedure;
    const active = !!(p && p.active);
    $("proc").hidden = !p || (!active && !p.message);
    $("mount-btn").disabled = $("cal-btn").disabled = active;
    if (p) {
        $("proc-msg").textContent = p.message || "";
        $("proc-msg").className = p.error ? "error" : "";
        $("proc-bar").hidden = !(p.name === "calibrate" && active);
        $("proc-fill").style.width = `${Math.round(100 * (p.progress || 0))}%`;
        $("proc-stop").hidden = !active;
        const r = p.result || {};
        const v = $("mount-verdict");
        v.hidden = !(p.name === "mount" && active && r.hint);
        if (!v.hidden) {
            v.className = "verdict " + (r.verdict || "");
            v.textContent = r.seen ? `${r.error_deg}° off — ${r.hint}` : r.hint;
        }
    }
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
const post = (path, body) => api(path, body || {}).then(poll).catch((e) => showError(e.message));
for (const b of document.querySelectorAll("[data-sound]")) {
    b.addEventListener("click", () => api("/api/talk/sound/" + b.dataset.sound, {}).catch((e) => showError(e.message)));
}
async function say() {
    const text = $("say-text").value.trim();
    if (!text) return;
    $("say-btn").disabled = true;
    $("say-info").textContent = "Saying…";
    try {
        await api("/api/talk/say", { text });
        $("say-info").textContent = "Said: " + text;
        $("say-text").value = "";
        showError(null);
    } catch (e) { $("say-info").textContent = ""; showError(e.message); }
    $("say-btn").disabled = false;
}
$("say-btn").addEventListener("click", say);
$("say-text").addEventListener("keydown", (ev) => { if (ev.key === "Enter") say(); });
$("mount-btn").addEventListener("click", () => post("/api/laser/mount"));
$("cal-btn").addEventListener("click", () => post("/api/laser/calibrate"));
$("proc-stop").addEventListener("click", () => post("/api/laser/stop"));
$("preview").addEventListener("click", (ev) => {
    if (!$("tap-aim").checked) return;
    const r = ev.target.getBoundingClientRect();
    post("/api/laser/aim", { x: (ev.clientX - r.left) / r.width, y: (ev.clientY - r.top) / r.height });
});
$("start").addEventListener("click", () => api("/api/game/start", {}).then(poll).catch((e) => showError(e.message)));
$("stop").addEventListener("click", () => api("/api/game/stop", {}).then(poll).catch((e) => showError(e.message)));

// The settings server can start before the app's routes exist: keep retrying.
poll();
setInterval(poll, 1000);
