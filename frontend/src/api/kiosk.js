import axios from "axios";

// Never let the kiosk wait forever on the server: give up after 15s and surface a
// message every screen already knows how to show (err.response.data.detail).
const REQUEST_TIMEOUT_MS = 15000;
const CONNECTION_MESSAGE = "Connection problem — please try again.";

const kiosk = axios.create({
  baseURL: "/api/kiosk",
  headers: { "Content-Type": "application/json" },
  timeout: REQUEST_TIMEOUT_MS,
});

// FastAPI validation errors (422) arrive as a list of objects, not a string. Every
// screen renders `detail` straight into a toast, and React crashes on an object —
// so flatten it to plain text here, once, for all of them.
export function detailToText(detail, fallback = "Something went wrong") {
  if (detail == null || detail === "") return fallback;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map((d) => {
      if (typeof d === "string") return d;
      const field = Array.isArray(d?.loc) ? d.loc.filter((x) => x !== "body").join(".") : "";
      const msg = d?.msg || JSON.stringify(d);
      return field ? `${field}: ${msg}` : msg;
    });
    return parts.join("; ") || fallback;
  }
  if (typeof detail === "object") return detail.msg || detail.message || detail.detail || JSON.stringify(detail);
  return String(detail);
}

kiosk.interceptors.response.use(
  (response) => response,
  (error) => {
    if (!error.response) {
      error.isConnectionError = true;
      error.response = { status: 0, data: { detail: CONNECTION_MESSAGE } };
      reportKioskError(`Request failed: ${error.config?.method?.toUpperCase()} ${error.config?.url} — ${error.code || error.message}`);
    } else if (error.response.data && typeof error.response.data === "object" && "detail" in error.response.data) {
      error.response.data.detail = detailToText(error.response.data.detail);
    }
    return Promise.reject(error);
  },
);

// Report a kiosk-side problem to the server (fire-and-forget, never throws)
let lastReport = { message: "", time: 0 };
export function reportKioskError(message, extra = {}) {
  const now = Date.now();
  if (message === lastReport.message && now - lastReport.time < 60000) return;
  lastReport = { message, time: now };
  axios
    .post("/api/kiosk/client-error", {
      message: String(message).slice(0, 1000),
      screen: extra.screen || null,
      url: window.location.pathname,
      user_agent: navigator.userAgent.slice(0, 300),
    }, { timeout: 5000 })
    .catch(() => {});
}

export async function scanCard(rfid_uid) {
  const { data } = await kiosk.post("/scan", { rfid_uid });
  return data;
}

export async function getAllMembers() {
  const { data } = await kiosk.get("/members");
  return data;
}

export async function recordPresence(member_id) {
  const { data } = await kiosk.post("/presence", { member_id });
  return data;
}

export async function searchMembers(query) {
  const { data } = await kiosk.post("/search", { query });
  return data;
}

export async function verifyPin(member_id, pin) {
  const { data } = await kiosk.post("/verify-pin", { member_id, pin });
  return data;
}

export async function checkin(member_id, guest_count = 0) {
  const { data } = await kiosk.post("/checkin", { member_id, guest_count });
  return data;
}

export async function getPlans(isSenior = null, memberId = null) {
  const params = {};
  if (isSenior !== null) {
    params.is_senior = isSenior;
  }
  if (memberId) {
    params.member_id = memberId;
  }
  const { data } = await kiosk.get("/plans", { params });
  return data;
}

// Purchase options sent with every pay request. Monthly-type plans: the billing
// choice (the server prices the purchase from it, so it must match what the member
// was shown). Item plans: what the charge is for and, for open amounts, how much.
function billingFields({ billing_mode = "full", start_date = null, description = null, amount = null } = {}) {
  const fields = { billing_mode, start_date };
  if (description != null) fields.description = description;
  if (amount != null) fields.amount = String(amount);
  return fields;
}

export async function getQuote(member_id, plan_id, billing_mode = "full", start_date = null, extra = {}) {
  const { data } = await kiosk.post("/quote", {
    member_id,
    plan_id,
    ...billingFields({ billing_mode, start_date, ...extra }),
  });
  return data;
}

export async function payCash(member_id, plan_id, amount_tendered, pin, wants_change = false, use_credit = false, billing = {}) {
  const { data } = await kiosk.post("/pay/cash", {
    member_id,
    plan_id,
    amount_tendered: String(amount_tendered),
    pin,
    wants_change,
    use_credit,
    ...billingFields(billing),
  });
  return data;
}

export async function payCard(member_id, plan_id, pin, { saved_card_id = null, save_card = false, card_last4 = null, card_brand = null, friendly_name = null, use_credit = false, ...billing } = {}) {
  const { data } = await kiosk.post("/pay/card", {
    member_id,
    plan_id,
    pin,
    saved_card_id,
    save_card,
    card_last4,
    card_brand,
    friendly_name,
    use_credit,
    ...billingFields(billing),
  });
  return data;
}

export async function paySplit(member_id, plan_id, cash_amount, pin, saved_card_id = null, billing = {}) {
  const { data } = await kiosk.post("/pay/split", {
    member_id,
    plan_id,
    cash_amount: String(cash_amount),
    pin,
    saved_card_id,
    ...billingFields(billing),
  });
  return data;
}

export async function payCredit(member_id, plan_id, pin, billing = {}) {
  const { data } = await kiosk.post("/pay/credit", {
    member_id,
    plan_id,
    pin,
    ...billingFields(billing),
  });
  return data;
}

export async function payOnAccount(member_id, plan_id, pin, billing = {}) {
  const { data } = await kiosk.post("/pay/account", {
    member_id,
    plan_id,
    pin,
    ...billingFields(billing),
  });
  return data;
}

export async function notifyChange(member_id, amount) {
  const { data } = await kiosk.post("/notify/change", null, {
    params: { member_id, amount: String(amount) },
  });
  return data;
}

export async function freezeMembership(member_id, pin, freeze_days = null, freeze_end = null) {
  const { data } = await kiosk.post("/freeze", {
    member_id,
    pin,
    freeze_days,
    freeze_end,
  });
  return data;
}

export async function unfreezeMembership(member_id, pin) {
  const { data } = await kiosk.post("/unfreeze", { member_id, pin });
  return data;
}

// Item plans bought by a guest: { description, amount } (amount only for open-amount items)
function guestItemFields({ description = null, amount = null } = {}) {
  const fields = {};
  if (description != null) fields.description = description;
  if (amount != null) fields.amount = String(amount);
  return fields;
}

export async function guestVisit(name, phone, payment_method, plan_id, cash_tendered = null, item = {}) {
  const payload = {
    name,
    phone,
    payment_method,
    plan_id,
    ...guestItemFields(item),
  };
  // An empty cash field gives NaN — never send that (the server rejects it with a 422)
  if (cash_tendered !== null && Number.isFinite(Number(cash_tendered))) {
    payload.cash_tendered = String(cash_tendered);
  }
  const { data } = await kiosk.post("/guest", payload);
  return data;
}

export async function guestPayCard(name, phone, plan_id, card_number, exp_date, cvv, item = {}) {
  const { data } = await kiosk.post("/guest/pay/card", {
    name,
    phone,
    plan_id,
    card_number,
    exp_date,
    cvv,
    ...guestItemFields(item),
  });
  return data;
}

export async function guestPaySplit(name, phone, plan_id, cash_amount, card_number, exp_date, cvv, item = {}) {
  const { data } = await kiosk.post("/guest/pay/split", {
    name,
    phone,
    plan_id,
    cash_amount: String(cash_amount),
    card_number,
    exp_date,
    cvv,
    ...guestItemFields(item),
  });
  return data;
}

export async function getSavedCards(member_id, pin) {
  const { data } = await kiosk.get("/saved-cards", { params: { member_id, pin } });
  return data;
}

export async function tokenizeAndSaveCard(member_id, pin, card_last4, card_brand = null, friendly_name = null) {
  const { data } = await kiosk.post("/saved-cards/tokenize", {
    member_id,
    pin,
    card_last4,
    card_brand,
    friendly_name,
  });
  return data;
}

export async function updateSavedCard(card_id, friendly_name) {
  const { data } = await kiosk.put(`/saved-cards/${card_id}`, { friendly_name });
  return data;
}

export async function deleteSavedCard(card_id, member_id, pin) {
  const { data } = await kiosk.delete(`/saved-cards/${card_id}`, {
    params: { member_id, pin },
  });
  return data;
}

export async function setDefaultCard(card_id, member_id, pin) {
  const { data } = await kiosk.put(`/saved-cards/${card_id}/default`, {
    member_id,
    pin,
  });
  return data;
}

export async function enableAutoCharge(card_id, member_id, pin, plan_id) {
  const { data } = await kiosk.post(`/saved-cards/${card_id}/auto-charge`, {
    member_id,
    pin,
    plan_id,
  });
  return data;
}

export async function disableAutoCharge(card_id, member_id, pin) {
  const { data } = await kiosk.delete(`/saved-cards/${card_id}/auto-charge`, {
    data: { member_id, pin },
  });
  return data;
}

export async function checkCard(rfid_uid) {
  const { data } = await kiosk.post("/check-card", { rfid_uid });
  return data;
}

export async function kioskSignup(memberData) {
  const { data } = await kiosk.post("/signup", memberData);
  return data;
}

export async function updateProfile(profileData) {
  const { data } = await kiosk.post("/profile", profileData);
  return data;
}

export async function getSettings() {
  const { data } = await kiosk.get("/settings");
  return data;
}

export async function getHostedPaymentSession() {
  const { data } = await kiosk.get("/hosted-payment-session");
  return data;
}

export async function tokenizeCardFromSwipe(trackData, memberId, pin, friendlyName) {
  const { data } = await kiosk.post("/saved-cards/tokenize-swipe", {
    track_data: trackData,
    member_id: memberId,
    pin,
    friendly_name: friendlyName,
  });
  return data;
}

export async function tokenizeCardFromFull(cardNumber, expDate, memberId, pin, friendlyName, cvv) {
  const { data } = await kiosk.post("/saved-cards/tokenize-full", {
    card_number: cardNumber,
    exp_date: expDate,
    cvv: cvv || null,
    member_id: memberId,
    pin,
    friendly_name: friendlyName,
  });
  return data;
}

// Add Money: credit is only added after a real cash or card payment.
export async function topupCash(memberId, pin, amount, description, amountTendered) {
  const { data } = await kiosk.post("/topup/cash", {
    member_id: memberId, pin, amount, description, amount_tendered: amountTendered,
  });
  return data;
}

export async function topupCard(memberId, pin, amount, description, savedCardId) {
  const { data } = await kiosk.post("/topup/card", {
    member_id: memberId, pin, amount, description, saved_card_id: savedCardId,
  });
  return data;
}

export async function topupCardManual(memberId, pin, amount, description, cardNumber, expDate, cvv, saveCard) {
  const { data } = await kiosk.post("/topup/card/manual", {
    member_id: memberId, pin, amount, description, card_number: cardNumber, exp_date: expDate, cvv, save_card: saveCard,
  });
  return data;
}

// ==================== MANUAL CARD ENTRY FUNCTIONS ====================

export async function payCardManual(member_id, plan_id, pin, card_number, exp_date, cvv, save_card = false, use_credit = false, billing = {}) {
  const { data } = await kiosk.post("/pay/card/manual", {
    member_id,
    plan_id,
    card_number,
    exp_date,
    cvv,
    pin,
    save_card,
    use_credit,
    ...billingFields(billing),
  });
  return data;
}

// ==================== TERMINAL PAYMENT FUNCTIONS ====================

export async function getTerminalInfo() {
  const { data } = await kiosk.get("/terminal/info");
  return data;
}

export async function initiateTerminalPayment(member_id, plan_id, pin, save_card = false, use_credit = false, billing = {}) {
  const { data } = await kiosk.post("/terminal/pay", {
    member_id,
    plan_id,
    pin,
    save_card,
    use_credit,
    ...billingFields(billing),
  });
  return data;
}

export async function checkTerminalPaymentStatus(request_key) {
  const { data } = await kiosk.get(`/terminal/status/${request_key}`);
  return data;
}

export async function cancelTerminalPayment(request_key) {
  const { data } = await kiosk.delete(`/terminal/cancel/${request_key}`);
  return data;
}

// Member's own plans, upcoming auto-charges, visits and payments ("My History").
// POST so the PIN is sent in the body, never in the URL.
export async function getAccountHistory(member_id, pin) {
  const { data } = await kiosk.post("/account-history", { member_id, pin });
  return data;
}

// Admin "Test on kiosk" requests (polled while idle)
export async function getSoundTest() {
  const { data } = await kiosk.get("/sound-test");
  return data;
}
