"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import {
  addItem,
  ApiError,
  deleteItem,
  dismissMatch,
  signIn,
  signUp,
  undismissMatch,
} from "@/lib/api";
import { endSession, getSessionToken, startSession } from "@/lib/session";

/** What a form gets back when it fails: the message, and what was typed so it isn't lost. */
export type FormState = { error: string; values: Record<string, string> } | null;

function textValues(form: FormData) {
  const values: Record<string, string> = {};
  for (const [key, value] of form) {
    if (typeof value === "string" && !key.startsWith("$ACTION")) values[key] = value;
  }
  return values;
}

/** 4xx messages are written for users; anything else goes to the error page. */
function userMessage(error: unknown) {
  if (error instanceof ApiError && error.status < 500) return error.message;
  throw error;
}

async function authenticate(call: typeof signIn, form: FormData): Promise<FormState> {
  const { email = "", password = "" } = textValues(form);
  try {
    await startSession(await call(email, password));
  } catch (error) {
    return { error: userMessage(error), values: { email } }; // never send the password back
  }
  redirect("/inventory");
}

export async function signInAction(_: FormState, form: FormData) {
  return authenticate(signIn, form);
}

export async function signUpAction(_: FormState, form: FormData) {
  return authenticate(signUp, form);
}

export async function signOutAction() {
  await endSession();
  redirect("/");
}

export async function addItemAction(_: FormState, form: FormData): Promise<FormState> {
  const token = await getSessionToken();
  if (!token) redirect("/sign-in");
  const values = textValues(form);
  try {
    await addItem(token, values);
  } catch (error) {
    return { error: userMessage(error), values };
  }
  revalidatePath("/inventory");
  return null;
}

export async function deleteItemAction(id: string) {
  const token = await getSessionToken();
  if (!token) redirect("/sign-in");
  try {
    await deleteItem(token, id);
  } catch (error) {
    // Already gone, e.g. deleted in another tab: refreshing the list is all that's needed.
    if (!(error instanceof ApiError && error.status === 404)) throw error;
  }
  revalidatePath("/inventory");
}

async function changeMatch(call: typeof dismissMatch, id: string) {
  const token = await getSessionToken();
  if (!token) redirect("/sign-in");
  try {
    await call(token, id);
  } catch (error) {
    // Gone (its item was deleted, or the recall was corrected) or already resolved: refresh.
    if (!(error instanceof ApiError && (error.status === 404 || error.status === 409))) throw error;
  }
  revalidatePath("/matches");
}

export async function dismissMatchAction(id: string) {
  return changeMatch(dismissMatch, id);
}

export async function undismissMatchAction(id: string) {
  return changeMatch(undismissMatch, id);
}
