export interface User {
  id: number; email: string | null; name: string; city: string; address: string;
  diet: string; allergens: string[]; budget: number; wallet_balance: number;
}
export interface CartLine { dish_id: string; name: string; quantity: number; unit_price: number; line_total: number; added_by: string }
export interface Cart { restaurant_name: string | null; items: CartLine[]; total: number; budget: number; over_budget: boolean; eta_minutes: number | null }
export interface Preview { cart: Cart; delivery_address: string; requires_large_order_ack: boolean; warnings: string[] }
export interface Order {
  order_id: string; status: string; restaurant_name: string; items: CartLine[]; total: number;
  eta_minutes: number; can_cancel: boolean;
}
export interface Trace { id: number; name: string; args: object; ok?: boolean; summary?: string; ms?: number }
export interface Metrics { mode: string; tool_calls: number; latency_ms: number; cost_usd: number }
export interface Message {
  role: "user" | "genie"; text: string; traces?: Trace[]; preview?: Preview; metrics?: Metrics; notice?: string;
}
