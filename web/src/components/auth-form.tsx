"use client";

import Link from "next/link";
import { useActionState } from "react";

import { signInAction, signUpAction } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";

export function AuthForm({ mode }: { mode: "sign-in" | "sign-up" }) {
  const isNew = mode === "sign-up";
  const [state, action, pending] = useActionState(isNew ? signUpAction : signInAction, null);

  return (
    <div className="mx-auto max-w-sm space-y-6 py-8">
      <h1 className="text-2xl font-semibold">{isNew ? "Create an account" : "Sign in"}</h1>
      <form action={action} className="space-y-4">
        <Field
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          defaultValue={state?.values.email}
          required
        />
        <Field
          label={isNew ? "Password (at least 8 characters)" : "Password"}
          name="password"
          type="password"
          autoComplete={isNew ? "new-password" : "current-password"}
          minLength={isNew ? 8 : undefined}
          maxLength={128}
          required
        />
        {state && (
          <p role="alert" className="text-sm text-critical">
            {state.error}
          </p>
        )}
        <Button type="submit" disabled={pending} className="w-full">
          {isNew ? "Create account" : "Sign in"}
        </Button>
      </form>
      <p className="text-sm text-muted-foreground">
        {isNew ? "Already have an account? " : "New here? "}
        <Link href={isNew ? "/sign-in" : "/sign-up"} className="text-foreground underline">
          {isNew ? "Sign in" : "Create an account"}
        </Link>
      </p>
    </div>
  );
}
