# Pool Management System — Development Status

> **IMPORTANT:** This file MUST be updated after every development session. It tracks what has been built, what's in progress, and what's next. Keep it accurate — this is how we pick up where we left off.

---

## One plan-priority rule for swipe screen and check-in (2026-12-06)

- **Bug:** with a Monthly and a swim pass both active, the kiosk swipe screen (`_build_member_status`)
  showed whichever membership the DB listed first (usually the older swim pass) and therefore did not
  auto check in, while check-in (`_get_active_membership`) correctly preferred the Monthly. Owner's
  test on Betzalel Rosenberg 2026-12-06 15:54–15:56. Check-ins also ignored freezes.
- **Fix:** `checkin_service.pick_active_membership(db, member_id)` is the single rule, used by both:
  monthly-type → swim pass → single; oldest first within a type (`created_at`); frozen plans skipped.
  Swipe screen reports `is_frozen` only when no other plan is usable (frozen monthly + swim pass →
  checks in on the swim pass). A member whose only plan is frozen gets 402 "Your membership is on hold
  until …". Multi-candidate picks are logged `[PLAN PICK]`.
- Verified: no change for any member on the prod data copy; `tests/test_plan_priority.py` (9; 5 of
  them fail on the old code). Suite 244.

## Kiosk sounds: text-to-speech per action (2026-12-06)

- Each action now has two sources kept side by side: **Recording** (upload) and **Text-to-speech**
  (typed text). A switch picks which one the kiosk plays; switching never deletes the other.
  Admin row: "Play what the kiosk plays", Test on kiosk, On/Off, Recording | Text-to-speech toggle;
  TTS editor = text (≤300 chars), voice (Female Lessac / Male Ryan), speed (slower/normal/faster),
  **Listen** (preview, nothing saved), **Apply** (saves and makes TTS active), Remove speech.
- Engine: Piper (`piper-tts==1.9.0`, offline, ONNX). Voices `en_US-lessac-medium`,
  `en_US-ryan-medium` baked into the backend image at `/opt/piper-voices` (`PIPER_VOICE_DIR`);
  image +~90 MB. Voice loaded per request (~0.5 s, ~150 MB peak) then released; one generation at a
  time; explicit onnxruntime thread counts (default ones log affinity errors in LXC).
  `services/tts_service.py`. Output mono 22.05 kHz WAV `sounds/<event>_tts_<hex>.wav`.
- Settings per action: `kiosk_sound_<e>` (= active URL the kiosk plays), `_source`, `_recording`,
  `_tts`, `_tts_text`, `_tts_voice`, `_tts_speed`, `_enabled`. Older layout (recording URL only in
  `kiosk_sound_<e>`) is still read.
- Endpoints: `POST /settings/kiosk-sounds/tts-preview` (WAV body), `POST /settings/kiosk-sounds/{e}/tts`,
  `PUT /settings/kiosk-sounds/{e}/source`, `DELETE /settings/kiosk-sounds/{e}?kind=recording|tts`.
  Kiosk side unchanged (plays the active URL).
- Tests: 21 in `tests/test_kiosk_sounds.py` (real Piper test skips when voices absent); suite 235.

## Kiosk sounds: one uploaded recording per action (2026-12-03)

- **Admin:** Settings → Kiosk Display → "Kiosk Sound" (master on/off, volume 0-100, quiet hours
  start/end, overnight ranges OK) and "Kiosk Sound Recordings": one row per action with Upload /
  Replace, Play here (admin browser), Test on kiosk, Remove (confirm), per-action On/Off.
  MP3/WAV/M4A/OGG ≤ 5 MB, magic bytes checked. No recording = silent.
- **Actions (13):** checkin_success, unknown_card, no_plan, expired, frozen, outside_hours,
  inactive_member, payment_success, payment_declined, cash_payment, pin_wrong, pin_locked,
  inactivity_warning (`services/kiosk_sound_service.EVENTS`).
- **Storage:** `/app/uploads/sounds/<event>_<hex>.<ext>` (host `./uploads`), URL in setting
  `kiosk_sound_<event>`, switch in `kiosk_sound_<event>_enabled`. Replacing/removing deletes the old
  file. App backups now embed every uploaded file (`files` key, base64, ≤10 MB each) and restore
  writes them back (path-traversal safe) — this also covers the kiosk background image.
- **Kiosk:** `kiosk/sound.js` preloads recordings from `/kiosk/settings` → `kiosk_sounds`; one sound
  at a time; respects master switch, volume, quiet hours (pool timezone). Hooks: card swipe
  (`MemberStatus.swipe_outcome` added to `/kiosk/scan`), auto/manual check-in, 403 hours refusal,
  scan 404 (unknown/inactive), StatusScreen `context.sound` for payments (cash screens →
  cash_payment), card/terminal/split/guest declines, PIN 401/423, inactivity warning.
- **Test on kiosk:** admin writes `kiosk_sound_test = "<event>|<unixts+hex>"`; kiosk polls
  `GET /kiosk/sound-test` every 5 s while idle (excluded from perf.log) and plays each new nonce once;
  after a reload it only plays requests < 20 s old. Plays even if the action is off / quiet hours.
- **Kiosk PC (Chrome):** add `--autoplay-policy=no-user-gesture-required` to the kiosk shortcut so
  sounds play without a prior touch.
- Admin Settings: the sound section mirrors server-side changes into page state so "Save Changes"
  can't overwrite an upload with stale values.
- Tests: `tests/test_kiosk_sounds.py` (12); suite 226. Frontend render/logic checks 19.

## Kiosk Add Money now requires a real payment (2026-11-15)

- **Hole closed:** `POST /api/kiosk/add-credit` credited any typed amount (recorded as "cash") with no
  payment step and no limit; "Pay full balance" zeroed debts the same way. 4 such top-ups on prod
  ($681): ruchy sigal $175 (reversed 11-10 "mistake"), Faigy Grossman $145, Sarah Fischer $360,
  owner's $1 test. Endpoint removed.
- **New flow:** Add Money / Pay Balance → amount + "What is this for?" (required) → Cash or Card (the
  normal Cash and Card screens in "top-up" mode). Account credit and charge-to-account are not
  offered. Card = card on file, swipe, or typed card (optionally saved); credit only after processor
  approval. Cash = cash-box honour system like plan purchases; all cash tendered goes on the account.
- **Endpoints:** `POST /api/kiosk/topup/cash | /topup/card | /topup/card/manual` →
  `services/topup_service.py`. PIN required, card must belong to the member, recorded as
  `credit_add` with real method, description, processor reference, plus `credit.kiosk_topup`
  activity entry and `[TOPUP]` log lines.
- **Admin settings** (Settings → Kiosk Add Money): `kiosk_topup_max` (default 500) and
  `kiosk_topup_limit_message` (default "Amounts over {limit} can't be added at the kiosk. Please
  contact support."; `{limit}` → "$500.00"). Enforced on the server, shown on the kiosk.
- Frontend guard: Cash/Card screens are in top-up mode only when `context.topup` is set AND no plan
  is; plan purchase paths also clear `topup`.
- Tests: `tests/test_kiosk_topup.py` (11); suite 214.

## Kiosk "My History" (2026-11-15)

- Manage My Account (PIN) → **My History** with three tabs: **My Plans** (every membership with
  status active / frozen / starts later / used up / ended, dates, swims left, plus all upcoming
  auto-charges with date, plan, member price and card), **Visits** (last 50 check-ins, local time,
  guests, plus this-month / this-year counts) and **Payments** (last 50 transactions: what, amount,
  how paid — card brand + last 4, cash, account balance, front desk — refunds marked).
- Backend: `POST /api/kiosk/account-history {member_id, pin}` → `services/account_history_service.py`.
  POST so the PIN never appears in a URL/log; rate limited 15/min; PIN lockout rules apply.
  Deliberately omits admin notes, processor tokens and staff ids. `[PERF] op=kiosk.account_history`.
- Purely additive: new screen `kiosk/screens/HistoryScreen.jsx`, one button in ManageAccountScreen,
  one route in KioskApp. Tests: `tests/test_kiosk_history.py` (PIN, GET refused, member scoping,
  no internal fields, empty member).
- Also: request log (`perf.log`) now masks `pin=`/`password=`/`token=`/`card_number=`/`cvv=` in query
  strings — the kiosk's saved-cards screen sends `?pin=` and three such lines had been logged on prod
  (scrubbed at deploy).

## Saved cards typed into the admin were never chargeable (2026-11-05)

- **Symptom:** charging a "card on file" (misc sale, membership, auto-charge) failed with USAePay's
  "card number must be between 13 and 16 digits" for 7 of 24 saved cards.
- **Cause:** `UsaepayPaymentAdapter.generate_card_token` (admin "add card by number") used the
  `/customers` API, which returns a 17-char *payment-method key* (`dn02p95bn2f9bj7y8`). Only *card
  tokens* (`tqb9-o076-tpfk-lb8l`, from a sale/authonly with `save_card`, kiosk, terminal) are valid
  in `creditcard.number`. Shipped in 9991691 (2026-06-16); every typed-in card since was dead.
- **Fix:** `generate_card_token` now uses `cc:save` → `savedcard.key` (a real card token).
  `charge_saved_card` refuses payment-method keys with a plain "re-add this card" message instead of
  calling USAePay, and logs every decline with the processor's result code/error.
  `convert_payment_method_key(custkey, pmkey)` wraps `GET /customers/{c}/payment_methods/{p}/cardref`.
- **Charging cards that live on a USAePay customer record:** USAePay's `cardref` conversion endpoint
  returns an empty 200 on this account, so instead the adapter supports a self-describing token
  `cust:<custkey>:<pmkey>` (`make_customer_token` / `parse_customer_token`) and `charge_saved_card`
  runs `command: customer:sale` with `custkey` + `paymethod_key` for it. Bare payment-method keys are
  refused with a "remove and re-add" message before any processor call.
- **Repair of the 7 existing cards:** `python -m app.scripts.repair_card_tokens [--apply]` (run in the
  backend container) recovers each card's customer key from the backend log line
  `card stored via customer API: member=…, last4=…, customer=…` (latest match wins) and rewrites
  `processor_token` to the `cust:` form — DB only, no processor calls — plus a
  `saved_card.token_repaired` activity-log entry. Dry run by default. Applied on prod 2026-11-05.
- **Admin UX:** turning auto-charge off on a saved card now opens a confirmation that names the plan,
  the card, the member and the next scheduled charge date that will be skipped (MemberDetail.jsx).
- Tests: `tests/test_usaepay_tokens.py` (httpx.Client faked).

## Admin list performance + structured perf logging (2026-11-05)

- **Root cause of "slow admin":** `GET /api/checkins` loaded every check-in and guest visit and then
  did 2+ lazy queries per row (member → 4 selectin relationships, membership → plan): ~7,800 queries
  and 5.3 s per page view with ~1,000 check-ins (measured on a copy of prod data). Host RAM was a
  separate, already-fixed issue.
- **Fix:** bulk loads. `member_display_names()` (member_service) returns names for a set of ids in one
  query without instantiating `Member`; check-ins eager-load memberships (`selectinload`, plans ride
  along), guest plan prices are fetched in one `IN` query; swipes/transactions use the name map for
  the page; members list fetches the page's active memberships in one query.
  Result (prod data copy): check-ins 5.3 s / 7,766 q → 33 ms / 8 q; members 54 → 10 q; has_plan
  217 → 10 q; swipes 147 → 4 q; transactions 77 → 6 q. API responses verified byte-identical before
  and after across 14 filter/page variants. `tests/test_list_query_counts.py` guards a flat budget.
  Remaining growth vector: check-ins/swipes still merge member + guest rows in Python (linear in
  table size, ~0.3 s at 10k rows). Next step if needed: UNION in SQL and paginate there.
- **Structured perf logging** (`app/services/perf_log.py`, logger `app.perf`, file `logs/perf.log`):
  `[REQ] method= path= query= status= ms= queries= ip= ua=` per API request (WARNING + `slow=1` when
  ≥ 1 s or 5xx; ip honours X-Forwarded-For), and `[PERF] op=<endpoint> ... steps=name:ms/rows,...
  total_ms= queries=` from `StepTimer` inside the check-ins, swipes, transactions and members lists
  (WARNING on any step ≥ 500 ms). Query counting is a per-request ContextVar fed by a SQLAlchemy
  Engine-level `before_cursor_execute` listener.

## Settings → Backup tab crash + lost uploads (2026-10-30)

- **Crash:** the 2026-10-27 timezone audit used `timezone` inside `AutomaticBackupSection` and
  `BackupRestoreSection` without calling `useTimezone()` there (only the parent `Settings` had it).
  Opening Settings → Backup threw `ReferenceError: timezone is not defined` and, with no admin
  error boundary, blanked the whole admin until reload. Fixed by adding the hook to both components.
- **Lost uploads:** `/app/uploads` (kiosk background image) lived only inside the backend container,
  so every `compose build && up` wiped it; prod's background image 404'd after the 09:13 deploy.
  Now host-mounted as `./uploads:/app/uploads` (gitignored). The owner must re-upload the
  background once after this deploy.

## Current Phase: Phase 11 — Pool Scheduling

### Overall Progress

| Phase | Status | Notes |
|---|---|---|
| Phase 1 — Database + Backend API | **Complete** | All models, schemas, services, routers, Alembic, Docker |
| Phase 2 — Admin Panel | **Complete** | Full admin UI with all pages, auth, charts, settings |
| Phase 3 — Kiosk UI | **Complete** | All screens, RFID listener, touch-optimized, inactivity timer |
| Phase 4 — Payment + Cash + PIN | **Complete** | PIN service, cash flow, stub adapter built in Phase 1; kiosk payment screens built in Phase 3 |
| Phase 5 — Recurring Billing + Saved Cards | **Complete** | Auto-charge service, saved card management, APScheduler, kiosk + admin UI |
| Phase 6 — Docker + Nginx | **Complete** | docker-compose.yml, Dockerfiles, nginx.conf done |
| Phase 7 — HA/Notification Hooks | **Complete** | 8 webhook events, scheduled expiry check + daily summary, admin webhook config UI |
| Phase 8 — Payment Processors, Email, SIP & UI Polish | **Complete** | Stripe/Square/Sola adapters, SMTP email, SIP/FusionPBX, dark mode, kiosk transitions, skeletons |
| Phase 9 — UX Polish & Admin Enhancements | **Complete** | Kiosk UX improvements, swim pass stacking, signup, backup/restore, membership management |
| Phase 10 — Senior Discounts & Monthly Billing | **Complete** | Senior citizen discounts, DOB tracking, monthly pro-rated billing, permanent member delete |
| Phase 11 — Pool Scheduling | **Complete** | Weekly schedules, men's/women's hours, schedule overrides, gender-based check-in validation |

---

## What Has Been Built

### Infrastructure

- [x] Project repository initialized
- [x] Design document created (`docs/DESIGN.md`)
- [x] Claude instructions file created (`CLAUDE.md`)
- [x] Status tracking file created (`docs/STATUS.md`)
- [x] `.gitignore` configured
- [x] `.env.example` with all env vars documented

### Backend

- [x] Project structure and dependencies (`requirements.txt`)
- [x] Config from environment variables (`app/config.py`)
- [x] Database connection and session management (`app/database.py`)
- [x] FastAPI app with CORS, rate limiting, lifespan (`app/main.py`)
- [x] **15 SQLAlchemy models:** Member, Card, Plan, Membership, Checkin, Transaction, User, Setting, GuestVisit, MembershipFreeze, SavedCard, ActivityLog, PinLockout, PoolSchedule, ScheduleOverride
- [x] Alembic migration setup (env.py, script template, alembic.ini)
- [x] **Auth system:** JWT access/refresh tokens, password hashing, role-based guards
- [x] **PIN system:** PIN hashing, verification, lockout after max attempts
- [x] **Member service:** CRUD, search, credit adjustments, card management
- [x] **Checkin service:** Membership-aware check-in with swim pass deduction
- [x] **Membership service:** Create, update, swim adjustment, freeze/unfreeze
- [x] **Payment service:** Cash processing (with overpay-to-credit or change-due), card (stub), credit balance, split payment (cash + card)
- [x] **Report service:** Dashboard stats, revenue by period, swim stats, membership breakdown
- [x] **Settings service:** Default settings, DB-backed overrides
- [x] **Activity logging service:** Before/after snapshots for admin audit trail
- [x] **Notification service:** Full webhook system with 8 event types, per-event URL configuration, fire-and-forget delivery
- [x] **Seed service:** Auto-creates default admin and default settings on startup
- [x] **Rate limiter:** slowapi-based per-IP limiting on kiosk endpoints
- [x] **Payment adapters:** Base interface with tokenize/charge_saved_card/test_connection methods, Stub adapter (always succeeds), Cash adapter (rejects card ops), Stripe adapter (PaymentIntent + Customer API), Square adapter (Payments + Customers API), Sola adapter (REST/httpx), USAePay adapter (REST API v2/httpx)
- [x] **Auto-charge service** (`services/auto_charge_service.py`): process_due_charges (daily scheduler), enable/disable auto-charge, on-demand saved card charging, email receipt on success
- [x] **APScheduler** integrated in app lifespan — 3 daily jobs: auto-charge (06:00), membership expiry check (07:00), daily summary (21:00)
- [x] **Email service** (`services/email_service.py`): SMTP-based send_email(), test_email_connection(), send_auto_charge_receipt(), send_membership_expiring_email(), send_membership_expired_email()
- [x] **SIP service** (`services/sip_service.py`): FusionPBX REST API integration, originate_call(), call_for_change_needed(), test_sip_connection()
- [x] **Sensitive settings masking** — GET endpoint returns masked values (••••••) for API keys and passwords; PUT filters out masked values to prevent overwriting secrets
- [x] **10 Pydantic schema modules:** auth, member, card, plan, membership, checkin, transaction, kiosk, settings, report
- [x] **12 API routers:** auth, members, cards, plans, memberships, checkins, payments, transactions, reports, settings, kiosk, schedules
- [x] All kiosk endpoints: scan, search, checkin, plans, pay/cash, pay/card (with saved card support + save-after-payment), pay/split, freeze, unfreeze, saved-cards CRUD, tokenize, set-default, auto-charge enable/disable, guest visit, change notification, verify-pin, signup
- [x] All admin endpoints: full CRUD for members/plans/memberships, transaction management, reports with CSV export, settings management, member saved cards view + delete, member memberships view + manage, full system backup/export, system restore/import, member PIN unlock, members CSV import/export
- [x] Activity logging on all admin mutations
- [x] **Webhook events** fired from: kiosk checkin, credit payment (low balance), auto-charge success/failure
- [x] **Webhook test endpoint** `POST /api/settings/webhook-test?event_type=<type>` for admin testing
- [x] **Payment test endpoint** `POST /api/settings/payment-test?processor=<type>` for admin testing
- [x] **Email test endpoint** `POST /api/settings/email-test` for admin testing
- [x] **SIP test endpoint** `POST /api/settings/sip-test` for admin testing
- [x] **Membership expiry check** scheduled job fires `membership_expiring` and `membership_expired` webhooks + sends expiry emails
- [x] **Daily summary** scheduled job fires stats webhook at 21:00
- [x] **Test suite** — 38 pytest tests covering auth, kiosk scan/search/checkin, cash/card/split payments, PIN verification + lockout
- [x] **Consistent logging** — Every service, router, and payment adapter uses `logging.getLogger(__name__)` with structured key=value messages
- [x] **Global log format** configured in main.py: `%(asctime)s [%(levelname)s] %(name)s: %(message)s`

### Frontend — Admin Panel

- [x] React + Vite + Tailwind CSS project setup
- [x] Inter font, custom brand color palette, @tailwindcss/forms plugin
- [x] **API client layer** with Axios, JWT interceptor, auto-refresh, 8 API modules (auth, members, plans, checkins, payments, reports, settings, auth) — settings API includes testPaymentConnection, testEmail, testSipCall
- [x] **Auth context** with login/logout state management
- [x] **useApi hook** for data fetching with loading/error states
- [x] **12 shared components:** Button (4 variants, 4 sizes, loading state), Modal (keyboard dismiss, backdrop blur), Table (pagination, loading, empty state), Badge (6 colors), Card + CardHeader, Input (with error/help text), Select, StatCard (5 color themes), EmptyState, PageHeader, ConfirmDialog, Skeleton (SkeletonLine, SkeletonCard, SkeletonStatCards, SkeletonTable) — all with dark mode support
- [x] **Admin layout:** Sidebar with icon navigation (desktop fixed + mobile overlay), Header with user menu + logout, responsive design with mobile hamburger menu
- [x] **Login page:** Gradient background, branded card, form validation, JWT token storage, auto-redirect
- [x] **Dashboard:** 5 stat cards (check-ins, swimmers, revenue, memberships, guests), quick action links, system status panel
- [x] **Members list:** Search by name/phone/email, paginated table with avatar initials, status badges, click-to-detail
- [x] **Member detail:** Info card, RFID cards list with deactivate, saved payment cards section with auto-charge status and admin delete/add, memberships section with swim progress bars and management (add with payment/adjust/deactivate), activity log timeline, credit adjustment modal, deactivate confirmation dialog, edit/back navigation
- [x] **Member form:** Create + edit mode, all fields, PIN on create, textarea for notes, validation
- [x] **Plans list:** Card grid layout with type badges, pricing display, inline edit/deactivate, modal form for create/edit with plan-type-aware fields
- [x] **Transactions list:** Filterable by type/method/date range, paginated table, color-coded badges, CSV export button, clear filters
- [x] **Revenue report:** Date range + grouping selectors, stacked bar chart (Recharts) for cash/card/credit breakdown, stat cards, membership breakdown with progress bars
- [x] **Swim report:** Date range selector, stat cards, donut pie chart for check-in types
- [x] **Settings page:** 4 category tabs (General, Payments, Notifications, Backup), 13 grouped sections (Kiosk, Timer, PIN, Fees, Features, Notifications & Webhooks, Payment Processor, Stripe/Square/Sola Configuration, Email SMTP, SIP/Phone System), toggle switches, webhook URL fields with inline "Test" buttons, password fields with show/hide toggle, conditional group rendering (processor-specific), Test Connection buttons, sticky save bar with unsaved changes indicator
- [x] **Backup & Restore:** Full system export to JSON (all tables), import from JSON with confirmation modal, includes members, plans, memberships, transactions, settings, cards, checkins, saved cards, guest visits, activity logs
- [x] **Guest visits page:** Paginated list of walk-in guest visits with name, phone, payment details
- [x] **Plans list:** Active subscriber count displayed on each plan card
- [x] **App routing:** Protected routes, nested admin layout, all page routes wired

### Frontend — Kiosk UI

- [x] **Kiosk API client** (`api/kiosk.js`) — 21 endpoint functions: scan, search, checkin, getPlans, payCash, payCard (with save options), paySplit, notifyChange, freeze, unfreeze, guestVisit, getSettings, getSavedCards, tokenizeAndSaveCard, updateSavedCard, deleteSavedCard, setDefaultCard, enableAutoCharge, disableAutoCharge, verifyPin, signup
- [x] **KioskApp** (`kiosk/KioskApp.jsx`) — State-machine screen manager with RFID listener, inactivity timer, settings loading, and screen transitions (fade crossfade via ScreenTransition component)
- [x] **7 kiosk components:**
  - RFIDListener — Captures USB HID keyboard input from RFID reader, 200ms buffer timeout, Enter key triggers scan
  - NumPad — Touch-friendly number pad with optional decimal point, backspace, clear
  - MemberCard — Member info display with name, status indicator, plan details, credit balance, frozen state
  - PlanCard — Plan option card with type icon, price, swim count / duration, selected state
  - InactivityTimer — Global inactivity detection with configurable timeout, "Still Here?" overlay with countdown progress bar
  - KioskButton — Large touch-target button with 5 variants, 3 sizes, loading state, active scale animation
  - AutoReturnBar — Countdown progress bar for auto-return to idle after actions
- [x] **18 kiosk screens:**
  - IdleScreen — Welcome screen with pool name, RFID scan prompt, "Search Account", "Guest Visit", and "New Member" buttons
  - MemberScreen — Member info card, Check In button (active plan), purchase prompt (no plan), unfreeze option (frozen), manage account
  - CheckinScreen — Success view with auto-return, simplified flow (guest count removed from this screen)
  - SignUpScreen — New member self-registration with first name, last name, phone, email, and 4-digit PIN
  - SearchScreen — Name/phone search input with 300ms debounce, results list with member cards, tap-to-select
  - PinScreen — 4-digit PIN entry with numpad, dot indicators, API-verified PIN before navigation, handles unfreeze directly
  - PaymentScreen — Plan grid selection, payment method chooser (Cash / Card / Split)
  - CashScreen — Amount numpad with decimal, price display, overpay-to-credit messaging, change detection
  - CardPaymentScreen — Card payment with saved card selector, default card highlight, new card option with save toggle
  - ChangeScreen — "Someone will bring your change" notification with amount display, auto-return
  - StatusScreen — Configurable success/error/info display with icon, title, message, auto-return
  - GuestScreen — Two-step flow: name + phone entry, then plan selection + pay method
  - ManageAccountScreen — Account overview with membership status, manage saved cards, purchase/top-up, freeze membership
  - FreezeScreen — Days-to-freeze numpad entry, PIN-verified freeze action
  - SavedCardsScreen — List all saved cards with rename/delete/set-default/auto-charge actions, add new card button
  - AddCardScreen — Simulates card read (stub mode), card brand selection, friendly name entry, tokenize + save
  - AutoChargeScreen — Card info display, monthly plan selection grid, enable/disable auto-charge with next charge date
  - SplitPaymentScreen — Cash amount numpad + saved card selector, live cash/card split display, submits to split payment endpoint
- [x] **Route wiring:** `/kiosk` route added to App.jsx, default redirect changed to `/kiosk`
- [x] **Consistent error handling** — All API calls use `.catch()` with `err.response?.data?.detail` extraction, no silent failures

### Frontend — UI Polish (Phase 8)

- [x] **Dark mode** — Tailwind `darkMode: "class"`, ThemeContext with localStorage persistence, Sun/Moon toggle in admin Header
- [x] **All shared components** have `dark:` variant classes (backgrounds, borders, text, rings)
- [x] **All admin pages** have `dark:` variant classes (Dashboard, Members, Plans, Transactions, Reports, Settings, Login)
- [x] **Admin layout** (Sidebar, Header, Layout) have `dark:` variant classes
- [x] **Kiosk screen transitions** — ScreenTransition component with 150ms fade crossfade on screen changes
- [x] **CSS keyframe animations** — animate-fade-in, animate-slide-up, animate-scale-in, animate-checkmark-pop, skeleton-pulse
- [x] **Micro-animations** — PlanCard scale-on-select (scale-[1.03]), CheckinScreen checkmark pop, NumPad button bounce (active:scale-90)
- [x] **Loading skeletons** — Replaced spinners with skeleton placeholders in Dashboard, PlansList, Settings, RevenueReport, SwimReport, MemberDetail, MemberForm

### DevOps

- [x] Docker Compose configuration (postgres, backend, frontend, nginx)
- [x] Backend Dockerfile (with auto-migration on startup)
- [x] Frontend Dockerfile (multi-stage build)
- [x] Nginx reverse proxy configuration
- [x] Environment variable setup (`.env.example`)

---

## Known Issues

_None._

---

## Phase 8 Implementation Notes (2026-02-18)

### Payment Processor Backend
- `get_payment_adapter()` now accepts `db: Session` parameter — reads `payment_processor` setting from DB instead of env var
- Processor config (API keys, secrets) read from DB settings via `get_processor_config()` helper
- Three new adapters: Stripe (PaymentIntent/Customer API), Square (squareup SDK, location-scoped), Sola (httpx REST)
- All adapters implement `test_connection()` for admin verification
- `payment_adapter` removed from `config.py` — DB settings is sole source of truth
- Sensitive settings (API keys, passwords) masked with "••••••" on GET; PUT filters out masked values

### Email Service
- SMTP-based using `smtplib` — reads config from DB settings
- Wired to: membership expiry check (expiring + expired emails), auto-charge success (receipt)
- TLS support via `email_tls_enabled` setting

### SIP / Phone Integration
- FusionPBX REST API for outbound call origination
- Wired to `send_change_notification()` — triggers SIP call to staff when change is needed
- Configurable via `sip_*` settings in admin

### Admin Settings UI
- 13 setting groups with conditional rendering (processor-specific groups shown/hidden based on `payment_processor` value)
- Password field type with show/hide eye toggle
- Test Connection buttons for payment processor, email, and SIP

### UI Polish
- Dark mode with Tailwind `darkMode: "class"` and ThemeContext (persists to localStorage)
- Kiosk screen transitions (150ms fade crossfade)
- Skeleton loading states replacing full-page spinners
- Micro-animations on interactive kiosk elements

---

## Bug Fixes (2026-02-18)

1. **Split payment was broken** — PaymentScreen "Split Payment" button navigated to CashScreen instead of a split flow; backend calculated card remainder but never charged it. Fixed by creating SplitPaymentScreen and rewriting the backend to process both cash and card transactions.
2. **`change_due` always returned 0** — Cash overpayment was silently added to credit with no option for physical change. Added `wants_change` flag to cash payment; CashScreen now shows two options when overpaying: "Add to Credit" or "I Need Change" (which triggers staff notification).
3. **`JSONB` → `JSON` in ActivityLog** — Switched from PostgreSQL-specific `JSONB` to generic `JSON` for cross-database test compatibility. No functional difference (column only stores audit snapshots, never queried).
4. **bcrypt 5.0 incompatible with passlib 1.7.4** — Pinned `bcrypt==4.0.1` in requirements.txt to fix password hashing errors.

---

## Decisions & Deviations from Original Design

- Added `pin_hash` field directly on the `Member` model (not a separate table) for simplicity
- Added `friendly_name` field on `SavedCard` model for card naming feature
- Split payment creates two separate transactions (cash + card) and a single membership; if cash covers the full amount, falls back to regular cash payment
- Cash payment supports `wants_change` flag: when false, overpayment goes to credit; when true, overpayment returned as `change_due` and staff is notified
- The `credit` model from the design was not created as a separate model — credit is tracked as `credit_balance` on `Member` and as `Transaction` records
- Admin panel uses Recharts for charts (bar charts for revenue, pie charts for swim types)
- Settings page uses toggle switches for boolean settings and a sticky bottom save bar
- Toast notifications use react-hot-toast with custom branded styles
- Kiosk UI uses a state-machine pattern (not React Router) for screen management — simpler for the kiosk use case where screens transition based on actions rather than URLs
- Default route (`/`) redirects to `/kiosk` (the kiosk is the primary interface), admin accessed at `/admin`
- KioskApp manages its own Toaster instance positioned at top-center (vs admin's top-right)
- Kiosk settings loaded from `/api/settings` endpoint on KioskApp mount (reuses admin settings endpoint without auth)
- Auto-charge uses APScheduler (BackgroundScheduler) instead of Celery — appropriate for single-server kiosk deployment, no Redis needed
- Auto-charge limited to monthly plans only — single swims and swim passes don't have fixed renewal cycles
- Swim pass stacking — purchasing a new swim pass adds swims to existing active swim pass instead of creating duplicate membership
- Only one card per member can have auto-charge enabled (enabling on one card disables any other)
- Stub adapter generates fake tokens and always succeeds for charge_saved_card — useful for testing without real processor
- Payment processor config stored in DB settings (not env vars) — allows switching processors from admin UI without restart
- Sensitive settings masked with "••••••" on GET; PUT filters out masked values to prevent overwriting secrets
- Email uses smtplib directly — simpler than async alternatives for scheduler context
- SIP integration uses FusionPBX REST API, not raw SIP protocol
- Dark mode uses Tailwind `darkMode: "class"` with React Context persisted to localStorage
- Kiosk screen transitions use opacity-based crossfade (150ms)
- Loading skeletons replace spinners for better perceived performance

---

## Logging & Error Handling (2026-02-18)

### Backend Logging Added

All 10 services, 11 routers, and 2 payment adapters now use consistent structured logging:

- **payment_service.py** — Cash/card/credit payment lifecycle, overpayment handling, low balance alerts
- **checkin_service.py** — Check-in success/failure, swim pass deduction, membership validation
- **membership_service.py** — Create, update, swim adjust, freeze/unfreeze
- **member_service.py** — Create, update, deactivate, credit adjust, card assign/deactivate
- **pin_service.py** — PIN verification, failed attempts, account lockouts (security audit trail)
- **auth_service.py** — Token decode failures, user not found, admin access denied
- **activity_service.py** — Debug-level activity log entries
- **settings_service.py** — Settings update with key count
- **seed.py** — Admin creation and settings seeding
- **All routers** — Request-level logging for key operations (login, kiosk actions, settings, reports)
- **Payment adapters** — Stub payment initiation/tokenization, cash adapter unsupported operation warnings

### Frontend Error Handling Fixed

- **Dashboard, MembersList, MemberForm, RevenueReport, SwimReport** — Added missing `.catch()` on data load
- **MemberDetail** — Fixed 3 empty catch blocks + added `.catch()` to initial data load
- **Settings** — Added `.catch()` to settings load, fixed save/test webhook catch blocks
- **Login** — Fixed catch block to extract server error detail
- **SavedCardsScreen** — Fixed 3 empty catch blocks with specific error messages
- **SplitPaymentScreen** — Added `console.warn` for background card loading failure
- **API client** — Added `console.warn` for token refresh failures

---

---

## Phase 9 Implementation Notes (2026-02-19)

### Kiosk UX Improvements
- **PIN verification** now calls API before navigation — invalid PINs rejected immediately with toast error
- **Search debounce** — 300ms delay on search input to reduce API calls while typing
- **Check-in simplified** — CheckinScreen now shows success view only, guest count handled elsewhere
- **Inactivity timer** — Added `key={screen}` prop to reset timer on every screen change
- **Guest screen** — Phone field now required for walk-in guests

### Swim Pass Stacking
- When purchasing a new swim pass, system checks for existing active swim_pass membership
- If found, adds new swims to existing pass instead of creating duplicate membership
- Prevents members from having multiple overlapping swim passes

### Kiosk Self-Registration (SignUpScreen)
- New members can register themselves at kiosk without admin
- Fields: first name, last name, phone (required), email (optional), 4-digit PIN
- Creates member record and returns member status for immediate check-in

### Manual Card Entry
- CardPaymentScreen now supports manual entry when no card reader available
- User enters last 4 digits and selects card brand from dropdown
- Useful for testing and environments without physical card readers

### Admin Panel Enhancements
- **Settings tabs** — Organized into 4 categories: General, Payments, Notifications, Backup
- **Backup/Restore** — Full system export/import for server migration or data backup
- **Guest visits page** — View all walk-in guest visits with pagination
- **Plan subscriber counts** — Each plan card shows number of active subscribers
- **Member memberships** — View and manage member's plans with swim adjustment and deactivation

### Member History
- Now includes both ActivityLog entries AND Checkin records
- Merged and sorted by date for complete member timeline

### Admin PIN Unlock
- Added `unlock_member_pin` and `get_pin_lockout_status` functions to pin_service
- PIN lockout status shown in member detail when account is locked
- Admin can click "Unlock" button to clear failed attempts and unlock account

### Members CSV Import/Export
- Export all members to CSV with name, phone, email, credit balance, status
- Import members from CSV with validation for duplicates
- Import reports errors and skipped rows

### Admin Check-ins Page
- New Check-ins page added to admin sidebar with ClipboardCheck icon
- Filterable by: search (member name), check-in type, date range (start/end), unique members only
- Quick date filter buttons: Today, This Week, This Month
- Displays: member name with initials avatar, type badge, guest count, date/time, notes
- Shows total check-ins and unique member count
- CSV export of filtered results
- Clicking a row navigates to member detail page
- Backend filtering supports all filter combinations with proper date range handling

### Admin PIN Reset
- Admin can reset/modify member PINs from member detail page
- PIN must be 4-6 digits
- Logs action in activity log
- Automatically unlocks PIN if account was locked

### Kiosk Settings Auto-Refresh
- Settings refresh every 30 seconds when on idle screen
- Allows admin changes to take effect without manual kiosk refresh
- Stops polling when navigating away from idle screen

### Account Credit Payment
- Members can use account credit towards plan purchases
- Payment screen shows "Account Credit" option with Wallet icon
- Full credit payment when balance covers entire amount
- Partial credit with CreditPartialScreen when credit doesn't cover full amount
- Cash or card can be used for remaining balance after credit applied

### Inactivity Timer Fixes
- Fixed stale closure issue causing timer to not work on input screens
- Uses refs to track warning state without dependencies
- Removed mousemove event to prevent constant timer resets
- Dialog dismissible by clicking anywhere on screen

---

---

## Phase 10 Implementation Notes (2026-02-22)

### Senior Citizen Discount System
- Added `date_of_birth` (DATE, nullable) and `is_senior` (BOOLEAN, default false) fields to Member model
- Added `senior_age_threshold` setting (default: 65) to configure senior eligibility age
- SignUpScreen and EditProfileScreen allow members to enter DOB
- When DOB qualifies for senior discount, checkbox auto-selects
- Admin MemberForm also supports DOB and senior flag editing

### Senior Plans
- Added `is_senior_plan` (BOOLEAN, default false) field to Plan model
- Admin plan form includes "Senior Citizen Discount Plan" checkbox
- Senior badge shows on plan cards in admin list
- Kiosk filters plans by member's senior status — senior members see senior plans

### Monthly Billing Overhaul
- Changed monthly plans from `duration_days` to `duration_months`
- Added `duration_months` (INTEGER, nullable) field to Plan model
- Added `next_billing_date` (DATE, nullable) field to Membership model
- Pro-rated billing: first month charges only remaining days at daily rate
- Plans endpoint returns `prorated` object with `prorated_price`, `days_remaining`, `days_in_month`, `full_price`
- Plan cards show regular price large, "Pay today: $X.XX" in green below
- Payment screen shows "amount due today" for monthly plans

### Member Management
- Added permanent delete option for deactivated members (removes all related data)
- "Manage Account" renamed to "Manage My Account" in kiosk
- Members can edit DOB from kiosk Edit Profile screen

### Check-in Fixes
- Single swim plan type now works for check-in (was only handling monthly and swim_pass)
- Single swim membership marked inactive after use

### Signup Flow Improvements
- Card validation during signup checks if card is already assigned
- Button changed from "Continue to Plans" to "Create Account"
- Success toast "Account created successfully!" shown before redirect to plans
- Search screen only searches after 3+ characters typed

### Database Migrations Added
- `b2c3d4e5f6g7_add_senior_fields.py` — date_of_birth, is_senior on members
- `c3d4e5f6g7h8_add_senior_plan_field.py` — is_senior_plan on plans
- `d4e5f6g7h8i9_add_monthly_billing_fields.py` — duration_months on plans, next_billing_date on memberships

---

---

## Admin Payment Flow Enhancement (2026-02-24)

### Admin Payment Collection on Membership Add
- Admins can now optionally collect payment when adding a membership to a member
- `POST /memberships` endpoint extended with optional `payment` field
- Payment options:
  - **Cash payment** — Records transaction with amount tendered
  - **Saved card** — Charges existing saved card via `charge_saved_card_now()`
  - **New card** — Optionally tokenizes and saves card for future use
  - **Autopay** — Can enable auto-charge for monthly plans when saving new card
- Response includes `transaction_id`, `saved_card_id`, and status `message`

### Admin Add Card on File
- New `POST /members/{member_id}/saved-cards` endpoint for admin to add payment cards
- No PIN required (admin action)
- Accepts: card_last4, card_brand, friendly_name (optional)
- Tokenizes card via payment adapter and creates SavedCard record

### Frontend Updates
- Add Membership modal expanded with payment collection options:
  - "Collect payment now" checkbox
  - Payment method selection (Cash/Card)
  - Cash amount input
  - Saved card selection or new card entry
  - Save card checkbox
  - Enable autopay checkbox (monthly plans only)
- "Add Card" button added to Saved Cards section in member detail
- New "Add Payment Card" modal for standalone card management

### Files Modified
- `backend/app/schemas/membership.py` — Added PaymentInfo, MembershipCreateWithPaymentResponse, SavedCardCreate, SavedCardResponse
- `backend/app/routers/memberships.py` — Extended POST /memberships with payment processing
- `backend/app/routers/members.py` — Added POST /members/{member_id}/saved-cards
- `frontend/src/api/members.js` — Added addMemberSavedCard()
- `frontend/src/admin/pages/Members/MemberDetail.jsx` — Added payment flow and add card UI

---

## Pool Scheduling System (2026-02-24)

### Weekly Schedule Management
- New `pool_schedules` table for recurring weekly time blocks
- Schedule types: Open Swim, Men Only, Women Only, Lap Swim, Lessons, Maintenance, Closed
- Each block has: name, type, day_of_week (0-6), start_time, end_time, priority, notes, is_active
- Higher priority blocks override lower priority when times overlap
- Full CRUD API at `GET/POST/PUT/DELETE /api/schedules`
- `GET /api/schedules/weekly` returns full week organized by day
- `GET /api/schedules/current` returns current pool status with restrictions

### Schedule Overrides
- New `schedule_overrides` table for temporary date/time-based overrides
- Overrides take precedence over regular weekly schedule when active
- Fields: name, type, start_datetime, end_datetime, is_active, notes, created_by
- Use cases: holidays, private events, special hours
- Full CRUD API at `GET/POST/PUT/DELETE /api/schedules/overrides`

### Gender-Based Check-in Validation
- Added `gender` field to Member model (male/female/null)
- During men_only or women_only hours, kiosk validates member gender before check-in
- Friendly error messages: "Sorry, this is currently Men's/Women's Hours. Please come back during..."
- Gender can be set in admin MemberForm and kiosk signup/profile

### Admin UI
- New "Schedules" page with sidebar navigation (Calendar icon)
- Tab interface: Weekly Schedule | Special Overrides
- Weekly view shows 7-day grid with color-coded time blocks per type
- Legend displays all schedule type colors
- Active override warning banner when override is in effect
- Create/Edit/Delete modals for schedules and overrides
- Bulk clear all schedules option

### Database Changes
- Migration `e5f6g7h8i9j0_add_schedules_and_gender.py`:
  - Creates `scheduletype` enum
  - Creates `pool_schedules` table
  - Creates `schedule_overrides` table
  - Adds `gender` column to `members` table

### Files Added
- `backend/app/models/pool_schedule.py` — PoolSchedule, ScheduleOverride, ScheduleType
- `backend/app/schemas/pool_schedule.py` — Create/Update/Response schemas
- `backend/app/routers/schedules.py` — Full CRUD + current/weekly endpoints
- `frontend/src/api/schedules.js` — API functions
- `frontend/src/admin/pages/Schedules/ScheduleManager.jsx` — Admin UI

### Files Modified
- `backend/app/main.py` — Added schedules router
- `backend/app/models/__init__.py` — Export new models
- `backend/app/routers/kiosk.py` — Gender-based check-in validation
- `backend/app/schemas/kiosk.py` — Added gender to MemberStatus, signup, profile update
- `backend/app/schemas/member.py` — Added gender to schemas
- `backend/app/services/member_service.py` — Added gender to create_member
- `frontend/src/App.jsx` — Added schedules route
- `frontend/src/admin/layout/Sidebar.jsx` — Added Schedules nav item
- `frontend/src/admin/pages/Members/MemberForm.jsx` — Added gender dropdown

---

---

## USAePay Integration (2026-02-25)

### USAePay Payment Adapter
- Added `usaepay_adapter.py` implementing `BasePaymentAdapter`
- Uses USAePay REST API v2 with Basic auth (API key + seed + SHA256 hash)
- Supports sandbox and production environments
- Endpoints: `/api/v2/transactions` for sales, refunds, tokenization

### Implementation Details
- Authentication: Generates seed, creates SHA256 hash of `apikey+seed+pin`, Base64 encodes auth header
- Sales: `command: "sale"` with amount and creditcard
- Tokenization: Uses `save_card: true` on sales, returns token for future use
- Saved card charges: Token goes in `creditcard.number` field
- Refunds: `command: "refund"` with `trankey` from original transaction
- Test connection: Validates credentials by checking API response

### Settings Added
- `usaepay_api_key` — API key (masked in UI)
- `usaepay_api_pin` — API PIN (masked in UI)
- `usaepay_environment` — sandbox or production

### Frontend
- Added "USAePay" option to payment processor dropdown
- Added USAePay Configuration section with API Key, PIN, and Environment fields
- Test Connection button for verifying credentials

---

## USAePay Terminal Integration (2026-02-25)

### Terminal Payment Support
- Added physical card terminal support via USAePay Payment Engine Cloud API
- Compatible with Castles MP200 terminal (standalone WiFi, EMV, NFC, Bluetooth)
- Terminal payments appear as "Tap to Pay" option in kiosk when terminal is configured

### Backend Changes
- **usaepay_adapter.py** — Added terminal payment methods:
  - `has_terminal()` — Checks if device_key is configured
  - `initiate_terminal_payment()` — Starts payment on physical terminal via Payment Engine
  - `check_terminal_payment_status()` — Polls for payment completion
  - `cancel_terminal_payment()` — Cancels pending terminal payment
  - `TerminalPaymentResult` — Result class with request_key, status, card info

- **kiosk.py router** — Added terminal endpoints:
  - `GET /api/kiosk/terminal/info` — Returns terminal availability
  - `POST /api/kiosk/terminal/pay` — Initiates terminal payment
  - `GET /api/kiosk/terminal/status/{request_key}` — Checks payment status
  - `DELETE /api/kiosk/terminal/cancel/{request_key}` — Cancels payment

- **kiosk.py schemas** — Added terminal schemas:
  - `TerminalPaymentRequest` — member_id, plan_id, pin, save_card, use_credit
  - `TerminalPaymentInitResponse` — request_key, status, amount, error
  - `TerminalPaymentStatusResponse` — complete, approved, transaction_id, card info
  - `TerminalInfoResponse` — has_terminal, terminal_name

- **settings_service.py** — Added `usaepay_device_key` setting for terminal configuration

### Frontend Changes
- **kiosk.js API** — Added terminal API functions:
  - `getTerminalInfo()` — Check terminal availability
  - `initiateTerminalPayment()` — Start terminal payment
  - `checkTerminalPaymentStatus()` — Poll for result
  - `cancelTerminalPayment()` — Cancel pending payment

- **TerminalPaymentScreen.jsx** — New kiosk screen:
  - Shows "Tap or Insert Card" with animated terminal icon
  - Polls for payment completion every 1.5 seconds
  - Handles success, failure, timeout, and cancellation
  - Auto-navigates to success screen on approval

- **PaymentScreen.jsx** — Added "Tap to Pay" button:
  - Only shows when terminal is configured (has_terminal: true)
  - Highlighted as recommended option with brand color ring
  - Navigates to TerminalPaymentScreen

- **KioskApp.jsx** — Registered terminal screen in SCREENS map

- **Settings.jsx** — Added Terminal Device Key field in USAePay config section

### Files Added
- `frontend/src/kiosk/screens/TerminalPaymentScreen.jsx`

### Files Modified
- `backend/app/payments/usaepay_adapter.py`
- `backend/app/routers/kiosk.py`
- `backend/app/schemas/kiosk.py`
- `backend/app/services/settings_service.py`
- `frontend/src/api/kiosk.js`
- `frontend/src/kiosk/KioskApp.jsx`
- `frontend/src/kiosk/screens/PaymentScreen.jsx`
- `frontend/src/admin/pages/Settings/Settings.jsx`

---

---

## Transaction Card Tracking (2026-02-27)

### Card Name Display in Transactions
- Added `saved_card_id` field to Transaction model to track which saved card was used
- TransactionResponse schema now includes `card_last4`, `card_brand`, `card_name` fields
- Member detail transactions list shows card info for card payments
- Displays friendly name if set, otherwise shows "Visa ****1234" format

### Database Changes
- Migration `f6g7h8i9j0k1_add_transaction_saved_card.py`:
  - Adds `saved_card_id` foreign key to transactions table

### Files Modified
- `backend/app/models/transaction.py` — Added saved_card_id field and relationship
- `backend/app/schemas/transaction.py` — Added card info fields to response
- `backend/app/routers/transactions.py` — Populate card info in list response
- `backend/app/services/auto_charge_service.py` — Pass saved_card_id when creating transactions
- `frontend/src/admin/pages/Members/MemberDetail.jsx` — Display card name in transactions

---

## Automatic Backup System (2026-02-27)

### Scheduled Backups
- New backup scheduler integrated with APScheduler
- Configurable schedule: hourly, daily, or weekly
- Configurable backup hour (0-23)
- Runs automatically based on settings

### Remote Storage Options
- **Local path** — Save to local filesystem (e.g., `/backups`)
- **S3/MinIO** — Save to Amazon S3 or S3-compatible storage
  - Configurable: bucket, prefix, access key, secret key, region, custom endpoint
- **SFTP** — Save to SFTP server
  - Configurable: host, port, username, password, remote path

### Retention Policy
- Configurable retention count (3, 7, 14, 30, 60, or 90 backups)
- Automatic deletion of old backups beyond retention limit
- Works with all storage backends

### Admin UI
- New "Automatic Backups" section in Settings > Backup tab
- Enable/disable toggle
- Schedule and time configuration
- Storage type selector with backend-specific config fields
- Test Connection button to verify storage access
- Run Backup Now button for manual triggers
- Last backup status display with success/failure indicator
- Recent backups list with filenames and sizes

### Backend Changes
- **backup_service.py** — New service with:
  - `create_backup_data()` — Generates full system backup JSON
  - `save_to_local()`, `save_to_s3()`, `save_to_sftp()` — Storage backends
  - `cleanup_old_backups_*()` — Retention enforcement per backend
  - `run_backup()` — Main backup function using current settings
  - `list_backups_*()` — List available backups per backend

- **backup.py router** — New endpoints:
  - `POST /api/backup/run` — Trigger manual backup
  - `GET /api/backup/status` — Get backup config and last run status
  - `GET /api/backup/list` — List available backups
  - `POST /api/backup/test` — Test storage connection

- **main.py** — Added hourly backup scheduler job

- **settings_service.py** — Added backup settings:
  - `backup_enabled`, `backup_schedule`, `backup_hour`, `backup_retention_count`
  - `backup_remote_type`, `backup_local_path`
  - S3 settings: `backup_s3_bucket`, `backup_s3_prefix`, `backup_s3_access_key`, etc.
  - SFTP settings: `backup_sftp_host`, `backup_sftp_port`, `backup_sftp_username`, etc.
  - `backup_last_run`, `backup_last_status`, `backup_last_location`

- **requirements.txt** — Added `boto3` and `paramiko` for S3 and SFTP support

### Frontend Changes
- **backup.js API** — Added: `runBackupNow()`, `getBackupStatus()`, `listBackups()`, `testBackupConnection()`
- **Settings.jsx** — New `AutomaticBackupSection` component with full configuration UI

---

## Audit Fixes (2026-03-09)

### Critical Issues Fixed
1. **Terminal payment in-memory dict replaced with database** — Created `pending_terminal_payments` table to support multi-worker deployments and prevent memory leaks. Payments auto-expire after 10 minutes.
2. **NFC script hardcoded IP fixed** — `/api/nfc/script` endpoint now accepts `?backend_url=` parameter to configure the backend URL dynamically.

### High Priority Issues Fixed
3. **date_of_birth column type corrected** — Changed from `DateTime` to `Date` in Member model with migration.
4. **Negative guest count validation added** — Check-in endpoint now rejects negative guest_count values.
5. **Division by zero guard in prorated billing** — `calculate_prorated_price()` now guards against invalid `duration_months` and `days_in_month` values.

### Medium Priority Issues Fixed
6. **SavedCard lazy loading fixed** — Added `lazy="selectin"` to prevent N+1 queries when accessing member's saved cards.

### Documentation Updates
- Added NFC Reader Integration section to DESIGN.md with full API documentation
- Added nfc.py and nfc_reader_service.py to project file structure
- Updated changelog with all fixes

### Database Migrations Added
- `g7h8i9j0k1l2_add_pending_terminal_payments.py` — Creates `pending_terminal_payments` table
- `h8i9j0k1l2m3_fix_date_of_birth_column_type.py` — Changes `date_of_birth` from DateTime to Date

### Files Modified
- `backend/app/models/member.py` — Fixed date_of_birth column type, added lazy loading to saved_cards
- `backend/app/models/pending_terminal_payment.py` — New model for terminal payment tracking
- `backend/app/models/__init__.py` — Added PendingTerminalPayment export
- `backend/app/routers/kiosk.py` — Database-backed terminal payments, negative guest validation, prorated billing guards
- `backend/app/routers/nfc.py` — Dynamic backend URL for script endpoint

---

## Admin Panel Enhancements (2026-03-09)

### Time-of-Day Filtering on Check-ins Page
- Added `start_time` and `end_time` query parameters to check-ins API
- Time filter format: HH:MM (e.g., "09:00", "18:00")
- Filters check-ins by time of day across any date range
- Example: Filter all check-ins from 9am-6pm across March 1-5
- Frontend time picker inputs added to filter bar
- Clear filters button resets time filters

### Active Plans Column in Members List
- Members list now shows each member's active plans as badges
- Plans displayed with color-coded badges (consistent colors per plan name)
- Limited/swim pass plans show remaining swims count: "Summer Pass (8)"
- Members without active plans show "No plan" in gray

### Consistent Active Plan Logic (is_membership_usable helper)
- Created `is_membership_usable()` helper function in report_service.py
- A membership is only considered "usable" if:
  - `is_active` is True
  - Not expired (`valid_until` is None or >= today)
  - Has swims remaining (for limited/swim_pass plans where `swims_used < swims_total`)
- This logic is now used consistently across:
  - Dashboard "Active Plans" count
  - Members list "Plans" column
  - Plans page "active subscribers" count
  - Membership reports

### Date Format Standardization
- Changed date format to MM/DD/YYYY throughout system
- Updated TimezoneContext.jsx formatDate() default options
- Affects: Check-ins list, Transactions list, Members list, Member detail

### Dashboard Label Fix
- Changed "Active Memberships" to "Active Plans" for clarity

### Backend Changes
- `backend/app/routers/checkins.py` — Added start_time/end_time query parameters, time-of-day filtering
- `backend/app/routers/members.py` — Added active_plans to member list response
- `backend/app/routers/plans.py` — Use is_membership_usable for subscriber counts
- `backend/app/services/report_service.py` — Added is_membership_usable() helper, updated dashboard and report functions
- `backend/app/schemas/member.py` — Added ActivePlanInfo, MemberWithPlansResponse schemas

### Frontend Changes
- `frontend/src/admin/pages/Checkins/CheckinsList.jsx` — Time picker inputs, updated filters
- `frontend/src/admin/pages/Members/MembersList.jsx` — Plans column with badges, advanced filters
- `frontend/src/admin/pages/Dashboard.jsx` — "Active Plans" label
- `frontend/src/context/TimezoneContext.jsx` — MM/DD/YYYY date format

### Members List Advanced Filters
- **Status**: Filter by Active/Inactive members
- **Has Plan**: Filter by whether members have an active usable plan
- **Specific Plan**: Filter by members with a specific plan
- **Has Credit**: Filter by members with credit balance > 0
- **Joined After**: Filter members who joined on or after a date
- **Joined Before**: Filter members who joined on or before a date
- All filters have visual highlighting when active
- Clear filters button resets all filters

---

---

## Admin & Auto-Charge Enhancements (2026-03-12)

### Guest Transaction Tracking
- Added `guest_name` field to Transaction model
- When giving change to guest visitors, the guest's name is stored in the refund transaction
- Transactions list shows "Guest - [Name]" for guest transactions

### Revenue Calculation Fix
- Fixed revenue to properly subtract refunds (change given to guests)
- Revenue = Payments - Refunds
- Credit add/use transactions do not affect revenue

### Transactions List Improvements
- Member names are now clickable links to member detail page
- Guest transactions display guest name when available

### Plans Page Subscriber Popup
- Subscriber count on plan cards is now clickable (when > 0)
- Opens modal showing list of all subscribers to that plan
- Each subscriber name is clickable link to their member detail page

### Membership Priority Fix
- Fixed check-in to use membership priority order:
  1. Monthly memberships (unlimited, preserves swim credits)
  2. Swim passes (limited swims)
  3. Single swims (one-time use)

### Auto-Charge System Overhaul
- **Billing date changed**: Auto-charge now runs on the 1st of every month (not X days from signup)
- **Admin management**: Added lightning bolt button on saved cards to manage auto-charge
- **Plan selection**: Can select monthly plans OR swim passes for auto-charge
- **Swim pass auto-recharge**: When a swim pass is depleted during check-in, system automatically charges and creates new pass
- **Uses account credit first**: Auto-charge now checks member's credit balance:
  - If credit ≥ plan price: uses credit only (no card charge)
  - If credit < plan price: uses all credit, charges remainder to card
  - Creates separate transactions for credit use and card charge

### Admin Endpoints Added
- `POST /api/members/{member_id}/saved-cards/{card_id}/auto-charge` — Enable auto-charge
- `DELETE /api/members/{member_id}/saved-cards/{card_id}/auto-charge` — Disable auto-charge

### Membership Deactivation with Credit Options
- Replaced simple confirm dialog with full modal
- Credit options when deactivating:
  - **No credit** — Just deactivate
  - **Full refund** — Add full plan price as account credit
  - **Prorated refund** — (Swim passes) Credit for unused swims only
  - **Custom amount** — Enter any dollar amount
- Shows usage info for swim passes (swims used/remaining)
- Note reminds staff that credit goes to account balance

### Frontend Changes
- `frontend/src/api/members.js` — Added enableCardAutoCharge(), disableCardAutoCharge()
- `frontend/src/api/plans.js` — Added getPlanSubscribers()
- `frontend/src/admin/pages/Members/MemberDetail.jsx` — Auto-charge management UI, deactivation credit modal
- `frontend/src/admin/pages/Plans/PlansList.jsx` — Clickable subscriber count with modal
- `frontend/src/admin/pages/Transactions/TransactionsList.jsx` — Clickable member names, guest name display

### Backend Changes
- `backend/app/models/transaction.py` — Added guest_name field
- `backend/app/routers/members.py` — Added auto-charge enable/disable endpoints
- `backend/app/routers/plans.py` — Added GET /{plan_id}/subscribers endpoint
- `backend/app/routers/transactions.py` — Return guest_name in list
- `backend/app/routers/guests.py` — Store guest_name in refund transaction
- `backend/app/services/auto_charge_service.py` — 1st of month billing, credit-first charging, swim pass auto-recharge
- `backend/app/services/checkin_service.py` — Membership priority, swim pass auto-recharge trigger
- `backend/app/services/report_service.py` — Revenue = payments - refunds

### Database Migration
- `l2m3n4o5p6q7_add_transaction_guest_name.py` — Adds guest_name to transactions table

---

## Kiosk View Plans & Auto-Reload (2026-03-18)

### View Plans Screen
- Added "View Plans" button on kiosk idle screen (next to "Search Account" and "Guest Visit")
- New ViewPlansScreen displays all available plans in read-only grid
- Shows plan name, type, price, swim count/duration
- Info message tells users how to purchase (e.g., "use your member account or visit as a guest")
- Message is admin-configurable via Settings > Kiosk Display > "View Plans Screen"

### Kiosk Auto-Reload (Version-Based)
- Kiosk automatically detects code changes and reloads when on idle screen
- Checks every 30 seconds (configurable) if JS bundle has changed
- Only reloads when new code is deployed — no constant refreshing
- Settings still auto-refresh every 30 seconds without reload (existing behavior)
- Configurable via Settings > Kiosk Display > Kiosk Hardware > "Auto-Reload Interval"
- Set to 0 to disable auto-reload completely

### How It Works
| Change Type | How Kiosk Picks It Up |
|-------------|----------------------|
| Settings changes (admin panel) | Auto-fetched every 30 seconds, no reload needed |
| Code changes (deploy new version) | Version check detects new bundle hash, triggers reload |

### Admin Settings Added
- `kiosk_plans_message` — Message shown on View Plans screen (textarea)
- `kiosk_reload_interval_seconds` — Auto-reload check interval, default 30, set to 0 to disable

### Files Added
- `frontend/src/kiosk/screens/ViewPlansScreen.jsx` — Read-only plans display screen

### Files Modified
- `frontend/src/kiosk/KioskApp.jsx` — Added ViewPlansScreen, version-based reload logic
- `frontend/src/kiosk/screens/IdleScreen.jsx` — Added "View Plans" button with Tag icon
- `frontend/src/admin/pages/Settings/Settings.jsx` — Added View Plans Screen and Auto-Reload settings

---

## Kiosk & Admin Fixes + Features (2026-06-16)

### Bug Fixes

1. **NFC card not saved during kiosk signup** — `kiosk_signup` endpoint received `rfid_uid` but never created a Card record. Fixed by calling `assign_card()` after member creation.
2. **Members list not alphabetical** — Sort was case-sensitive (uppercase before lowercase). Fixed with `func.lower()` on last_name, first_name.
3. **Member deletion failing with cards/PIN lockouts** — Permanent delete cascade was missing `cards` and `pin_lockouts` tables. Added cleanup for both FK references.
4. **Deactivate member navigated away** — Changed to stay on member detail page and close the confirmation dialog.
5. **Virtual keyboard blocking kiosk input** — Frontend build on LXC 201 was stale. Rebuilt from source.
6. **Admin "Add & Charge Card" button always disabled** — `useExistingCard` defaulted to `true` but radio toggle was hidden when no saved cards existed. Fixed with `effectiveUseExisting` logic.
7. **Duplicate transaction on card charge** — `chargeCard` created a transaction, then `createMembership` created another. Removed duplicate payment payload when card was already charged.
8. **USAePay "Transaction amount required" error** — $0 auth not supported. Changed to customer API for tokenization (no charge needed).

### New Features

9. **Virtual keyboard Next button** — Large "Next ▶" and "Done" buttons on the side of the on-screen keyboard and numpad. Next tabs to the next input field.
10. **Manual card entry on kiosk** — "Enter Card Manually" option on Add Card screen with card number, expiry (MM/YY), CVV fields. Uses `tokenize-full` endpoint with USAePay customer API.
11. **Delete saved card confirmation** — Popup dialog before removing a saved card on kiosk.
12. **Configurable home screen scale** — New `kiosk_ui_scale` setting (normal/large/xlarge) in Admin > Settings > Kiosk Hardware. Scales all icons, text, and buttons on the idle screen.
13. **Plan reactivation** — Inactive plans can be reactivated from the Plans page.
14. **Plan permanent deletion** — Plans with no members can be permanently deleted. Plans with existing memberships are blocked with an error message.
15. **Pro-rate and custom charge amounts** — When adding a membership with payment, admin can choose: Full price, Pro-rate for rest of month, or Custom amount. Works for all payment methods (cash, saved card, new card).
16. **Typeable DOB field** — Date of Birth changed from date picker to MM/DD/YYYY text input on kiosk signup, kiosk edit profile, and admin member form. Works with on-screen numpad. Auto-formats and calculates age as you type.
17. **Members list display format** — Names displayed as "Last, First" to match alphabetical sort order.

### Backend Changes
- `backend/app/routers/kiosk.py` — NFC card assignment on signup, added `kiosk_ui_scale` and `kiosk_reload_interval_seconds` to settings endpoint
- `backend/app/routers/members.py` — Card and PinLockout cleanup in permanent delete, `func.lower()` import
- `backend/app/routers/memberships.py` — `charge_amount` override support for pro-rate/custom pricing
- `backend/app/routers/plans.py` — Added reactivate and permanent delete endpoints
- `backend/app/schemas/kiosk.py` — Added `cvv` field to TokenizeFullCardRequest
- `backend/app/schemas/membership.py` — Added `charge_amount` field to PaymentInfo
- `backend/app/services/auto_charge_service.py` — `amount_override` parameter on `charge_saved_card_now()`
- `backend/app/services/member_service.py` — Case-insensitive member sort
- `backend/app/services/settings_service.py` — Added `kiosk_ui_scale` default
- `backend/app/payments/usaepay_adapter.py` — `generate_card_token()` via customer API for manual card tokenization

### Frontend Changes
- `frontend/src/kiosk/components/VirtualKeyboard.jsx` — Next/Done buttons on side panel
- `frontend/src/kiosk/components/NumPad.jsx` — Next/Done buttons at bottom
- `frontend/src/kiosk/components/KioskInput.jsx` — `onNext` handler, `data-kiosk-input` attribute for tab navigation
- `frontend/src/kiosk/screens/SignUpScreen.jsx` — Typeable MM/DD/YYYY DOB with numpad
- `frontend/src/kiosk/screens/EditProfileScreen.jsx` — Typeable MM/DD/YYYY DOB with numpad
- `frontend/src/kiosk/screens/AddCardScreen.jsx` — Full manual card entry with card number, expiry, CVV
- `frontend/src/kiosk/screens/SavedCardsScreen.jsx` — Delete confirmation popup
- `frontend/src/kiosk/screens/IdleScreen.jsx` — Configurable UI scale (normal/large/xlarge)
- `frontend/src/admin/pages/Members/MemberDetail.jsx` — Fixed charge flow, pro-rate/custom amounts, effectiveUseExisting, deactivate stays on page
- `frontend/src/admin/pages/Members/MemberForm.jsx` — Typeable MM/DD/YYYY DOB
- `frontend/src/admin/pages/Members/MembersList.jsx` — "Last, First" name display
- `frontend/src/admin/pages/Plans/PlansList.jsx` — Reactivate and permanent delete buttons
- `frontend/src/admin/pages/Settings/Settings.jsx` — Home Screen Size setting
- `frontend/src/api/kiosk.js` — `tokenizeCardFromFull` with CVV parameter
- `frontend/src/api/plans.js` — `reactivatePlan()`, `permanentlyDeletePlan()`

---

## Custom Membership Start Date & Billing Day (2026-06-17)

### Custom Start Date
- Admin can set a custom start date when adding a monthly membership (e.g. backdate to 5/25)
- `valid_from` and `valid_until` calculate from the start date, not today
- Example: 3-month plan starting 5/25 → valid_from=5/25, valid_until=8/25

### Per-User Billing Day Override
- New `billing_day` field on SavedCard (1-28) controls when auto-charge runs
- Auto-suggested from the membership start date when entered
- Membership expiry aligns with billing day so charge and renewal are in sync
- Default behavior unchanged: if no billing day set, charges on the 1st

### Backend Changes
- `MembershipCreate` schema: added `start_date` and `billing_day` fields with Pydantic validator
- `create_membership()`: accepts `start_date` and `billing_day`, calculates dates accordingly
- `enable_auto_charge()`: accepts and stores `billing_day` on SavedCard
- `charge_saved_card_now()`: passes `start_date` and `billing_day` through
- `_get_next_billing_date()`: new helper for billing day-aware date calculation
- Migration `m3n4o5p6q7r8`: adds `billing_day` column to `saved_cards` table

### Frontend Changes
- Add Membership modal: "Start Date" (MM/DD/YYYY) and "Billing Day" dropdown for monthly plans
- Auto-suggests billing day from start date
- `enableCardAutoCharge()` API: passes `billing_day` parameter

---

## System Audit Fixes (2026-06-18)

### Critical Fixes
1. **Billing day crash on short months** — Creating a date like Feb 30 would crash. Fixed by clamping to the actual last day of the target month using `calendar.monthrange()` in all date construction paths.
2. **Orphaned membership after charge failure** — If card charge succeeded but membership creation failed, member was charged with no plan. Fixed by wrapping charge + membership in try/catch with rollback. On failure, restores `next_charge_date` so it retries next run.
3. **Double-charge race condition** — Two simultaneous auto-charge runs could charge the same card twice. Fixed by advancing `next_charge_date` BEFORE charging (optimistic lock). If charge fails, restores the original date.
4. **Billing day validation** — Added Pydantic `field_validator` on `MembershipCreate.billing_day` to clamp to 1-28 at API entry point.

### High Fixes
5. **Swim pass auto-recharge silent failure** — If auto-recharge failed during check-in, no error was shown. Added try/catch with warning log so failures are tracked.
6. **Multiple active monthly memberships** — Nothing prevented buying 3 monthly plans at once. Now auto-deactivates the existing monthly membership before creating a new one.
7. **Unfreeze gives free days** — Unfreezing early kept the extended `valid_until`. Now subtracts unused freeze days from the expiry date.
8. **Saved card deletion orphans auto-charge** — Deleting a card with auto-charge enabled left orphaned references. Now disables auto-charge before deletion.
9. **Plan deactivation breaks auto-charge** — Deactivating a plan left auto-charge cards referencing it. Now disables auto-charge on all cards using the deactivated plan.
10. **Credit deduction not in transaction** — Auto-charge credit deduction could be lost on failure. Now wrapped in try/catch with full rollback.

### Files Modified
- `backend/app/services/auto_charge_service.py` — Double-charge prevention, try/catch for membership creation, monthrange safety
- `backend/app/services/membership_service.py` — Multiple monthly prevention, unfreeze day adjustment, monthrange safety
- `backend/app/services/checkin_service.py` — Auto-recharge try/catch
- `backend/app/schemas/membership.py` — billing_day validator
- `backend/app/routers/members.py` — Auto-charge cleanup on card deletion
- `backend/app/routers/plans.py` — Auto-charge cleanup on plan deactivation

---

## Per-Member Custom Pricing & Unlimited Memberships (2026-06-18)

### Per-Member Custom Pricing
- New `member_price_overrides` table maps member + plan → custom price
- Admin can set/delete custom prices from member detail page ("Custom Pricing" card)
- All payment flows use member-aware pricing:
  - Kiosk plans endpoint accepts `member_id`, returns custom prices
  - Cash, card, split, credit payments all resolve custom price
  - Auto-charge uses custom price via `pricing_service.get_member_price()`
  - Admin Add Membership dropdown shows custom price with "(custom)" label
  - Pro-rate and charge amount calculations use custom price
- Regular price shown as reference: "Regular: $25.00 → Custom: $15.00"

### Unlimited Membership
- New `is_unlimited` flag on Member model
- Admin toggle on member detail page (purple switch in Member Info)
- Unlimited members:
  - Always check in without needing a membership plan
  - Auto-checkin on card scan (same as monthly members)
  - Kiosk shows only "Check In" + "Add Money" buttons
  - No plans, no pricing, no credit balance visible
  - Cannot be cancelled by insufficient funds (admin-only control)
- Add Money flow:
  - Enter amount → adds to credit balance
  - Shows "$XX.XX was added to your account, thank you!" → auto-returns to idle
  - Transaction recorded for admin visibility
- Auto-charge skips unlimited members

### New Files
- `backend/app/models/member_price_override.py` — MemberPriceOverride model
- `backend/app/services/pricing_service.py` — get_member_price(), get_member_price_overrides()
- `frontend/src/kiosk/screens/AddMoneyScreen.jsx` — Kiosk add money screen for unlimited members
- Migration `n4o5p6q7r8s9`: adds `is_unlimited` to members, creates `member_price_overrides` table

### Backend Changes
- `backend/app/models/member.py` — Added `is_unlimited` field and `price_overrides` relationship
- `backend/app/models/__init__.py` — Registered MemberPriceOverride model
- `backend/app/schemas/kiosk.py` — Added `is_unlimited` to MemberStatus, new AddCreditKioskRequest
- `backend/app/schemas/member.py` — Added `is_unlimited` to MemberResponse
- `backend/app/routers/kiosk.py` — Plans endpoint accepts member_id for custom prices, new /add-credit endpoint, all payment endpoints use member-aware pricing
- `backend/app/routers/members.py` — New endpoints: toggle unlimited, CRUD price overrides
- `backend/app/services/auto_charge_service.py` — Uses custom pricing, skips unlimited members
- `backend/app/services/checkin_service.py` — Unlimited members always check in

### Frontend Changes
- `frontend/src/kiosk/KioskApp.jsx` — Registered AddMoneyScreen, auto-checkin for unlimited
- `frontend/src/kiosk/screens/MemberScreen.jsx` — Unlimited-specific UI (Check In + Add Money only)
- `frontend/src/kiosk/components/MemberCard.jsx` — hideBalance prop, unlimited status display
- `frontend/src/kiosk/screens/PaymentScreen.jsx` — Passes member_id when fetching plans
- `frontend/src/admin/pages/Members/MemberDetail.jsx` — Unlimited toggle, custom pricing card with add/delete, charge amounts use custom price
- `frontend/src/api/kiosk.js` — getPlans accepts memberId, new addCredit()
- `frontend/src/api/members.js` — toggleUnlimited(), getPriceOverrides(), setPriceOverride(), deletePriceOverride()

---

## Backup System Rebuild (2026-09-20)

Audit of production found the original backup feature unusable: disabled, archives written
inside the container (lost on rebuild), export hard-coded to an old table/column list (missing
`member_price_overrides`, `pending_terminal_payments`, schedules in manual export, and every
column added since Phase 9), restore was lossy **and non-atomic** (deleted all data, then
committed partial inserts), and the hourly job ignored `backup_schedule`/`backup_hour`.

### What changed
- **Schema-driven backups** — `create_backup_data()` walks `Base.metadata.sorted_tables`, so
  every table and column is always included; new models need no backup changes. Format v2.0,
  gzip-compressed, includes Alembic revision and per-table row counts. Archive is decoded and
  validated before it is stored.
- **Persistent storage** — `docker-compose.yml` bind-mounts `${BACKUP_DIR:-./backups}` to
  `/backups`. A local copy is always kept; S3/SFTP is an additional off-site copy. Atomic writes.
- **Transactional, lossless restore** — generic type coercion from column types, handles
  self-referencing FKs (`transactions.related_transaction_id`), restores legacy v1 exports
  (missing columns fall back to defaults). Any failure rolls back — existing data untouched.
  A `-pre-restore` safety backup is always taken first. Backup run history survives a restore.
- **Stored backups UI** — list (local + remote), download, and one-click restore; overdue
  warning banner; next-run time; import accepts `.json` and `.json.gz`.
- **Scheduling fixed** — `is_backup_due()` honours hourly/daily/weekly + hour, with catch-up
  when the last success is overdue. Times use the configured system timezone.
- **Failure alerts** — new `backup_failed` webhook event (+ Settings field) and email to active
  admins. `backup_last_*` keys are system-managed and can no longer be clobbered by a settings save.
- **On by default** — `backup_enabled` defaults to `"true"` for new installs.
- SFTP listing implemented; S3 listing paginated; filename validation blocks path traversal.
- Router is thin (logic in `services/backup_service.py`), Pydantic schemas in `schemas/backup.py`,
  activity log entries for `backup_run` and `system_restore`.

### Files
- `backend/app/services/backup_service.py` (rewritten), `backend/app/routers/backup.py` (rewritten)
- `backend/app/schemas/backup.py` (new), `backend/tests/test_backup.py` (new — 21 tests, suite now 59)
- `backend/app/main.py`, `services/settings_service.py`, `services/notification_service.py`
- `frontend/src/api/backup.js`, `frontend/src/admin/pages/Settings/Settings.jsx`
- `docker-compose.yml`, `.env.example`, `.gitignore`

### Still recommended (outside the app)
- Configure an off-site copy (S3/MinIO or SFTP) in Settings → Backup — local backups do not
  survive loss of the host.
- Add a Proxmox vzdump job for the LXC.

---

## Admin Fixes — Notes Review Batch 1 (2026-09-20)

- **Card data no longer travels in URLs (security).** Admin `charge-card`, `saved-cards/tokenize-full`
  and `saved-cards/tokenize-swipe` took card number / expiry / CVV / track data as query parameters,
  which nginx wrote to its access log. They now take validated JSON bodies
  (`AdminCardChargeRequest`, `AdminCardTokenizeRequest`, `AdminCardSwipeRequest` in `schemas/member.py`).
- **Admin "Add Payment Card" now requires CVV** and passes it to `generate_card_token()`.
- **Plan delete** — new `services/plan_service.get_plan_usage()` checks every table referencing a plan
  (memberships, transactions, guest visits, custom prices, auto-charge cards, pending terminal payments)
  and returns a clear "used by N … — deactivate instead" message instead of a 500.
- **Monthly memberships now actually expire** — `membership_service.expire_lapsed_memberships()` runs in
  the 07:00 job; `valid_until` is the last valid day. Expired webhook/email now fires once, not daily.
- **Kiosk never shows "Unlimited"** — unlimited members see a normal "Active" card with their plan (if any).
- Tests: `tests/test_admin_fixes.py` (suite now 64).

(Follow-up work delivered in "Billing Rework + Charge to Account" below.)

---

## Billing Rework + Charge to Account (2026-09-20)

Owner-requested changes (notes review batch 2). Single source of truth: `services/billing_service.py`.

### Billing model
- **Two billing modes** for monthly-type plans (incl. quarterly via `duration_months`):
  - `full` — full price; period runs N months from the start date; billing day = start date's day (max 28).
  - `prorate` — align to the billing day (default the 1st, per-member override supported). Partial first
    month by the day + remaining months in full, **one charge now**. $360 quarterly on 09/15 → $304.00,
    covers 09/15–11/30, next charge 12/01.
- `valid_until` is always the last valid day = `next_billing_date - 1`.
- **Kiosk** (mid-cycle purchase of a monthly-type plan): choose "Start today — full price" or
  "Choose my start date — pro-rated" (date picker, up to ~2 months ahead, live `POST /kiosk/quote`).
  All pay endpoints take `billing_mode` + `start_date`; the server computes the amount.
- **Admin Add Membership**: server-side quote (`GET /memberships/quote`), prorate/full/custom, and for a
  future start date with a saved card: **charge now or on the start date** (`charge_timing`). Charge on start
  date schedules a one-time auto-charge (`saved_cards.charge_once`); if it fails the membership does not start
  and `auto_charge_failed` fires (retries daily).
- A membership with a **future start date** cannot check in before that date and no longer deactivates the
  member's current membership.

### Bugs fixed along the way
- Quarterly plans were prorated as if the whole price covered one month ($192 for 3 months mid-month) and
  prorated purchases still got a full period from the purchase date.
- Auto-charge re-billed every month regardless of plan length (quarterly would be charged monthly);
  it now renews on `membership.next_billing_date`.
- Kiosk saved-card payments charged list price, ignoring applied credit, proration and custom member prices.
- Kiosk terminal and split payments ignored custom member prices; admin "record card" logged list price.

### Charge to account
- `plans.allow_charge_to_account` + `members.charge_to_account_enabled` (both required, both off by default),
  optional `members.charge_to_account_limit` (null = no limit). Admin: plan modal toggle, member detail switch + limit
  (`PUT /members/{id}/charge-to-account`).
- Kiosk "Put It On My Account" → `POST /kiosk/pay/account`: membership created normally, `credit_balance` goes
  negative (shown as a minus on the same balance line; on the kiosk only inside the member's account).
  Recorded as a `payment` transaction with method `credit`. Never auto-renews (auto-charge is card-only).
- Paying it off: kiosk "Add Money / Pay Balance" now available to every member (`/kiosk/add-credit`), or admin
  credit adjustment. The balance stays until paid — nothing is deducted automatically.
- Migration `o5p6q7r8s9t0`. Tests: `test_billing.py` (40), `test_billing_flows.py` (16) — suite 120.

### Known follow-ups
- Kiosk pay-off is the cash honor-system top-up; card top-up at the kiosk is not built yet.

---

## Plan Delete = Archive (2026-09-22)

Owner rule: only members **actively on a plan** block deleting it (deactivate their memberships and it goes
through); guest visits, past payments and ended memberships never block, and all history must stay trackable.
- `plans.deleted_at` (migration `p6q7r8s9t0u1`). `plan_service.delete_plan()` erases a plan nothing ever used;
  otherwise archives it: hidden from admin list, kiosk and dropdowns, cannot be edited/reactivated, but past
  memberships / transactions / guest visits keep their `plan_id`. Auto-charges onto it are switched off, custom
  prices and pending terminal payments for it are removed.

---

## Kiosk: Members Can Change Their PIN (2026-10-11)

- Manage My Account → Edit Profile → "Change PIN": new PIN + confirm (4 digits, masked). The current PIN
  was already verified to enter the account; `POST /kiosk/profile` accepts optional `new_pin` (validated
  against `pin_length`, must differ from the current PIN). Logged as `member.pin_changed` (no user id —
  done by the member). `KioskInput` now honours `type="password"`.
- Tests: `TestKioskPinChange` in `test_pin.py` (suite 125).

---

## Swipes Log (2026-10-11)

Every time someone presents themselves at the kiosk is recorded — not only successful check-ins — so
members who come without a plan can be found and fixed.
- `swipes` table (migration `q7r8s9t0u1v2`): member (nullable), card uid, source (`card` | `search`), outcome,
  linked check-in, time. Outcomes: `checked_in`, `no_action` (had a plan, never tapped check-in), `no_plan`,
  `expired`, `frozen`, `outside_hours`, `unknown_card`, `inactive_member`.
- Logged in `POST /kiosk/scan` (card), new `POST /kiosk/presence` (member opened their account from a name
  search), and `POST /kiosk/checkin` upgrades the swipe from the last 15 min to `checked_in` (or marks why it
  was refused). `services/swipe_service.py`.
- Admin: **Swipes** page under Check-ins (`GET /api/swipes`): same filters as Check-ins (name/card search,
  date range, time range, quick Today/Week/Month) plus Outcome; CSV export; row click opens the member.
- Dashboard tile "Came Without a Plan" = distinct members today with `no_plan`/`expired`/`frozen` swipes
  (`no_plan_swipes_today`). Swipes are kept indefinitely (owner decision); no alerts for now.
- Tests: `test_swipes.py` (suite 133).

---

## Kiosk Reliability: Keyboard, Timeouts, Error Reporting (2026-10-11)

Owner reported the on-screen keyboard occasionally stops responding (rest of screen fine; page refresh
fixes it) and that the email field had no "." key.
- **Keyboard** (`VirtualKeyboard.jsx`): uses touch events on touch devices (mouse on others) instead of both
  — the known cause of `react-simple-keyboard` getting stuck on touch screens; `disableCaretPositioning`; the
  field is the single source of truth. Main layer now has `@ . - _`; `type="email"` fields get an email layout
  with `@`, `.`, and a one-tap `.com` key. Keyboard and NumPad close themselves after 60s idle so a wedged
  one can never block the field. `KioskInput` scrolls the focused field above the keypad.
- **Request timeout**: every kiosk API call gives up after 15s and surfaces "Connection problem — please try
  again." through the existing `err.response.data.detail` path (`api/kiosk.js`).
- **Error reporting**: `KioskErrorBoundary` (apology screen, auto-restart in 6s), window `error` /
  `unhandledrejection` handlers, and hung-request reports all `POST /kiosk/client-error` (rate-limited,
  stored as `kiosk.client_error` activity-log entries). Admin: `GET /reports/kiosk-errors`; Dashboard shows a
  "Kiosk Problems (last 7 days)" card only when there are any.
- Tests: suite 134.

---

## Admin Add Membership: account credit first, any amount (2026-10-27)

Owner found the admin Add Membership modal only offered Cash / Card (Record Sale already had credit and
account). Now, when the member has credit, a purple "Use account credit ($X available)" box appears
with an amount field pre-filled to the maximum (min(balance, charge)); the admin can lower it. The rest
is collected by Cash, Card (saved / new-record / new-charge) or the new **Charge to account (pay later)**
option. If credit covers everything the payment-method row disappears and the button reads "Add & Use Credit".
- `PaymentInfo.credit_amount` (any method) and `payment_method` `"credit"` (credit must equal the price)
  / `"account"` (balance goes negative, note "Charged to account — balance after: $… (via admin)").
- Credit portion = `payment` transaction, method `credit`, linked via `related_transaction_id` to the
  cash/card/account transaction; standalone ("Paid with account credit (via admin)") when it covers all.
  Balance is only reduced after a card charge succeeds. Response gains `credit_used`.
- Card-on-file / new-card charges are for the remainder only; the new-card "charge" path records the
  credit part as a credit-only payment with `charge_amount` = credit (the card part is recorded by `/charge-card`).
- Scheduled future-start charges stay card-only (credit box hidden); kiosk unchanged (auto-applies credit).
- Verified in a real headless Chromium (Playwright, local SQLite stack): default/partial/account/covered
  states and two real submissions (credit-only, credit+cash with overpayment). Tests
  `tests/test_admin_membership_credit.py` (8). Suite 183. Also fixed "21th/22th/23th of each month" labels.

## Timezone audit + fixes (2026-10-27)

Owner asked to confirm every time in the system follows the timezone setting. Audit: containers pinned
`TZ=America/New_York`, setting `timezone=America/New_York`, APScheduler runs in Eastern (06:00 / 07:00 /
21:00 / hourly), DB timestamps naive UTC, all report/check-in/swipe/transaction filters convert local day →
UTC window. Fixed what did not:
- **Schedule overrides** were off by 4–5 h: browser sent UTC (`toISOString`), backend stored it and compared
  against naive local time. Now the admin sends the wall-clock string as typed and the backend normalizes any
  aware datetime to the configured zone (`time_service.to_local_naive`) on create/update. No overrides existed yet.
- **Transactions CSV export** (`/reports/export`) queried naive local days against UTC timestamps and printed
  UTC times — now a local-day → UTC window with local `YYYY-MM-DD HH:MM:SS`.
- **Plans page "Expires"** showed one day early (date-only string parsed as UTC midnight) → `formatPlainDate`
  (new in `TimezoneContext`). Rule: never pass `YYYY-MM-DD` strings through `formatDate()`.
- **Kiosk-errors window** starts at local midnight; **revenue/swims/export defaults** use the local today.
- **Auto-charge "today"** (`process_due_charges`, `enable_auto_charge`, preview) now comes from the setting via
  `app/services/time_service.py` (`local_tz/local_now/local_today/utc_bounds/to_local_naive`) instead of
  `date.today()` — changing the timezone setting no longer needs a container TZ change for these.
- Cosmetic: CSV filenames (check-ins, swipes, system backup) and backup times on Settings use the setting's zone.
- Tests: `tests/test_timezones.py` (6). Suite 175. Clock-freezing tests patch `auto_charge_service.local_today` too.

## Permanent member delete: swipes + price overrides (2026-10-30)
- `DELETE /api/members/{id}/permanent` 500'd (FK `swipes_member_id_fkey`) for any member who ever tapped at the kiosk — the routine predates the `swipes` and `member_price_overrides` tables. Seen in prod 2026-10-29 21:32 and 2026-10-30 08:55.
- Fix: swipes are detached (member_id and checkin_id set NULL — the tap stays in swipe history as an anonymous event), price overrides deleted, then the member. Tests: `test_permanent_delete_member_with_swipe_history`, `test_permanent_delete_requires_deactivation`.

## Kiosk guest cash crash fix (2026-10-28)
- Guest cash step: "Confirm Payment" was enabled with an empty amount (`NaN < price` is false). Sent `cash_tendered: "NaN"` → 422 → the screen rendered the error list object in a toast → React #31 crash → error-boundary reload. Happened 2026-10-27 17:04 and 2026-10-28 11:05; neither guest was recorded.
- Fixes: button disabled unless `parseFloat(amount) >= price`; `guestVisit` never sends a non-finite cash amount; kiosk axios interceptor flattens any non-string `detail` (FastAPI 422 lists) to text via `detailToText`, so no kiosk screen can crash on a validation error again.
- Admin client (`api/client.js`) still passes `detail` through untouched — same latent risk there.

## Item Sales page + guest phone on item sales (2026-10-27)

**Problem:** a guest buying a "Misc" (item plan) at the kiosk typed their phone number, but item sales
create no Guest Visit (by design — they are not swims) and the transaction had no phone column, so the
number was dropped. Three Misc sales (Oct 22–26) lost their phones; unrecoverable.

**Fix (owner's design):** a dedicated **Item Sales** admin page instead of mixing items into Guest Visits.
- `transactions.phone` (alembic `s9t0u1v2w3x4`) — set on every guest item sale (`/kiosk/guest`, `/guest/pay/card`, `/guest/pay/split`).
- `GET /api/item-sales` — one row per sale (split/credit+card parts grouped via `related_transaction_id`),
  members (phone from profile, link to member page) and guests (phone from the kiosk). Filters: `search`
  (name / phone with separators ignored / description), `buyer` member|guest, `plan_id`, `method`
  cash|card|credit|account|split, `start_date`/`end_date` (local days). Returns `summary` over the whole
  filtered set (count, amount, cash/card/credit/account). `GET /api/item-sales/plans` (incl. archived),
  `GET /api/item-sales/export` CSV with Date, Time, Buyer, Name, Phone, Item, Description, Amount, Payment, Recorded By.
- Frontend: sidebar "Item Sales" (`/admin/item-sales`), filters mirrored in the URL, summary tiles, debounced search.
- Item sales remain excluded from swims everywhere (no visit, no check-in). Owner declined a kiosk warning
  about using Misc for memberships.
- Tests: `tests/test_item_sales.py` +5 (phone kept, listing, filters, CSV, memberships/refunds excluded). Suite 169.

## Auto-charge never pays twice (2026-10-26)

Owner rule: if a member already holds a plan covering the charge date, auto-charge must not charge again. Account credit was already applied before the card; that is unchanged.

- `process_due_charges`: for monthly-type plans, `covering_membership(db, member_id, today)` (active, `valid_from <= today <= valid_until`, longest coverage first). If found: no charge, no membership, `next_charge_date` moves to `day_after_coverage()` (= `next_billing_date` or `valid_until + 1`, never earlier than tomorrow), `activity_log` entry `auto_charge.skipped` with a readable note, result counter `skipped`.
- `enable_auto_charge`: first charge date = day after the current coverage ends (was `next_billing_date` of the longest membership; same thing when that field is set, now also works when it is missing or stale).
- New `GET /members/{id}/saved-cards/{card_id}/auto-charge/preview?plan_id=` → `first_charge_date`, `covered_until`, `covering_plan_name`, `amount` (prorated quote), `credit_applied`, `card_amount`. The admin Enable Auto-Charge modal shows this box once a plan is picked.
- Not changed: which plan auto-renews (still the plan on the card), the kiosk auto-charge screen (shares the backend rule), swim-pass auto-recharge.

Tests: 3 new in `test_billing_flows.py` (suite 164).

## Monthly Report (2026-10-26)

Reports now has three tabs: Revenue, **Monthly**, Swims (the Swims page previously had no link to it).

**Monthly** (`/admin/reports/monthly`): pick a month + year, or a range of months ("Range of months" checkbox, "Whole year" shortcut), going back to the first month with data (`GET /api/reports/monthly/bounds`). Optional customer filter (search box, one or more members). Shows summary tiles, a month-by-month table (one column per month + Total), sales by plan, account balances as of today (who owes / who has credit), per-customer activity (net paid, sales, charged to account, swims, memberships started, balance now), memberships started and expired in the period, check-ins (only when customers are selected), and every transaction. Buttons: **CSV** (`GET /api/reports/monthly/export`: per-month summary block, then transactions, then check-ins) and **Print / PDF** (browser print; the sidebar/header/controls are `print:hidden`, Layout wraps them).

Rules: revenue is counted by payment date, not membership period. Payment method on the report is recovered from the stored row: `card` + `saved_card_id` → "Card on file"; `credit` with a "Charged to account" note → "Charged to account"; otherwise Cash / Card / Account credit. Old guest-visit transactions have no `guest_name`/`plan_id`, so the name is parsed from the `Guest visit: <name> - <plan>` note and they are listed under plan "Guest visit". Guests are not members, so a customer filter excludes guest visits. "Active at month end" is date-based on `valid_from`/`valid_until` + `is_active` (a membership deactivated later is not counted for past months). Balances are current balances, not reconstructed month-end balances. Max 60 months per request.

Member page: the Transactions card has a month dropdown (this month back to the join month) and a "Monthly report" link that opens the report preselected on that member (`?member=<id>&start=YYYY-MM`).

Code: `backend/app/services/monthly_report_service.py`, endpoints in `routers/reports.py`, `frontend/src/admin/pages/Reports/{MonthlyReport,ReportTabs}.jsx`, `api/reports.js`. Tests: `tests/test_monthly_report.py` (4; suite 161). Render smoke test used before deploy: esbuild-bundle the pages and `renderToString` them in node (loading state + `ReportBody` with fixture data).

## Hotfix: Guest screen crash (2026-10-18)

The item-plans change (f5f6262) replaced every `Number(selectedPlan.price)` in `GuestScreen.jsx` with `planPrice`, including the line defining `planPrice`, so the Guest screen threw "Cannot access 'planPrice' before initialization" on every render. The kiosk error boundary caught it (two `kiosk.client_error` reports, 2026-10-14 ~10:03 PM EDT, shown on the admin dashboard). Guest visits/items could not be sold from the kiosk between 2026-10-12 17:48 and 2026-10-18 11:23 EDT; no guest transactions were recorded in the 3 weeks before the break either. Fixed in c364868, deployed with pre-deploy dump `pooldb_2026-10-18_1123_pre-guestfix-deploy.sql.gz`.

## Item Plans: One-Time Sales (2026-10-12)

Owner sells things that are not memberships (snacks, towels, lessons...) and wanted them sold like plans.
- **Plan type `item`** (`plans.plan_type`, enum value added by migration `r8s9t0u1v2w3`). Fixed price, or
  **open amount** (`plans.open_amount`) where the buyer types the amount within optional
  `plans.min_amount` / `plans.max_amount`. Rules live in `services/item_sale_service.py`
  (`validate_item_plan_fields`, `resolve_item_amount`, `clean_description`, `sale_note`).
- **A sale creates nothing**: no membership, no swims, no check-in rights. `create_membership` refuses item
  plans. Only a `payment` transaction is written, `plan_id` = the item, `notes` = "what it is for" (required,
  ≤200 chars) followed by any payment detail. Revenue is lumped into the same totals as everything else.
- **Kiosk, members**: item plans show as cards with the other plans; selecting one opens `ItemDetailsScreen`
  (description + amount), then the normal payment screen with every method — cash, card, saved card, Tap to
  Pay, split, account credit, charge to account (same two-switch rule as other plans). The request fields
  `description` / `amount` ride on `BillingChoice` (all pay requests, `/quote`, pending terminal payments
  via `item_description` / `item_amount`). `routers/kiosk.py` now resolves every purchase into a `Purchase`
  (`amount`, `membership_kwargs`, `description`) whose `fulfill()` returns `None` for items.
- **Kiosk, guests**: guest flow lists single-swim plans **and** items; items get a description/amount step;
  cash, card and split all work. Item sales by guests are transactions with `guest_name` set — no
  `guest_visits` row, so they appear in Transactions, not the Guests page.
- **Admin**: Plans form has the "Item (one-time sale)" type with open-amount + min/max; Member Detail has a
  **Record Sale** button (`POST /members/{id}/sales`: cash, card on file, a new card typed in now
  (optionally saved), account credit, or charge to account). Item plans are excluded from Add Membership and auto-charge. Open-amount items can't have a
  custom member price (fixed-price items can).
- Tests: `tests/test_item_sales.py` (23) — suite 157.

---

## Last Updated: 2026-12-06 (Item Sales page; timezone fixes; admin membership credit)
