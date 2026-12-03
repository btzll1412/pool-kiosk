// Kiosk sounds: plays the admin-uploaded recording for a kiosk action.
// Configured from /api/kiosk/settings (kiosk_sounds); never throws, never blocks the UI.

let config = { enabled: false, volume: 80, quietStart: "", quietEnd: "", events: {}, timezone: "America/New_York" };
const cache = new Map(); // url -> HTMLAudioElement (preloaded)
let current = null;

function toMinutes(hhmm) {
  const m = /^(\d{1,2}):(\d{2})$/.exec(hhmm || "");
  if (!m) return null;
  const h = Number(m[1]);
  const min = Number(m[2]);
  return h < 24 && min < 60 ? h * 60 + min : null;
}

function nowMinutes(timezone) {
  try {
    const parts = new Intl.DateTimeFormat("en-US", { timeZone: timezone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
      .formatToParts(new Date());
    const h = Number(parts.find((p) => p.type === "hour")?.value);
    const m = Number(parts.find((p) => p.type === "minute")?.value);
    return h * 60 + m;
  } catch {
    const d = new Date();
    return d.getHours() * 60 + d.getMinutes();
  }
}

export function inQuietHours(cfg = config, minutes = nowMinutes(cfg.timezone)) {
  const start = toMinutes(cfg.quietStart);
  const end = toMinutes(cfg.quietEnd);
  if (start === null || end === null || start === end) return false;
  return start < end ? minutes >= start && minutes < end : minutes >= start || minutes < end; // overnight range
}

function audioFor(url) {
  let a = cache.get(url);
  if (!a) {
    a = new Audio(url);
    a.preload = "auto";
    cache.set(url, a);
  }
  return a;
}

export function configureKioskSounds(raw, timezone) {
  const s = raw || {};
  const vol = Number(s.volume);
  config = {
    enabled: s.enabled === true || s.enabled === "true",
    volume: Number.isFinite(vol) ? Math.min(100, Math.max(0, vol)) : 80,
    quietStart: s.quiet_start || "",
    quietEnd: s.quiet_end || "",
    events: s.events && typeof s.events === "object" ? s.events : {},
    timezone: timezone || "America/New_York",
  };
  if (typeof Audio === "undefined") return;
  const wanted = new Set(Object.values(config.events).filter(Boolean));
  for (const url of wanted) audioFor(url); // preload new/changed recordings
  for (const url of [...cache.keys()]) if (!wanted.has(url)) cache.delete(url); // forget removed ones
}

function playUrl(url, label) {
  if (!url || typeof Audio === "undefined") return;
  try {
    if (current) {
      current.pause();
      current.currentTime = 0;
    }
    const a = audioFor(url);
    a.volume = config.volume / 100;
    a.currentTime = 0;
    current = a;
    const p = a.play();
    if (p && typeof p.catch === "function") {
      p.catch((err) => console.warn(`[KioskSound] could not play ${label}:`, err?.name || err));
    }
  } catch (err) {
    console.warn(`[KioskSound] error playing ${label}:`, err);
  }
}

// Play the recording for a kiosk action, if one is uploaded and sound is on and not quiet hours.
export function playKioskSound(event) {
  if (!config.enabled || inQuietHours()) return;
  playUrl(config.events[event], event);
}

// Admin "Test on kiosk": plays even if that action is switched off or it's quiet hours.
export function playKioskSoundTest(url, event) {
  playUrl(url, `test:${event}`);
}
