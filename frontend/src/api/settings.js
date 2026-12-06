import client from "./client";

export const getSettings = () =>
  client.get("/settings").then((r) => r.data);

export const updateSettings = (settings) =>
  client.put("/settings", { settings }).then((r) => r.data);

export const testWebhook = (eventType) =>
  client.post(`/settings/webhook-test?event_type=${encodeURIComponent(eventType)}`).then((r) => r.data);

export const testPaymentConnection = (processor) =>
  client.post(`/settings/payment-test?processor=${encodeURIComponent(processor)}`).then((r) => r.data);

export const testEmail = () =>
  client.post("/settings/email-test").then((r) => r.data);

export const testSipCall = () =>
  client.post("/settings/sip-test").then((r) => r.data);

export const uploadKioskBackground = (file) => {
  const formData = new FormData();
  formData.append("file", file);
  return client.post("/settings/upload-background", formData, {
    headers: { "Content-Type": "multipart/form-data" },
  }).then((r) => r.data);
};

export const revealSetting = (key) =>
  client.get(`/settings/reveal/${encodeURIComponent(key)}`).then((r) => r.data);

// Kiosk sounds: one uploaded recording per kiosk action
export const getKioskSounds = () =>
  client.get("/settings/kiosk-sounds").then((r) => r.data);

export const uploadKioskSound = (event, file) => {
  const formData = new FormData();
  formData.append("file", file);
  return client.post(`/settings/kiosk-sounds/${encodeURIComponent(event)}`, formData, {
    headers: { "Content-Type": "multipart/form-data" },
  }).then((r) => r.data);
};

// kind: "recording" | "tts" (default: whichever is active)
export const deleteKioskSound = (event, kind) =>
  client.delete(`/settings/kiosk-sounds/${encodeURIComponent(event)}`, { params: kind ? { kind } : {} }).then((r) => r.data);

// Text-to-speech: listen without saving (returns an audio Blob), apply to an action, choose the active source
export const previewKioskTts = (text, voice, speed) =>
  client.post("/settings/kiosk-sounds/tts-preview", { text, voice, speed }, { responseType: "blob" }).then((r) => r.data);

export const applyKioskTts = (event, text, voice, speed) =>
  client.post(`/settings/kiosk-sounds/${encodeURIComponent(event)}/tts`, { text, voice, speed }).then((r) => r.data);

export const setKioskSoundSource = (event, source) =>
  client.put(`/settings/kiosk-sounds/${encodeURIComponent(event)}/source`, { source }).then((r) => r.data);

export const testKioskSound = (event) =>
  client.post(`/settings/kiosk-sounds/${encodeURIComponent(event)}/test`).then((r) => r.data);
