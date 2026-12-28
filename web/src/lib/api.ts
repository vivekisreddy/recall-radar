import "server-only";

import { connection } from "next/server";

/**
 * Typed client for the FastAPI backend. Server-side only: pages call these from Server
 * Components, so the API URL is never shipped to the browser and can change per deploy.
 * Types mirror backend/src/recall_radar/api/schemas.py — keep them in sync.
 */

export type RecallSource = "cpsc" | "fda" | "nhtsa";
export type Severity = "critical" | "high" | "medium" | "low";

export interface RecallSummary {
  id: string;
  source: RecallSource;
  source_id: string;
  title: string;
  hazard: string | null;
  category: string | null;
  severity: Severity | null;
  recall_date: string | null;
  image_url: string | null;
}

export interface Vehicle {
  make: string;
  model: string;
  model_year: number;
  applies_to: string | null;
}

export interface RecallProduct {
  brand: string | null;
  product_name: string | null;
  model_number: string | null;
  upc: string | null;
  lot_codes: unknown[] | null;
  date_ranges: unknown[] | null;
}

export interface RecallDetail extends RecallSummary {
  event_id: string | null;
  remedy: string | null;
  url: string | null;
  products: RecallProduct[];
  vehicles: Vehicle[];
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Stats {
  total: number;
  by_source: { source: RecallSource; recalls: number }[];
}

export interface Item {
  id: string;
  nickname: string | null;
  brand: string | null;
  model_number: string | null;
  serial_or_lot: string | null;
  upc: string | null;
  vin: string | null;
  vehicle_make: string | null;
  vehicle_model: string | null;
  vehicle_year: number | null;
  purchased_on: string | null;
  created_at: string;
}

export interface Match {
  id: string;
  confidence: number;
  reasons: { signals: string[] } & Record<string, unknown>;
  status: "active" | "dismissed" | "resolved";
  created_at: string;
  item: Item;
  recall: RecallSummary;
}

export interface Token {
  access_token: string;
  expires_in: number;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

interface FetchOptions {
  method?: "POST" | "DELETE";
  token?: string;
  /** URLSearchParams is sent form-encoded, anything else as JSON. */
  body?: URLSearchParams | object;
}

async function apiFetch<T>(
  path: string,
  params?: Record<string, string | number | undefined>,
  { method, token, body: payload }: FetchOptions = {},
) {
  await connection(); // read API_URL at request time, not frozen at build time
  const base = process.env.API_URL ?? "http://localhost:8000";
  const url = new URL(path, base);
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined) url.searchParams.set(key, String(value));
  }
  const headers = new Headers({ Accept: "application/json" });
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const isForm = payload instanceof URLSearchParams;
  if (payload && !isForm) headers.set("Content-Type", "application/json");
  const res = await fetch(url, {
    method,
    headers,
    body: isForm ? payload : payload && JSON.stringify(payload),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    // Validation errors carry the useful text in details: "Value error, A VIN is 17 letters...".
    const detail = body?.error?.details?.[0]?.msg?.replace(/^Value error, /, "");
    throw new ApiError(res.status, detail ?? body?.error?.message ?? res.statusText);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const getRecalls = (
  opts: { q?: string; source?: RecallSource; limit?: number; offset?: number } = {},
) =>
  apiFetch<Page<RecallSummary>>("/api/v1/recalls", opts);

export const getRecall = (id: string) => apiFetch<RecallDetail>(`/api/v1/recalls/${id}`);

export const getStats = () => apiFetch<Stats>("/api/v1/recalls/stats");

export const signUp = (email: string, password: string) =>
  apiFetch<Token>("/api/v1/auth/signup", undefined, { method: "POST", body: { email, password } });

export const signIn = (email: string, password: string) =>
  apiFetch<Token>("/api/v1/auth/token", undefined, {
    method: "POST",
    body: new URLSearchParams({ username: email, password }),
  });

export const getItems = (token: string, opts: { limit?: number; offset?: number } = {}) =>
  apiFetch<Page<Item>>("/api/v1/items", opts, { token });

export const getMatches = (
  token: string,
  opts: { status?: "active" | "dismissed"; limit?: number; offset?: number } = {},
) => apiFetch<Page<Match>>("/api/v1/matches", opts, { token });

export const dismissMatch = (token: string, id: string) =>
  apiFetch<Match>(`/api/v1/matches/${encodeURIComponent(id)}/dismiss`, undefined, {
    method: "POST",
    token,
  });

export const undismissMatch = (token: string, id: string) =>
  apiFetch<Match>(`/api/v1/matches/${encodeURIComponent(id)}/undismiss`, undefined, {
    method: "POST",
    token,
  });

export const addItem = (token: string, item: Record<string, string>) =>
  apiFetch<Item>("/api/v1/items", undefined, { method: "POST", token, body: item });

export const deleteItem = (token: string, id: string) =>
  apiFetch<void>(`/api/v1/items/${encodeURIComponent(id)}`, undefined, { method: "DELETE", token });
