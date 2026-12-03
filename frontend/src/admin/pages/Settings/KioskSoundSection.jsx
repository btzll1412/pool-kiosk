import { useEffect, useRef, useState } from "react";
import { Monitor, Pause, Play, Trash2, Upload, Volume2 } from "lucide-react";
import toast from "react-hot-toast";
import { deleteKioskSound, getKioskSounds, testKioskSound, updateSettings, uploadKioskSound } from "../../../api/settings";
import Card, { CardHeader } from "../../../shared/Card";
import ConfirmDialog from "../../../shared/ConfirmDialog";

// One row per kiosk action: upload a recording (tone or spoken message), preview it here,
// play it on the kiosk itself, switch it off, replace or remove it.
// Every server-side change is mirrored into the page's settings via onServerChange so a later
// "Save Changes" can't overwrite it with the copy loaded earlier.

function errorText(err, fallback) {
  const d = err?.response?.data?.detail;
  return typeof d === "string" ? d : fallback;
}

function formatSize(bytes) {
  if (!bytes && bytes !== 0) return "";
  return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function SoundRow({ row, onChanged, onServerChange, playing, setPlaying }) {
  const fileRef = useRef(null);
  const [busy, setBusy] = useState("");
  const [confirmRemove, setConfirmRemove] = useState(false);
  const hasFile = !!row.url;

  async function upload(file) {
    if (!file) return;
    setBusy("upload");
    try {
      const res = await uploadKioskSound(row.event, file);
      onServerChange(`kiosk_sound_${row.event}`, res.url);
      toast.success(`${row.label}: recording ${hasFile ? "replaced" : "uploaded"}`);
      onChanged();
    } catch (err) {
      toast.error(errorText(err, "Upload failed"));
    } finally {
      setBusy("");
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function remove() {
    setBusy("remove");
    try {
      await deleteKioskSound(row.event);
      onServerChange(`kiosk_sound_${row.event}`, "");
      toast.success(`${row.label}: recording removed`);
      setConfirmRemove(false);
      onChanged();
    } catch (err) {
      toast.error(errorText(err, "Could not remove the recording"));
    } finally {
      setBusy("");
    }
  }

  async function toggle() {
    const next = row.enabled ? "false" : "true";
    setBusy("toggle");
    try {
      await updateSettings({ [`kiosk_sound_${row.event}_enabled`]: next });
      onServerChange(`kiosk_sound_${row.event}_enabled`, next);
      onChanged();
    } catch (err) {
      toast.error(errorText(err, "Could not change this sound"));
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
      toast.error(errorText(err, "Could not reach the kiosk"));
    } finally {
      setBusy("");
    }
  }

  const isPlaying = playing === row.event;

  return (
    <div className="rounded-lg border border-gray-200 p-4 dark:border-gray-700">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="font-medium text-gray-900 dark:text-gray-100">{row.label}</p>
          <p className="text-xs text-gray-500 dark:text-gray-400">{row.description}</p>
          <p className="mt-1 text-xs">
            {hasFile ? (
              <span className="text-emerald-700 dark:text-emerald-400">Recording uploaded · {formatSize(row.size)}</span>
            ) : row.missing_file ? (
              <span className="text-red-600">File missing on the server, please upload again</span>
            ) : (
              <span className="text-gray-400">No recording, stays silent</span>
            )}
          </p>
        </div>
        <label className={`flex items-center gap-2 text-xs ${hasFile ? "" : "opacity-50"}`}>
          <input
            type="checkbox"
            checked={row.enabled}
            disabled={!!busy}
            onChange={toggle}
            className="h-4 w-4 rounded border-gray-300 text-brand-600"
          />
          {row.enabled ? "On" : "Off"}
        </label>
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        <input
          ref={fileRef}
          type="file"
          accept=".mp3,.wav,.m4a,.ogg,audio/mpeg,audio/wav,audio/mp4,audio/ogg"
          className="hidden"
          onChange={(e) => upload(e.target.files?.[0])}
        />
        <button
          type="button"
          disabled={!!busy}
          onClick={() => fileRef.current?.click()}
          className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
        >
          <Upload className="h-3.5 w-3.5" />
          {busy === "upload" ? "Uploading…" : hasFile ? "Replace" : "Upload"}
        </button>
        {hasFile && (
          <>
            <button
              type="button"
              onClick={() => setPlaying(isPlaying ? null : row.event)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-gray-100 px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-200"
            >
              {isPlaying ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
              {isPlaying ? "Stop" : "Play here"}
            </button>
            <button
              type="button"
              disabled={!!busy}
              onClick={testOnKiosk}
              className="inline-flex items-center gap-1.5 rounded-lg bg-gray-100 px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-200 disabled:opacity-50 dark:bg-gray-800 dark:text-gray-200"
            >
              <Monitor className="h-3.5 w-3.5" />
              {busy === "test" ? "Sending…" : "Test on kiosk"}
            </button>
            <button
              type="button"
              disabled={!!busy}
              onClick={() => setConfirmRemove(true)}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-red-600 hover:bg-red-50 disabled:opacity-50 dark:hover:bg-red-900/20"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Remove
            </button>
          </>
        )}
      </div>

      <ConfirmDialog
        open={confirmRemove}
        onClose={() => setConfirmRemove(false)}
        onConfirm={remove}
        title="Remove Recording?"
        message={`Remove the recording for "${row.label}"? The kiosk will be silent for this action until you upload a new one.`}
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

  const load = () =>
    getKioskSounds()
      .then((d) => { setData(d); setError(""); })
      .catch((err) => setError(errorText(err, "Could not load kiosk sounds")));

  useEffect(() => { load(); }, []);

  // Admin-side preview player (one at a time)
  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }
    if (!playing || !data) return undefined;
    const row = data.events.find((e) => e.event === playing);
    if (!row?.url) return undefined;
    const a = new Audio(row.url);
    audioRef.current = a;
    a.onended = () => setPlaying(null);
    a.play().catch(() => { toast.error("Could not play this file in your browser"); setPlaying(null); });
    return () => a.pause();
  }, [playing, data]);

  return (
    <Card>
      <CardHeader
        title="Kiosk Sound Recordings"
        description="Upload a tone or a recorded message for each kiosk action. MP3, WAV, M4A or OGG, up to 5 MB. Actions without a recording stay silent."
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
              onChanged={load}
              onServerChange={onServerChange}
              playing={playing}
              setPlaying={setPlaying}
            />
          ))}
          <p className="text-xs text-gray-500 dark:text-gray-400">
            "Test on kiosk" plays the recording on the kiosk's own speaker within a few seconds, while the kiosk is on its home screen.
            Changes reach the kiosk within about 30 seconds.
          </p>
        </div>
      )}
    </Card>
  );
}
