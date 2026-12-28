import "server-only";

import { cookies } from "next/headers";

import type { Token } from "@/lib/api";

// The API token lives in an httpOnly cookie, so scripts in the browser can never read it.
const COOKIE = "session";

export async function getSessionToken() {
  return (await cookies()).get(COOKIE)?.value;
}

export async function startSession({ access_token, expires_in }: Token) {
  (await cookies()).set(COOKIE, access_token, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: expires_in,
  });
}

export async function endSession() {
  (await cookies()).delete(COOKIE);
}
