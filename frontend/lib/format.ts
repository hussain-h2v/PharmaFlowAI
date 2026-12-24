const rupees = (digits: number) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: digits, maximumFractionDigits: digits });
const whole = rupees(0);
const paise = rupees(2);
const day = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const moment = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" });

export const money = (value: string | number) => (Number.isInteger(Number(value)) ? whole : paise).format(Number(value));
export const number = (value: string | number) => Number(value).toLocaleString("en-IN");
export const date = (value: string | null) => (value ? day.format(new Date(`${value.slice(0, 10)}T00:00:00Z`)) : "None");
export const time = (value: string) => moment.format(new Date(value));
export const words = (value: string) => value.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

export const STATES: Record<string, { label: string; tone: Tone }> = {
  pending_review: { label: "Being checked", tone: "neutral" },
  awaiting_approval: { label: "Needs approval", tone: "warn" },
  manual_review: { label: "Blocked", tone: "bad" },
  reserved: { label: "Ready to pick", tone: "good" },
  picking: { label: "Picking", tone: "good" },
  dispatched: { label: "Dispatched", tone: "neutral" },
  exception: { label: "Pick problem", tone: "bad" },
  rejected: { label: "Rejected", tone: "neutral" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};
export type Tone = "neutral" | "good" | "warn" | "bad";

export const FLAGS: Record<string, string> = {
  insufficient_stock: "Short stock", overdue_balance: "Overdue balance", credit_limit_exceeded: "Over credit limit",
  licence_expired: "Licence expired", licence_missing: "Licence missing", licence_expiring: "Licence expiring",
  near_expiry: "Near expiry", controlled_product: "Controlled product", customer_on_hold: "Customer on hold",
  nothing_to_allocate: "No usable stock", stock_excluded: "Stock held back", product_inactive: "Product not sold",
};
export const flagLabel = (code: string) => FLAGS[code] ?? words(code);

const ACTIONS: Record<string, string> = {
  "order.created": "Order entered", "recommendation.created": "Recommendation prepared", "order.approved": "Approved and stock reserved",
  "order.rejected": "Rejected", "order.cancelled": "Cancelled", "order.picking_started": "Picking started",
  "order.pick_failed": "Pick problem reported", "order.reopened": "Reopened and stock returned", "order.dispatched": "Dispatched",
  "order.review_requested": "Sent back for checking", "approval.stale": "Approval stopped because records changed",
  "agent_run.failed": "Agents could not finish",
};
export const actionLabel = (action: string) => ACTIONS[action] ?? words(action.replace(".", " "));
