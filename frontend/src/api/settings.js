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

export const deleteKioskSound = (event) =>
  client.delete(`/settings/kiosk-sounds/${encodeURIComponent(event)}`).then((r) => r.data);

export const testKioskSound = (event) =>
  client.post(`/settings/kiosk-sounds/${encodeURIComponent(event)}/test`).then((r) => r.data);
