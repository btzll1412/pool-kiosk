import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Calendar, Check, Clock, Database, Download, Eye, EyeOff, HardDrive, Monitor, Play, RefreshCw, Save, Send, Server, Settings2, CreditCard, Bell, Upload, X } from "lucide-react";
import toast from "react-hot-toast";
import { getSettings, updateSettings, testWebhook, testPaymentConnection, testEmail, testSipCall, uploadKioskBackground, revealSetting } from "../../../api/settings";
import { exportSystem, importSystem, runBackupNow, getBackupStatus, listBackups, testBackupConnection, downloadBackup, restoreStoredBackup } from "../../../api/backup";
import Button from "../../../shared/Button";
import Card, { CardHeader } from "../../../shared/Card";
import ConfirmDialog from "../../../shared/ConfirmDialog";
import PageHeader from "../../../shared/PageHeader";
import { SkeletonLine } from "../../../shared/Skeleton";
import { useTimezone, formatDateTime, getTodayDate } from "../../../context/TimezoneContext";
import KioskSoundSection from "./KioskSoundSection";

const CATEGORIES = [
  { id: "general", label: "General", icon: Settings2 },
  { id: "kiosk", label: "Kiosk Display", icon: Monitor },
  { id: "payments", label: "Payments", icon: CreditCard },
  { id: "notifications", label: "Notifications", icon: Bell },
  { id: "backup", label: "Backup", icon: Database },
];

const BACKGROUND_COLORS = [
  { value: "#0284c7", label: "Ocean Blue" },
  { value: "#0891b2", label: "Cyan" },
  { value: "#0d9488", label: "Teal" },
  { value: "#059669", label: "Emerald" },
  { value: "#16a34a", label: "Green" },
  { value: "#65a30d", label: "Lime" },
  { value: "#ca8a04", label: "Yellow" },
  { value: "#ea580c", label: "Orange" },
  { value: "#dc2626", label: "Red" },
  { value: "#db2777", label: "Pink" },
  { value: "#9333ea", label: "Purple" },
  { value: "#4f46e5", label: "Indigo" },
  { value: "#1e293b", label: "Slate" },
  { value: "#171717", label: "Black" },
];

const settingGroups = [
  {
    title: "Kiosk Behavior",
    description: "Configure how the kiosk operates",
    category: "general",
    fields: [
      { key: "pool_name", label: "Pool Name", type: "text", helpText: "Displayed on the kiosk welcome screen" },
      { key: "currency_symbol", label: "Currency Symbol", type: "text" },
      {
        key: "timezone", label: "Timezone", type: "select",
        options: [
          { value: "America/New_York", label: "Eastern Time (ET)" },
          { value: "America/Chicago", label: "Central Time (CT)" },
          { value: "America/Denver", label: "Mountain Time (MT)" },
          { value: "America/Los_Angeles", label: "Pacific Time (PT)" },
          { value: "America/Anchorage", label: "Alaska Time (AKT)" },
          { value: "Pacific/Honolulu", label: "Hawaii Time (HST)" },
          { value: "America/Phoenix", label: "Arizona (no DST)" },
          { value: "America/Puerto_Rico", label: "Atlantic Time (AST)" },
          { value: "UTC", label: "UTC" },
          { value: "Europe/London", label: "London (GMT/BST)" },
          { value: "Europe/Paris", label: "Paris (CET)" },
          { value: "Europe/Berlin", label: "Berlin (CET)" },
          { value: "Asia/Tokyo", label: "Tokyo (JST)" },
          { value: "Asia/Shanghai", label: "Shanghai (CST)" },
          { value: "Australia/Sydney", label: "Sydney (AEST)" },
        ],
        helpText: "Timezone used for displaying dates and times"
      },
      {
        key: "checkin_count_mode", label: "Check-in Count Mode", type: "select",
        options: [
          { value: "each", label: "Each (count every swipe)" },
          { value: "unique", label: "Unique (count once per day)" },
        ],
      },
      { key: "family_max_guests", label: "Max Guests per Check-in", type: "number" },
      { key: "checkin_return_seconds", label: "Check-in Display Duration (seconds)", type: "number", helpText: "How long the success screen shows before returning to idle" },
    ],
  },
  {
    title: "Inactivity Timer",
    description: "Auto-return to idle screen settings",
    category: "general",
    fields: [
      { key: "inactivity_timeout_seconds", label: "Inactivity Timeout (seconds)", type: "number", helpText: 'Seconds before "Still Here?" appears' },
      { key: "inactivity_warning_seconds", label: "Warning Duration (seconds)", type: "number", helpText: "Countdown before forced return to idle" },
    ],
  },
  {
    title: "PIN & Security",
    description: "Member PIN configuration",
    category: "general",
    fields: [
      {
        key: "pin_length", label: "PIN Length", type: "select",
        options: [{ value: "4", label: "4 digits" }, { value: "6", label: "6 digits" }],
      },
      { key: "pin_max_attempts", label: "Max PIN Attempts", type: "number", helpText: "Failed attempts before lockout" },
    ],
  },
  {
    title: "Welcome Screen Text",
    description: "Customize the text displayed on the kiosk home screen",
    category: "kiosk",
    fields: [
      { key: "kiosk_welcome_title", label: "Welcome Title", type: "text", helpText: "Use {pool_name} to insert pool name" },
      { key: "kiosk_welcome_subtitle", label: "Subtitle", type: "text" },
      { key: "kiosk_card_instruction", label: "Card Reader Instruction", type: "text" },
      { key: "kiosk_help_text", label: "Help Text (bottom)", type: "text" },
    ],
  },
  {
    title: "Guest Visit Text",
    description: "Customize text shown on the guest check-in screen",
    category: "kiosk",
    fields: [
      { key: "guest_welcome_title", label: "Welcome Title", type: "text", helpText: "Default: Welcome, Guest!" },
      { key: "guest_welcome_subtitle", label: "Welcome Subtitle", type: "text", helpText: "Default: Enter your details to get started" },
      { key: "guest_instructions", label: "Additional Instructions", type: "textarea", helpText: "Custom instructions shown below the form (optional)" },
    ],
  },
  {
    title: "View Plans Screen",
    description: "Customize the read-only plans display screen",
    category: "kiosk",
    fields: [
      { key: "kiosk_plans_message", label: "Plans Info Message", type: "textarea", helpText: "Message shown on the View Plans screen telling users how to purchase. Default: To purchase a plan, please use your member account or visit as a guest." },
    ],
  },
  {
    title: "Cash Payment Message",
    description: "Customize the message shown after any cash payment (guest, member, or split)",
    category: "kiosk",
    fields: [
      { key: "cash_success_message", label: "Cash Success Message", type: "text", helpText: "Use {amount} for the payment amount (default: Place {amount} in the cash box.)" },
    ],
  },
  {
    title: "Overlay & Lock",
    description: "Display overlay messages or lock the kiosk",
    category: "kiosk",
    fields: [
      { key: "kiosk_locked", label: "Lock Kiosk", type: "toggle", helpText: "When enabled, kiosk shows locked message and disables all interactions" },
      { key: "kiosk_lock_message", label: "Lock Message", type: "text", helpText: "Message shown when kiosk is locked" },
      { key: "kiosk_overlay_enabled", label: "Show Overlay", type: "toggle", helpText: "Display a custom message overlay on the home screen" },
      { key: "kiosk_overlay_text", label: "Overlay Text", type: "textarea", helpText: "Special announcement or notice to display" },
    ],
  },
  {
    title: "Kiosk Sound",
    description: "Sounds the kiosk plays for card swipes, check-ins, payments and errors",
    category: "kiosk",
    fields: [
      { key: "kiosk_sound_enabled", label: "Kiosk Sounds On", type: "toggle", helpText: "Master switch for every kiosk sound" },
      { key: "kiosk_sound_volume", label: "Volume (0-100)", type: "number", helpText: "Volume of the recordings on the kiosk. The Windows volume on the kiosk PC also applies." },
      { key: "kiosk_sound_quiet_start", label: "Quiet Hours Start", type: "time", helpText: "No sounds from this time. Leave empty for no quiet hours." },
      { key: "kiosk_sound_quiet_end", label: "Quiet Hours End", type: "time", helpText: "Sounds resume at this time. Overnight ranges like 22:00 to 07:00 work." },
    ],
  },
  {
    title: "Kiosk Add Money",
    description: "Limits for members adding money to their own account at the kiosk",
    category: "kiosk",
    fields: [
      { key: "kiosk_topup_max", label: "Maximum per Add Money ($)", type: "number", helpText: "Largest amount a member can add in one go at the kiosk (cash or card). Default: 500" },
      { key: "kiosk_topup_limit_message", label: "Over-Limit Message", type: "textarea", helpText: "Shown when someone tries to add more than the maximum. {limit} is replaced with the amount, e.g. $500.00" },
    ],
  },
  {
    title: "Kiosk Hardware",
    description: "Hardware and exit settings",
    category: "kiosk",
    fields: [
      { key: "staff_exit_pin", label: "Staff Exit PIN", type: "password", helpText: "PIN to exit kiosk mode (tap bottom-left corner 5 times to access)" },
      { key: "kiosk_reload_interval_seconds", label: "Auto-Reload Interval (seconds)", type: "number", helpText: "Full page reload while on idle screen to pick up updates. Default: 30. Set to 0 to disable." },
      {
        key: "kiosk_ui_scale", label: "Home Screen Size", type: "select", helpText: "Scale of icons and text on the kiosk home screen",
        options: [
          { value: "normal", label: "Normal" },
          { value: "large", label: "Large" },
          { value: "xlarge", label: "Extra Large" },
        ],
      },
    ],
  },
  {
    title: "Background",
    description: "Customize the kiosk background appearance",
    category: "kiosk",
    fields: [
      {
        key: "kiosk_bg_type", label: "Background Type", type: "select",
        options: [
          { value: "gradient", label: "Default Gradient" },
          { value: "color", label: "Solid Color" },
          { value: "image", label: "Custom Image" },
        ],
      },
      { key: "kiosk_bg_color", label: "Background Color", type: "color" },
      { key: "kiosk_bg_image", label: "Background Image", type: "image" },
      {
        key: "kiosk_bg_image_mode", label: "Image Display Mode", type: "select",
        options: [
          { value: "cover", label: "Cover (full screen)" },
          { value: "tile", label: "Tile (repeat pattern)" },
        ],
      },
    ],
  },
  {
    title: "Cards & Fees",
    description: "RFID card fee configuration",
    category: "payments",
    fields: [
      { key: "first_card_fee", label: "First Card Fee ($)", type: "number" },
      { key: "replacement_card_fee", label: "Replacement Card Fee ($)", type: "number" },
    ],
  },
  {
    title: "Features",
    description: "Enable or disable features",
    category: "payments",
    fields: [
      { key: "guest_visit_enabled", label: "Guest Visits", type: "toggle", helpText: "Allow walk-in guests without accounts" },
      { key: "split_payment_enabled", label: "Split Payments", type: "toggle", helpText: "Allow splitting between cash and card" },
      { key: "auto_charge_enabled", label: "Auto-Charge / Recurring", type: "toggle", helpText: "Allow members to set up recurring billing" },
    ],
  },
  {
    title: "Payment Processor",
    description: "Select and configure the payment processor",
    category: "payments",
    fields: [
      {
        key: "payment_processor", label: "Active Processor", type: "select",
        options: [
          { value: "stub", label: "Stub (Development)" },
          { value: "stripe", label: "Stripe" },
          { value: "square", label: "Square" },
          { value: "sola", label: "Sola" },
          { value: "hitech", label: "HiTech Merchants" },
          { value: "usaepay", label: "USAePay" },
        ],
      },
    ],
  },
  {
    title: "Stripe Configuration",
    description: "Stripe API credentials",
    category: "payments",
    showWhen: (s) => s.payment_processor === "stripe",
    testAction: "stripe",
    fields: [
      { key: "stripe_api_key", label: "Publishable Key", type: "password" },
      { key: "stripe_secret_key", label: "Secret Key", type: "password" },
      { key: "stripe_webhook_secret", label: "Webhook Secret", type: "password", helpText: "For verifying Stripe webhook events" },
    ],
  },
  {
    title: "Square Configuration",
    description: "Square API credentials",
    category: "payments",
    showWhen: (s) => s.payment_processor === "square",
    testAction: "square",
    fields: [
      { key: "square_access_token", label: "Access Token", type: "password" },
      { key: "square_location_id", label: "Location ID", type: "text" },
      {
        key: "square_environment", label: "Environment", type: "select",
        options: [{ value: "sandbox", label: "Sandbox" }, { value: "production", label: "Production" }],
      },
    ],
  },
  {
    title: "Sola Configuration",
    description: "Sola API credentials",
    category: "payments",
    showWhen: (s) => s.payment_processor === "sola",
    testAction: "sola",
    fields: [
      { key: "sola_api_key", label: "API Key", type: "password" },
      { key: "sola_api_secret", label: "API Secret", type: "password" },
      { key: "sola_merchant_id", label: "Merchant ID", type: "text" },
      {
        key: "sola_environment", label: "Environment", type: "select",
        options: [{ value: "sandbox", label: "Sandbox" }, { value: "production", label: "Production" }],
      },
    ],
  },
  {
    title: "HiTech Merchants Configuration",
    description: "HiTech Merchants (Converge) API credentials",
    category: "payments",
    showWhen: (s) => s.payment_processor === "hitech",
    testAction: "hitech",
    fields: [
      { key: "hitech_merchant_id", label: "Merchant ID", type: "text", helpText: "Converge account ID" },
      { key: "hitech_user_id", label: "User ID", type: "text", helpText: "Converge user ID with API access" },
      { key: "hitech_pin", label: "PIN", type: "password", helpText: "64-character terminal identifier" },
      {
        key: "hitech_environment", label: "Environment", type: "select",
        options: [{ value: "sandbox", label: "Sandbox" }, { value: "production", label: "Production" }],
      },
    ],
  },
  {
    title: "USAePay Configuration",
    description: "USAePay API credentials",
    category: "payments",
    showWhen: (s) => s.payment_processor === "usaepay",
    testAction: "usaepay",
    fields: [
      { key: "usaepay_api_key", label: "API Key", type: "password" },
      { key: "usaepay_api_pin", label: "API PIN", type: "password" },
      { key: "usaepay_device_key", label: "Terminal Device Key", type: "text", helpText: "Device key for Castles MP200 terminal (optional, for card-present transactions)" },
      {
        key: "usaepay_environment", label: "Environment", type: "select",
        options: [{ value: "sandbox", label: "Sandbox" }, { value: "production", label: "Production" }],
      },
    ],
  },
  {
    title: "Email (SMTP)",
    description: "Configure outbound email for receipts and notifications",
    category: "notifications",
    testAction: "email",
    fields: [
      { key: "email_smtp_host", label: "SMTP Host", type: "text", helpText: "e.g. smtp.gmail.com" },
      { key: "email_smtp_port", label: "SMTP Port", type: "number" },
      { key: "email_smtp_username", label: "Username", type: "text" },
      { key: "email_smtp_password", label: "Password", type: "password" },
      { key: "email_from_address", label: "From Address", type: "text", helpText: "e.g. pool@example.com" },
      { key: "email_from_name", label: "From Name", type: "text" },
      { key: "email_tls_enabled", label: "TLS Enabled", type: "toggle" },
    ],
  },
  {
    title: "SIP / Phone System",
    description: "FusionPBX integration for staff phone calls",
    category: "notifications",
    testAction: "sip",
    fields: [
      { key: "sip_enabled", label: "SIP Enabled", type: "toggle", helpText: "Enable outbound calls for change notifications" },
      { key: "sip_fusionpbx_api_url", label: "FusionPBX API URL", type: "text", helpText: "e.g. https://pbx.example.com/api" },
      { key: "sip_fusionpbx_api_key", label: "FusionPBX API Key", type: "password" },
      { key: "sip_server", label: "SIP Server", type: "text" },
      { key: "sip_port", label: "SIP Port", type: "number" },
      { key: "sip_username", label: "SIP Username", type: "text" },
      { key: "sip_password", label: "SIP Password", type: "password" },
      { key: "sip_caller_id", label: "Caller ID", type: "text" },
      { key: "sip_change_needed_number", label: "Change Needed Phone #", type: "text", helpText: "Staff number to call when change is needed" },
    ],
  },
  {
    title: "Notifications & Webhooks",
    description: "Configure webhook URLs for event notifications (e.g. Home Assistant)",
    category: "notifications",
    fields: [
      { key: "webhook_change_needed", label: "Change Needed", type: "webhook", eventType: "change_needed", helpText: "Fired when a member needs change from a cash payment" },
      { key: "webhook_checkin", label: "Check-in", type: "webhook", eventType: "checkin", helpText: "Fired on every member check-in" },
      { key: "webhook_membership_expiring", label: "Membership Expiring", type: "webhook", eventType: "membership_expiring", helpText: "Fired when a membership is expiring soon (daily check at 07:00)" },
      { key: "webhook_membership_expired", label: "Membership Expired", type: "webhook", eventType: "membership_expired", helpText: "Fired when a membership has expired (daily check at 07:00)" },
      { key: "webhook_low_balance", label: "Low Balance", type: "webhook", eventType: "low_balance", helpText: "Fired when a member's credit balance drops below threshold" },
      { key: "webhook_auto_charge_success", label: "Auto-Charge Success", type: "webhook", eventType: "auto_charge_success", helpText: "Fired after a successful recurring charge" },
      { key: "webhook_auto_charge_failed", label: "Auto-Charge Failed", type: "webhook", eventType: "auto_charge_failed", helpText: "Fired when a recurring charge fails" },
      { key: "webhook_daily_summary", label: "Daily Summary", type: "webhook", eventType: "daily_summary", helpText: "Fired daily at 21:00 with the day's stats" },
      { key: "webhook_backup_failed", label: "Backup Failed", type: "webhook", eventType: "backup_failed", helpText: "Fired when an automatic or manual backup fails" },
      { key: "low_balance_threshold", label: "Low Balance Threshold ($)", type: "number", helpText: "Balance below this triggers the low_balance webhook" },
      { key: "membership_expiry_warning_days", label: "Expiry Warning Days", type: "number", helpText: "Days before expiry to fire membership_expiring webhook" },
    ],
  },
];

export default function Settings() {
  const timezone = useTimezone();
  const [settings, setSettings] = useState({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [activeCategory, setActiveCategory] = useState("general");

  useEffect(() => {
    getSettings()
      .then(setSettings)
      .catch((err) => toast.error(err.response?.data?.detail || "Failed to load settings"))
      .finally(() => setLoading(false));
  }, []);

  const handleChange = (key, value) => {
    setSettings((s) => ({ ...s, [key]: value }));
    setDirty(true);
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const updated = await updateSettings(settings);
      setSettings(updated);
      setDirty(false);
      toast.success("Settings saved successfully");
    } catch (err) {
      toast.error(err.response?.data?.detail || "Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="mx-auto max-w-3xl">
        <PageHeader title="Settings" description="Configure system behavior and features" />
        <div className="space-y-6">
          {[1, 2, 3].map((i) => (
            <Card key={i}>
              <SkeletonLine width="w-32" height="h-5" className="mb-4" />
              <div className="space-y-4">
                <SkeletonLine width="w-full" height="h-10" />
                <SkeletonLine width="w-full" height="h-10" />
                <SkeletonLine width="w-3/4" height="h-10" />
              </div>
            </Card>
          ))}
        </div>
      </div>
    );
  }

  const filteredGroups = settingGroups.filter(
    (g) => g.category === activeCategory && (!g.showWhen || g.showWhen(settings))
  );

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        title="Settings"
        description="Configure system behavior and features"
        actions={
          <Button icon={Save} onClick={handleSave} loading={saving} disabled={!dirty}>
            Save Changes
          </Button>
        }
      />

      {/* Category Tabs */}
      <div className="mb-6 flex gap-2 border-b border-gray-200 dark:border-gray-700">
        {CATEGORIES.map((cat) => {
          const Icon = cat.icon;
          const isActive = activeCategory === cat.id;
          return (
            <button
              key={cat.id}
              type="button"
              onClick={() => setActiveCategory(cat.id)}
              className={`inline-flex items-center gap-2 border-b-2 px-4 py-3 text-sm font-medium transition-colors ${
                isActive
                  ? "border-brand-600 text-brand-600"
                  : "border-transparent text-gray-500 hover:border-gray-300 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200"
              }`}
            >
              <Icon className="h-4 w-4" />
              {cat.label}
            </button>
          );
        })}
      </div>

      <div className="space-y-6">
        {activeCategory === "backup" ? (
          <>
            <AutomaticBackupSection settings={settings} onSettingsChange={handleChange} />
            <BackupRestoreSection />
          </>
        ) : (
          <>
          {filteredGroups.map((group) => (
            <Card key={group.title}>
              <CardHeader
                title={group.title}
                description={group.description}
                action={group.testAction && <TestConnectionButton action={group.testAction} settings={settings} />}
              />
              <div className="space-y-5">
                {group.fields.map((field) => (
                  <SettingField
                    key={field.key}
                    field={field}
                    value={settings[field.key] ?? ""}
                    onChange={(val) => handleChange(field.key, val)}
                  />
                ))}
              </div>
            </Card>
          ))}
          {activeCategory === "kiosk" && (
            <KioskSoundSection
              onServerChange={(key, value) => setSettings((s) => ({ ...s, [key]: value }))}
            />
          )}
          </>
        )}
      </div>

      {/* Sticky save bar */}
      {dirty && (
        <div className="fixed bottom-0 left-0 right-0 border-t border-gray-200 bg-white/95 backdrop-blur-sm px-4 py-3 shadow-lg lg:left-64 dark:border-gray-700 dark:bg-gray-900/95">
          <div className="mx-auto flex max-w-3xl items-center justify-between">
            <p className="text-sm text-gray-600 dark:text-gray-400">You have unsaved changes</p>
            <Button icon={Save} onClick={handleSave} loading={saving}>
              Save Changes
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function TestConnectionButton({ action, settings }) {
  const [testing, setTesting] = useState(false);

  const handleTest = async () => {
    setTesting(true);
    try {
      let result;
      if (action === "email") {
        result = await testEmail();
      } else if (action === "sip") {
        result = await testSipCall();
      } else {
        result = await testPaymentConnection(action);
      }
      if (result.success) {
        toast.success(result.message);
      } else {
        toast.error(result.message);
      }
    } catch (err) {
      toast.error(err.response?.data?.detail || "Connection test failed");
    } finally {
      setTesting(false);
    }
  };

  return (
    <button
      type="button"
      onClick={handleTest}
      disabled={testing}
      className="inline-flex items-center gap-1.5 rounded-lg bg-gray-100 px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-200 disabled:opacity-50 disabled:cursor-not-allowed transition-colors dark:bg-gray-700 dark:text-gray-300 dark:hover:bg-gray-600"
    >
      <Send className="h-3.5 w-3.5" />
      {testing ? "Testing..." : "Test Connection"}
    </button>
  );
}

function SettingField({ field, value, onChange, settings }) {
  const [testing, setTesting] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [revealedValue, setRevealedValue] = useState(null);
  const [revealing, setRevealing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const imageInputRef = useRef(null);

  if (field.type === "toggle") {
    const isOn = value === "true";
    return (
      <div className="flex items-center justify-between">
        <div>
          <p className="text-sm font-medium text-gray-700 dark:text-gray-300">{field.label}</p>
          {field.helpText && <p className="text-xs text-gray-500 dark:text-gray-400">{field.helpText}</p>}
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={isOn}
          onClick={() => onChange(isOn ? "false" : "true")}
          className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out ${
            isOn ? "bg-brand-600" : "bg-gray-200 dark:bg-gray-600"
          }`}
        >
          <span
            className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
              isOn ? "translate-x-5" : "translate-x-0"
            }`}
          />
        </button>
      </div>
    );
  }

  if (field.type === "select") {
    return (
      <div>
        <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
          {field.label}
        </label>
        <select
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100 dark:ring-gray-600"
        >
          {field.options.map((opt) => (
            <option key={opt.value} value={opt.value}>{opt.label}</option>
          ))}
        </select>
        {field.helpText && <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">{field.helpText}</p>}
      </div>
    );
  }

  if (field.type === "webhook") {
    const handleTest = async () => {
      if (!value) { toast.error("Enter a webhook URL first"); return; }
      setTesting(true);
      try {
        const result = await testWebhook(field.eventType);
        if (result.success) { toast.success(result.message); }
        else { toast.error(result.message); }
      } catch (err) {
        toast.error(err.response?.data?.detail || "Failed to send test webhook");
      } finally { setTesting(false); }
    };

    return (
      <div>
        <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">{field.label}</label>
        <div className="flex gap-2">
          <input
            type="url"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder="https://..."
            className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100 dark:ring-gray-600"
          />
          <button
            type="button"
            onClick={handleTest}
            disabled={testing || !value}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-gray-100 px-3 py-2.5 text-sm font-medium text-gray-700 hover:bg-gray-200 disabled:opacity-50 disabled:cursor-not-allowed transition-colors dark:bg-gray-700 dark:text-gray-300 dark:hover:bg-gray-600"
          >
            <Send className="h-4 w-4" />
            {testing ? "Sending..." : "Test"}
          </button>
        </div>
        {field.helpText && <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">{field.helpText}</p>}
      </div>
    );
  }

  if (field.type === "password") {
    const isMasked = value === "••••••••";
    const displayValue = showPassword && revealedValue !== null ? revealedValue : value;

    const handleReveal = async () => {
      if (showPassword) {
        // Hide the password
        setShowPassword(false);
        return;
      }
      // If value is masked, fetch the real value
      if (isMasked && revealedValue === null) {
        setRevealing(true);
        try {
          const result = await revealSetting(field.key);
          setRevealedValue(result.value);
          setShowPassword(true);
        } catch (err) {
          toast.error("Failed to reveal value");
        } finally {
          setRevealing(false);
        }
      } else {
        setShowPassword(true);
      }
    };

    return (
      <div>
        <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">{field.label}</label>
        <div className="relative">
          <input
            type={showPassword ? "text" : "password"}
            value={displayValue}
            onChange={(e) => { onChange(e.target.value); setRevealedValue(null); }}
            className="block w-full rounded-lg border-0 px-3.5 py-2.5 pr-10 text-sm shadow-sm ring-1 ring-inset ring-gray-300 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100 dark:ring-gray-600"
          />
          <button
            type="button"
            onClick={handleReveal}
            disabled={revealing}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 disabled:opacity-50"
          >
            {revealing ? (
              <span className="h-4 w-4 block animate-spin rounded-full border-2 border-gray-400 border-t-transparent" />
            ) : showPassword ? (
              <EyeOff className="h-4 w-4" />
            ) : (
              <Eye className="h-4 w-4" />
            )}
          </button>
        </div>
        {field.helpText && <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">{field.helpText}</p>}
      </div>
    );
  }

  if (field.type === "textarea") {
    return (
      <div>
        <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">{field.label}</label>
        <textarea
          value={value}
          onChange={(e) => onChange(e.target.value)}
          rows={3}
          className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100 dark:ring-gray-600"
        />
        {field.helpText && <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">{field.helpText}</p>}
      </div>
    );
  }

  if (field.type === "color") {
    return (
      <div>
        <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">{field.label}</label>
        <div className="flex flex-wrap gap-2">
          {BACKGROUND_COLORS.map((color) => (
            <button
              key={color.value}
              type="button"
              onClick={() => onChange(color.value)}
              title={color.label}
              className={`h-10 w-10 rounded-lg transition-all ${value === color.value ? "ring-2 ring-brand-600 ring-offset-2" : "ring-1 ring-gray-200 hover:scale-110"}`}
              style={{ backgroundColor: color.value }}
            />
          ))}
        </div>
        {field.helpText && <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">{field.helpText}</p>}
      </div>
    );
  }

  if (field.type === "image") {
    const handleUpload = async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      setUploading(true);
      try {
        const result = await uploadKioskBackground(file);
        onChange(result.url);
        toast.success("Background image uploaded");
      } catch (err) {
        toast.error(err.response?.data?.detail || "Upload failed");
      } finally {
        setUploading(false);
      }
    };

    return (
      <div>
        <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">{field.label}</label>
        <div className="flex items-center gap-4">
          {value && (
            <div className="relative h-20 w-32 overflow-hidden rounded-lg ring-1 ring-gray-200">
              <img src={value} alt="Background" className="h-full w-full object-cover" />
            </div>
          )}
          <div className="flex flex-col gap-2">
            <input
              ref={imageInputRef}
              type="file"
              accept="image/*"
              onChange={handleUpload}
              className="hidden"
            />
            <Button
              variant="secondary"
              size="sm"
              icon={Upload}
              onClick={() => imageInputRef.current?.click()}
              loading={uploading}
            >
              {uploading ? "Uploading..." : "Upload Image"}
            </Button>
            {value && (
              <button
                type="button"
                onClick={() => onChange("")}
                className="text-xs text-red-600 hover:text-red-700"
              >
                Remove Image
              </button>
            )}
          </div>
        </div>
        {field.helpText && <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">{field.helpText}</p>}
      </div>
    );
  }

  return (
    <div>
      <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">{field.label}</label>
      <input
        type={field.type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100 dark:ring-gray-600"
      />
      {field.helpText && <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">{field.helpText}</p>}
    </div>
  );
}

function AutomaticBackupSection({ settings, onSettingsChange }) {
  const timezone = useTimezone();
  const [status, setStatus] = useState(null);
  const [backups, setBackups] = useState([]);
  const [loading, setLoading] = useState(true);
  const [testing, setTesting] = useState(false);
  const [runningBackup, setRunningBackup] = useState(false);
  const [downloading, setDownloading] = useState(null);
  const [restoreTarget, setRestoreTarget] = useState(null);
  const [restoring, setRestoring] = useState(false);

  useEffect(() => {
    loadStatus();
  }, []);

  const handleDownload = async (filename) => {
    setDownloading(filename);
    try {
      const blob = await downloadBackup(filename);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch (err) {
      toast.error("Download failed");
    } finally {
      setDownloading(null);
    }
  };

  const handleRestore = async () => {
    if (!restoreTarget) return;
    setRestoring(true);
    try {
      const result = await restoreStoredBackup(restoreTarget);
      toast.success(`System restored: ${result.stats.members} members, ${result.stats.transactions} transactions`);
      setRestoreTarget(null);
      setTimeout(() => window.location.reload(), 1500);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Restore failed");
    } finally {
      setRestoring(false);
    }
  };

  const loadStatus = async () => {
    try {
      const [statusData, backupsData] = await Promise.all([
        getBackupStatus(),
        listBackups().catch(() => ({ backups: [] })),
      ]);
      setStatus(statusData);
      setBackups(backupsData.backups || []);
    } catch (err) {
      console.error("Failed to load backup status", err);
    } finally {
      setLoading(false);
    }
  };

  const handleTestConnection = async () => {
    setTesting(true);
    try {
      const result = await testBackupConnection();
      if (result.success) {
        toast.success(result.message);
      } else {
        toast.error(result.message);
      }
    } catch (err) {
      toast.error(err.response?.data?.detail || "Connection test failed");
    } finally {
      setTesting(false);
    }
  };

  const handleRunBackup = async () => {
    setRunningBackup(true);
    try {
      const result = await runBackupNow();
      toast.success(`Backup completed: ${result.filename}`);
      loadStatus();
    } catch (err) {
      toast.error(err.response?.data?.detail || "Backup failed");
    } finally {
      setRunningBackup(false);
    }
  };

  const remoteType = settings.backup_remote_type || "local";

  return (
    <Card>
      <CardHeader
        title="Automatic Backups"
        description="Scheduled backups are always kept on this server, and optionally copied to remote storage"
      />
      <div className="space-y-6">
        {status?.stale && (
          <div className="rounded-lg border border-red-200 bg-red-50 p-4 dark:border-red-900 dark:bg-red-950">
            <div className="flex gap-3">
              <AlertTriangle className="h-5 w-5 shrink-0 text-red-600 dark:text-red-400" />
              <p className="text-sm text-red-700 dark:text-red-300">
                <strong>Backups are overdue.</strong> No successful backup has completed recently — check the
                status below and run a backup now.
              </p>
            </div>
          </div>
        )}
        {/* Enable/Disable */}
        <div className="flex items-center justify-between">
          <div>
            <label className="text-sm font-medium text-gray-700 dark:text-gray-300">
              Enable Automatic Backups
            </label>
            <p className="text-xs text-gray-500 dark:text-gray-400">
              Automatically backup system data on a schedule
            </p>
          </div>
          <button
            type="button"
            onClick={() => onSettingsChange("backup_enabled", settings.backup_enabled === "true" ? "false" : "true")}
            className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-brand-500 focus:ring-offset-2 ${
              settings.backup_enabled === "true" ? "bg-brand-600" : "bg-gray-200 dark:bg-gray-700"
            }`}
          >
            <span
              className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                settings.backup_enabled === "true" ? "translate-x-5" : "translate-x-0"
              }`}
            />
          </button>
        </div>

        {/* Schedule */}
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
              Schedule
            </label>
            <select
              value={settings.backup_schedule || "daily"}
              onChange={(e) => onSettingsChange("backup_schedule", e.target.value)}
              className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
            >
              <option value="hourly">Hourly</option>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly (Sunday)</option>
            </select>
          </div>
          <div>
            <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
              Time (Hour)
            </label>
            <select
              value={settings.backup_hour || "2"}
              onChange={(e) => onSettingsChange("backup_hour", e.target.value)}
              className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
            >
              {[...Array(24)].map((_, h) => (
                <option key={h} value={h}>
                  {h === 0 ? "12:00 AM" : h < 12 ? `${h}:00 AM` : h === 12 ? "12:00 PM" : `${h - 12}:00 PM`}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Retention */}
        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
            Keep Last N Backups
          </label>
          <select
            value={settings.backup_retention_count || "7"}
            onChange={(e) => onSettingsChange("backup_retention_count", e.target.value)}
            className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100 sm:max-w-xs"
          >
            <option value="3">3 backups</option>
            <option value="7">7 backups</option>
            <option value="14">14 backups</option>
            <option value="30">30 backups</option>
            <option value="60">60 backups</option>
            <option value="90">90 backups</option>
          </select>
          <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
            Older backups will be automatically deleted
          </p>
        </div>

        {/* Storage Type */}
        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
            Off-Site Copy
          </label>
          <p className="mb-2 text-xs text-gray-500 dark:text-gray-400">
            A remote copy protects your data if this server is lost
          </p>
          <div className="grid gap-2 sm:grid-cols-3">
            {[
              { value: "local", label: "Local Only", icon: HardDrive },
              { value: "s3", label: "S3 / MinIO", icon: Server },
              { value: "sftp", label: "SFTP Server", icon: Server },
            ].map((opt) => (
              <button
                key={opt.value}
                type="button"
                onClick={() => onSettingsChange("backup_remote_type", opt.value)}
                className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-sm font-medium transition-colors ${
                  remoteType === opt.value
                    ? "border-brand-500 bg-brand-50 text-brand-700 dark:bg-brand-900/30 dark:text-brand-400"
                    : "border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800"
                }`}
              >
                <opt.icon className="h-4 w-4" />
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        {/* Local Path Settings */}
        {remoteType === "local" && (
          <div>
            <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
              Local Path
            </label>
            <input
              type="text"
              value={settings.backup_local_path || "/backups"}
              onChange={(e) => onSettingsChange("backup_local_path", e.target.value)}
              placeholder="/backups"
              className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
            />
          </div>
        )}

        {/* S3 Settings */}
        {remoteType === "s3" && (
          <div className="space-y-4 rounded-lg border border-gray-200 dark:border-gray-700 p-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Bucket Name
                </label>
                <input
                  type="text"
                  value={settings.backup_s3_bucket || ""}
                  onChange={(e) => onSettingsChange("backup_s3_bucket", e.target.value)}
                  placeholder="my-backup-bucket"
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Prefix (Folder)
                </label>
                <input
                  type="text"
                  value={settings.backup_s3_prefix || "backups"}
                  onChange={(e) => onSettingsChange("backup_s3_prefix", e.target.value)}
                  placeholder="backups"
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Access Key
                </label>
                <input
                  type="password"
                  value={settings.backup_s3_access_key || ""}
                  onChange={(e) => onSettingsChange("backup_s3_access_key", e.target.value)}
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Secret Key
                </label>
                <input
                  type="password"
                  value={settings.backup_s3_secret_key || ""}
                  onChange={(e) => onSettingsChange("backup_s3_secret_key", e.target.value)}
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Region
                </label>
                <input
                  type="text"
                  value={settings.backup_s3_region || "us-east-1"}
                  onChange={(e) => onSettingsChange("backup_s3_region", e.target.value)}
                  placeholder="us-east-1"
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Custom Endpoint (Optional)
                </label>
                <input
                  type="text"
                  value={settings.backup_s3_endpoint || ""}
                  onChange={(e) => onSettingsChange("backup_s3_endpoint", e.target.value)}
                  placeholder="https://minio.example.com"
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
                <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                  For MinIO or other S3-compatible storage
                </p>
              </div>
            </div>
          </div>
        )}

        {/* SFTP Settings */}
        {remoteType === "sftp" && (
          <div className="space-y-4 rounded-lg border border-gray-200 dark:border-gray-700 p-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Host
                </label>
                <input
                  type="text"
                  value={settings.backup_sftp_host || ""}
                  onChange={(e) => onSettingsChange("backup_sftp_host", e.target.value)}
                  placeholder="backup.example.com"
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Port
                </label>
                <input
                  type="number"
                  value={settings.backup_sftp_port || "22"}
                  onChange={(e) => onSettingsChange("backup_sftp_port", e.target.value)}
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Username
                </label>
                <input
                  type="text"
                  value={settings.backup_sftp_username || ""}
                  onChange={(e) => onSettingsChange("backup_sftp_username", e.target.value)}
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                  Password
                </label>
                <input
                  type="password"
                  value={settings.backup_sftp_password || ""}
                  onChange={(e) => onSettingsChange("backup_sftp_password", e.target.value)}
                  className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
                />
              </div>
            </div>
            <div>
              <label className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300">
                Remote Path
              </label>
              <input
                type="text"
                value={settings.backup_sftp_path || "/backups"}
                onChange={(e) => onSettingsChange("backup_sftp_path", e.target.value)}
                placeholder="/backups"
                className="block w-full rounded-lg border-0 px-3.5 py-2.5 text-sm shadow-sm ring-1 ring-inset ring-gray-300 dark:ring-gray-600 focus:ring-2 focus:ring-brand-600 dark:bg-gray-800 dark:text-gray-100"
              />
            </div>
          </div>
        )}

        {/* Actions */}
        <div className="flex flex-wrap gap-3">
          <Button variant="secondary" icon={RefreshCw} onClick={handleTestConnection} loading={testing}>
            Test Connection
          </Button>
          <Button variant="secondary" icon={Play} onClick={handleRunBackup} loading={runningBackup}>
            Run Backup Now
          </Button>
        </div>

        {/* Status */}
        {status && (
          <div className="rounded-lg border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-900 p-4">
            <h4 className="text-sm font-medium text-gray-700 dark:text-gray-300 mb-2">Last Backup</h4>
            {status.last_run ? (
              <div className="space-y-1 text-sm">
                <div className="flex items-center gap-2">
                  {status.last_status === "success" ? (
                    <Check className="h-4 w-4 text-green-500" />
                  ) : (
                    <X className="h-4 w-4 text-red-500" />
                  )}
                  <span className={status.last_status === "success" ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}>
                    {status.last_status}
                  </span>
                </div>
                <p className="text-gray-500 dark:text-gray-400">
                  <Clock className="inline h-3 w-3 mr-1" />
                  {formatDateTime(status.last_run, timezone)}
                </p>
                {status.last_location && (
                  <p className="text-gray-500 dark:text-gray-400 text-xs truncate">
                    {status.last_location}
                  </p>
                )}
              </div>
            ) : (
              <p className="text-sm text-gray-500 dark:text-gray-400">No backups yet</p>
            )}
            {status.next_run && (
              <p className="mt-2 text-xs text-gray-500 dark:text-gray-400">
                <Calendar className="inline h-3 w-3 mr-1" />
                Next backup: {formatDateTime(status.next_run, timezone)}
              </p>
            )}
          </div>
        )}

        {/* Stored Backups */}
        {backups.length > 0 && (
          <div>
            <h4 className="text-sm font-medium text-gray-700 dark:text-gray-300 mb-2">Stored Backups</h4>
            <div className="space-y-2 max-h-72 overflow-y-auto">
              {backups.map((backup) => (
                <div
                  key={`${backup.storage}-${backup.filename}`}
                  className="flex flex-wrap items-center justify-between gap-2 text-sm rounded-lg bg-gray-50 dark:bg-gray-900 px-3 py-2"
                >
                  <div className="min-w-0">
                    <p className="font-mono text-gray-700 dark:text-gray-300 truncate">{backup.filename}</p>
                    <p className="text-xs text-gray-500 dark:text-gray-400">
                      {formatDateTime(backup.created, timezone)} · {(backup.size / 1024).toFixed(1)} KB ·{" "}
                      {backup.storage === "local" ? "This server" : backup.storage.toUpperCase()}
                    </p>
                  </div>
                  {backup.storage === "local" && (
                    <div className="flex gap-2">
                      <Button
                        variant="secondary"
                        size="sm"
                        icon={Download}
                        onClick={() => handleDownload(backup.filename)}
                        loading={downloading === backup.filename}
                      >
                        Download
                      </Button>
                      <Button variant="secondary" size="sm" icon={Upload} onClick={() => setRestoreTarget(backup.filename)}>
                        Restore
                      </Button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      <ConfirmDialog
        open={restoreTarget !== null}
        onClose={() => setRestoreTarget(null)}
        onConfirm={handleRestore}
        title="Confirm System Restore"
        message={`Restore the system from ${restoreTarget}? This replaces all current data. A safety backup of the current data is taken first.`}
        confirmLabel="Restore System"
        loading={restoring}
      />
    </Card>
  );
}

function BackupRestoreSection() {
  const timezone = useTimezone();
  const [exporting, setExporting] = useState(false);
  const [importing, setImporting] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const fileInputRef = useRef(null);

  const handleExport = async () => {
    setExporting(true);
    try {
      const data = await exportSystem();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `pool-backup-${getTodayDate(timezone)}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      toast.success("Backup exported successfully");
    } catch (err) {
      toast.error(err.response?.data?.detail || "Export failed");
    } finally {
      setExporting(false);
    }
  };

  const handleFileSelect = (e) => {
    const file = e.target.files?.[0];
    if (file) {
      setSelectedFile(file);
      setShowConfirm(true);
    }
  };

  const handleImport = async () => {
    if (!selectedFile) return;
    setImporting(true);
    try {
      const result = await importSystem(selectedFile);
      toast.success(`System restored: ${result.stats.members} members, ${result.stats.plans} plans, ${result.stats.transactions} transactions`);
      setShowConfirm(false);
      setSelectedFile(null);
      // Reload page to reflect new data
      setTimeout(() => window.location.reload(), 1500);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Import failed");
    } finally {
      setImporting(false);
    }
  };

  return (
    <>
      <Card>
        <CardHeader
          title="Export System Backup"
          description="Download a complete backup of all system data"
        />
        <div className="space-y-4">
          <p className="text-sm text-gray-600 dark:text-gray-400">
            Export all members, plans, memberships, transactions, settings, and other data to a JSON file.
            Use this to migrate to a new server or create a backup.
          </p>
          <Button icon={Download} onClick={handleExport} loading={exporting}>
            {exporting ? "Exporting..." : "Export Backup"}
          </Button>
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Import System Backup"
          description="Restore system from a backup file"
        />
        <div className="space-y-4">
          <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 dark:border-amber-900 dark:bg-amber-950">
            <div className="flex gap-3">
              <AlertTriangle className="h-5 w-5 shrink-0 text-amber-600 dark:text-amber-400" />
              <div>
                <p className="text-sm font-medium text-amber-800 dark:text-amber-200">Warning</p>
                <p className="mt-1 text-sm text-amber-700 dark:text-amber-300">
                  Importing a backup will <strong>replace all existing data</strong>. A safety backup of the
                  current data is saved automatically first, and a failed import changes nothing.
                </p>
              </div>
            </div>
          </div>

          <input
            ref={fileInputRef}
            type="file"
            accept=".json,.gz"
            onChange={handleFileSelect}
            className="hidden"
          />
          <Button
            variant="secondary"
            icon={Upload}
            onClick={() => fileInputRef.current?.click()}
          >
            Select Backup File
          </Button>
        </div>
      </Card>

      {/* Confirmation Modal */}
      {showConfirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm">
          <div className="mx-4 w-full max-w-md rounded-2xl bg-white p-6 shadow-xl dark:bg-gray-800">
            <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-red-100 dark:bg-red-900/30">
              <AlertTriangle className="h-6 w-6 text-red-600 dark:text-red-400" />
            </div>
            <h3 className="text-lg font-semibold text-gray-900 dark:text-gray-100">
              Confirm System Restore
            </h3>
            <p className="mt-2 text-sm text-gray-600 dark:text-gray-400">
              You are about to restore the system from <strong>{selectedFile?.name}</strong>.
              This will permanently replace all current data including members, plans, and transactions.
            </p>
            <div className="mt-6 flex gap-3">
              <Button
                variant="secondary"
                onClick={() => {
                  setShowConfirm(false);
                  setSelectedFile(null);
                }}
                className="flex-1"
              >
                Cancel
              </Button>
              <Button
                variant="danger"
                onClick={handleImport}
                loading={importing}
                className="flex-1"
              >
                {importing ? "Restoring..." : "Restore System"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
