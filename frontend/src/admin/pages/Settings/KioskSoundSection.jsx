import { useEffect, useRef, useState } from "react";
import { Check, Headphones, Mic, Monitor, Pause, Play, Trash2, Type, Upload, Volume2 } from "lucide-react";
import toast from "react-hot-toast";
import {
  applyKioskTts,
  deleteKioskSound,
  getKioskSounds,
  previewKioskTts,
  setKioskSoundSource,
  testKioskSound,
  updateSettings,
  uploadKioskSound,
} from "../../../api/settings";
import Card, { CardHeader } from "../../../shared/Card";
import ConfirmDialog from "../../../shared/ConfirmDialog";

// One row per kiosk action. Each action has two possible sources, kept side by side:
//   - Recording:      an uploaded file (tone or recorded message)
//   - Text-to-speech: typed text spoken by the server's voice (Listen first, then Apply)
// A switch picks which one the kiosk plays. "Play" always plays exactly what the kiosk plays.
// After every server-side change the fresh values are mirrored into the page's settings
// (onServerChange) so a later "Save Changes" can't overwrite them with a stale copy.

async function errorText(err, fallback) {
  const data = err?.response?.data;
  if (data instanceof Blob) {
    try {
      const parsed = JSON.parse(await data.text());
      if (typeof parsed?.detail === "string") return parsed.detail;
    } catch {
      /* not JSON */
    }
    return fallback;
  }
  return typeof data?.detail === "string" ? data.detail : fallback;
}

function formatSize(bytes) {
  if (!bytes && bytes !== 0) return "";
  return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

const btn = "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium disabled:opacity-50";
const btnPrimary = `${btn} bg-brand-600 text-white hover:bg-brand-700`;
const btnGray = `${btn} bg-gray-100 text-gray-700 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-200`;
const btnDanger = `${btn} text-red-600 hover:bg-red-50 dark:hover:bg-red-900/20`;

export function SoundRow({ row, tts, onChanged, playing, play }) {
  const fileRef = useRef(null);
  const [busy, setBusy] = useState("");
  const [confirmRemove, setConfirmRemove] = useState(null); // "recording" | "tts" | null
  const [text, setText] = useState(row.tts?.text || "");
  const [voice, setVoice] = useState(row.tts?.voice || "female");
  const [speed, setSpeed] = useState(row.tts?.speed || "normal");
  const maxText = tts?.max_text || 300;
  const ttsReady = tts?.available !== false;

  // keep the editor in step when the server copy changes (e.g. after Apply)
  useEffect(() => {
    setText(row.tts?.text || "");
    setVoice(row.tts?.voice || "female");
    setSpeed(row.tts?.speed || "normal");
  }, [row.tts?.text, row.tts?.voice, row.tts?.speed]);

  const source = row.source || "recording";
  const rec = row.recording || {};
  const spoken = row.tts || {};
  const changedSinceApply = text.trim() !== (spoken.text || "") || voice !== (spoken.voice || "female") || speed !== (spoken.speed || "normal");

  async function run(name, fn, okMessage) {
    setBusy(name);
    try {
      await fn();
      if (okMessage) toast.success(okMessage);
      await onChanged();
    } catch (err) {
      toast.error(await errorText(err, "Something went wrong"));
    } finally {
      setBusy("");
    }
  }

  const upload = (file) =>
    file &&
    run("upload", () => uploadKioskSound(row.event, file), `${row.label}: recording ${rec.url ? "replaced" : "uploaded"} and now playing on the kiosk`)
      .finally(() => { if (fileRef.current) fileRef.current.value = ""; });

  const switchTo = (next) => next !== source && run("source", () => setKioskSoundSource(row.event, next), null);
  const toggle = () => run("toggle", () => updateSettings({ [`kiosk_sound_${row.event}_enabled`]: row.enabled ? "false" : "true" }), null);
  const remove = (kind) =>
    run("remove", () => deleteKioskSound(row.event, kind), kind === "tts" ? `${row.label}: speech removed` : `${row.label}: recording removed`)
      .finally(() => setConfirmRemove(null));
  const apply = () => run("apply", () => applyKioskTts(row.event, text.trim(), voice, speed), `${row.label}: speech applied and now playing on the kiosk`);

  async function listen() {
    if (playing === `${row.event}:preview`) {
      play(`${row.event}:preview`, null, true); // Stop
      return;
    }
    if (!text.trim()) {
      toast.error("Type what the kiosk should say");
      return;
    }
    setBusy("listen");
    try {
      const blob = await previewKioskTts(text.trim(), voice, speed);
      play(`${row.event}:preview`, URL.createObjectURL(blob), true);
    } catch (err) {
      toast.error(await errorText(err, "Could not generate speech"));
    } finally {
      setBusy("");
    }
  }

  async function testOnKiosk() {
    setBusy("test");
    try {
      const res = await testKioskSound(row.event);
      toast.success(res.message || "Sent to the kiosk");
    } catch (err) {
      toast.error(await errorText(err, "Could not reach the kiosk"));
    } finally {
      setBusy("");
    }
  }

  const PlayButton = ({ id, url, label }) => {
    const on = playing === id;
    return (
      <button type="button" disabled={!url} onClick={() => play(id, url)} className={btnGray}>
        {on ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
        {on ? "Stop" : label}
      </button>
    );
  };

  const nowPlaying = !row.url
    ? <span className="text-gray-400">Silent, nothing set for {source === "tts" ? "text-to-speech" : "the recording"}</span>
    : source === "tts"
      ? <span className="text-emerald-700 dark:text-emerald-400">Text-to-speech: “{spoken.text}”</span>
      : <span className="text-emerald-700 dark:text-emerald-400">Recording · {formatSize(rec.size)}</span>;

  return (
    <div className="rounded-lg border border-gray-200 p-4 dark:border-gray-700">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="font-medium text-gray-900 dark:text-gray-100">{row.label}</p>
          <p className="text-xs text-gray-500 dark:text-gray-400">{row.description}</p>
          <p className="mt-1 text-xs">Kiosk plays: {nowPlaying}{!row.enabled && row.url ? <span className="text-amber-600"> (switched off)</span> : null}</p>
        </div>
        <label className="flex items-center gap-2 text-xs">
          <input type="checkbox" checked={row.enabled} disabled={!!busy} onChange={toggle} className="h-4 w-4 rounded border-gray-300 text-brand-600" />
          {row.enabled ? "On" : "Off"}
        </label>
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        <PlayButton id={`${row.event}:active`} url={row.url} label="Play what the kiosk plays" />
        <button type="button" disabled={!!busy || !row.url} onClick={testOnKiosk} className={btnGray}>
          <Monitor className="h-3.5 w-3.5" />
          {busy === "test" ? "Sending…" : "Test on kiosk"}
        </button>
      </div>

      {/* source switch */}
      <div className="mt-4 inline-flex rounded-lg bg-gray-100 p-1 text-xs dark:bg-gray-800">
        {[["recording", "Recording", Mic], ["tts", "Text-to-speech", Type]].map(([key, label, Icon]) => (
          <button
            key={key}
            type="button"
            disabled={!!busy}
            onClick={() => switchTo(key)}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium ${
              source === key ? "bg-white text-brand-700 shadow-sm dark:bg-gray-700 dark:text-white" : "text-gray-500"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {label}
            {source === key && <Check className="h-3.5 w-3.5" />}
          </button>
        ))}
      </div>

      {source === "recording" ? (
        <div className="mt-3 space-y-2">
          <p className="text-xs">
            {rec.url ? <span className="text-gray-600 dark:text-gray-300">Uploaded recording · {formatSize(rec.size)}</span>
              : rec.missing_file ? <span className="text-red-600">File missing on the server, please upload again</span>
              : <span className="text-gray-400">No recording uploaded yet. MP3, WAV, M4A or OGG, up to 5 MB.</span>}
          </p>
          <div className="flex flex-wrap gap-2">
            <input ref={fileRef} type="file" accept=".mp3,.wav,.m4a,.ogg,audio/mpeg,audio/wav,audio/mp4,audio/ogg" className="hidden" onChange={(e) => upload(e.target.files?.[0])} />
            <button type="button" disabled={!!busy} onClick={() => fileRef.current?.click()} className={btnPrimary}>
              <Upload className="h-3.5 w-3.5" />
              {busy === "upload" ? "Uploading…" : rec.url ? "Replace" : "Upload"}
            </button>
            {rec.url && (
              <button type="button" disabled={!!busy} onClick={() => setConfirmRemove("recording")} className={btnDanger}>
                <Trash2 className="h-3.5 w-3.5" /> Remove recording
              </button>
            )}
          </div>
          {spoken.url && <p className="text-xs text-gray-400">Your text-to-speech (“{spoken.text}”) is kept. Switch back any time.</p>}
        </div>
      ) : (
        <div className="mt-3 space-y-2">
          {!ttsReady && <p className="text-xs text-red-600">Text-to-speech isn't installed on the server.</p>}
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value.slice(0, maxText))}
            rows={2}
            placeholder="Type what the kiosk should say, e.g. Welcome! Enjoy your swim."
            className="block w-full rounded-lg border-0 px-3 py-2 text-sm shadow-sm ring-1 ring-inset ring-gray-300 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100 dark:ring-gray-600"
          />
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <select value={voice} onChange={(e) => setVoice(e.target.value)} className="rounded-lg border-0 py-1.5 pl-2 pr-8 text-xs ring-1 ring-inset ring-gray-300 dark:bg-gray-800 dark:text-gray-100 dark:ring-gray-600">
              {(tts?.voices || [{ key: "female", label: "Female" }, { key: "male", label: "Male" }]).map((v) => (
                <option key={v.key} value={v.key} disabled={v.available === false}>{v.label}</option>
              ))}
            </select>
            <select value={speed} onChange={(e) => setSpeed(e.target.value)} className="rounded-lg border-0 py-1.5 pl-2 pr-8 text-xs ring-1 ring-inset ring-gray-300 dark:bg-gray-800 dark:text-gray-100 dark:ring-gray-600">
              {(tts?.speeds || [{ key: "slower", label: "Slower" }, { key: "normal", label: "Normal" }, { key: "faster", label: "Faster" }]).map((sp) => (
                <option key={sp.key} value={sp.key}>{sp.label}</option>
              ))}
            </select>
            <span className="text-gray-400">{text.length}/{maxText}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={!!busy || !text.trim() || !ttsReady} onClick={listen} className={btnGray}>
              {playing === `${row.event}:preview` ? <Pause className="h-3.5 w-3.5" /> : <Headphones className="h-3.5 w-3.5" />}
              {busy === "listen" ? "Generating…" : playing === `${row.event}:preview` ? "Stop" : "Listen"}
            </button>
            <button type="button" disabled={!!busy || !text.trim() || !ttsReady || (!changedSinceApply && !!spoken.url)} onClick={apply} className={btnPrimary}>
              <Check className="h-3.5 w-3.5" />
              {busy === "apply" ? "Applying…" : spoken.url && !changedSinceApply ? "Applied" : "Apply"}
            </button>
            {spoken.url && (
              <button type="button" disabled={!!busy} onClick={() => setConfirmRemove("tts")} className={btnDanger}>
                <Trash2 className="h-3.5 w-3.5" /> Remove speech
              </button>
            )}
          </div>
          {spoken.url && changedSinceApply && <p className="text-xs text-amber-600">Changed. Press Apply for the kiosk to use the new text.</p>}
          {!spoken.url && <p className="text-xs text-gray-400">Nothing applied yet, so this action is silent. Listen, then Apply.</p>}
          {rec.url && <p className="text-xs text-gray-400">Your uploaded recording is kept. Switch back any time.</p>}
        </div>
      )}

      <ConfirmDialog
        open={confirmRemove !== null}
        onClose={() => setConfirmRemove(null)}
        onConfirm={() => remove(confirmRemove)}
        title={confirmRemove === "tts" ? "Remove Speech?" : "Remove Recording?"}
        message={`Remove the ${confirmRemove === "tts" ? "text-to-speech" : "recording"} for "${row.label}"?${
          confirmRemove === source ? " The kiosk will be silent for this action until you add a new one." : ""
        }`}
        confirmLabel="Remove"
        loading={busy === "remove"}
      />
    </div>
  );
}

export default function KioskSoundSection({ onServerChange }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [playing, setPlaying] = useState(null);
  const audioRef = useRef(null);

  // Mirror the server's per-action keys into the page so "Save Changes" never writes stale ones back
  function mirror(d) {
    if (!onServerChange) return;
    for (const e of d.events || []) {
      const k = `kiosk_sound_${e.event}`;
      onServerChange(k, e.url || "");
      onServerChange(`${k}_enabled`, e.enabled ? "true" : "false");
      onServerChange(`${k}_source`, e.source || "recording");
      onServerChange(`${k}_recording`, e.recording?.url || "");
      onServerChange(`${k}_tts`, e.tts?.url || "");
      onServerChange(`${k}_tts_text`, e.tts?.text || "");
      onServerChange(`${k}_tts_voice`, e.tts?.voice || "female");
      onServerChange(`${k}_tts_speed`, e.tts?.speed || "normal");
    }
  }

  const load = () =>
    getKioskSounds()
      .then((d) => { setData(d); setError(""); mirror(d); })
      .catch(async (err) => setError(await errorText(err, "Could not load kiosk sounds")));

  useEffect(() => { load(); }, []);

  // One admin-side player for everything (recordings, applied speech, Listen previews)
  function stop() {
    if (audioRef.current) {
      audioRef.current.pause();
      if (audioRef.current.__blob) URL.revokeObjectURL(audioRef.current.src);
      audioRef.current = null;
    }
    setPlaying(null);
  }

  function play(id, url, isBlob = false) {
    const wasThis = playing === id;
    stop();
    if (wasThis && !isBlob) return; // second click = Stop
    if (!url) return;
    const a = new Audio(url);
    a.__blob = isBlob;
    audioRef.current = a;
    setPlaying(id);
    a.onended = () => stop();
    a.play().catch(() => { toast.error("Your browser could not play this audio"); stop(); });
  }

  useEffect(() => () => stop(), []);

  return (
    <Card>
      <CardHeader
        title="Kiosk Sounds per Action"
        description="For each kiosk action choose a recording (upload a tone or message) or text-to-speech (type it, Listen, Apply). Actions with nothing set stay silent."
        action={<Volume2 className="h-5 w-5 text-gray-400" />}
      />
      {error ? (
        <p className="text-sm text-red-600">{error}</p>
      ) : !data ? (
        <p className="text-sm text-gray-500">Loading…</p>
      ) : (
        <div className="space-y-3">
          {data.events.map((row) => (
            <SoundRow
              key={row.event}
              row={row}
              tts={data.tts}
              onChanged={load}
              playing={playing}
              play={(id, url, isBlob) => (playing === id && isBlob ? stop() : play(id, url, isBlob))}
            />
          ))}
          <p className="text-xs text-gray-500 dark:text-gray-400">
            "Play what the kiosk plays" plays it here in your browser. "Test on kiosk" plays it on the kiosk's own speaker within a few
            seconds, while the kiosk is on its home screen. Changes reach the kiosk within about 30 seconds.
          </p>
        </div>
      )}
    </Card>
  );
}
