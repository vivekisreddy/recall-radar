import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { ShieldCheck } from "lucide-react";

import { dismissMatchAction, undismissMatchAction } from "@/app/actions";
import { SeverityBadge } from "@/components/recall-card";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ApiError, getMatches, type Item, type Match } from "@/lib/api";
import { SIGNAL_LABEL, SOURCE_SHORT, formatDate } from "@/lib/labels";
import { getSessionToken } from "@/lib/session";

export const metadata: Metadata = { title: "Matches" };

const MAX_MATCHES = 100; // the most the API returns at once

type Status = "active" | "dismissed";

const TABS: { status: Status; label: string; href: string }[] = [
  { status: "active", label: "Active", href: "/matches" },
  { status: "dismissed", label: "Dismissed", href: "/matches?status=dismissed" },
];

export default function MatchesPage({ searchParams }: PageProps<"/matches">) {
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Recalls that match your items</h1>
      {/* Reads the session cookie and searchParams, so it streams in at request time. */}
      <Suspense fallback={<div className="h-40 animate-pulse rounded-lg bg-muted" />}>
        <Matches searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

async function loadMatches(status: Status) {
  const token = await getSessionToken();
  if (!token) return null;
  try {
    return await getMatches(token, { status, limit: MAX_MATCHES });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null; // expired session
    throw error;
  }
}

async function Matches({ searchParams }: Pick<PageProps<"/matches">, "searchParams">) {
  const params = await searchParams;
  const status: Status = params.status === "dismissed" ? "dismissed" : "active";
  const page = await loadMatches(status);
  if (!page) return <SignedOut />;
  return (
    <div className="space-y-4">
      <nav aria-label="Filter by status" className="flex flex-wrap gap-2">
        {TABS.map((tab) => (
          <Link
            key={tab.status}
            href={tab.href}
            aria-current={tab.status === status ? "page" : undefined}
            className={buttonVariants({
              size: "sm",
              variant: tab.status === status ? "default" : "outline",
            })}
          >
            {tab.label}
          </Link>
        ))}
      </nav>
      {page.items.length === 0 ? (
        status === "active" ? (
          <NoMatches />
        ) : (
          <p className="text-sm text-muted-foreground">You have not dismissed any matches.</p>
        )
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            {page.total} {page.total === 1 ? "match" : "matches"}
            {page.total > page.items.length && ` · showing the newest ${page.items.length}`}
          </p>
          <ul className="space-y-3">
            {page.items.map((match) => (
              <li key={match.id}>
                <MatchCard match={match} />
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function itemName(item: Item) {
  const vehicle = [item.vehicle_year, item.vehicle_make, item.vehicle_model]
    .filter(Boolean)
    .join(" ");
  const product = [item.brand, item.model_number].filter(Boolean).join(" ");
  return item.nickname || vehicle || product || `UPC ${item.upc}`;
}

function MatchCard({ match }: { match: Match }) {
  const { recall } = match;
  const signals = match.reasons.signals.map((signal) => SIGNAL_LABEL[signal] ?? signal);
  const dismissed = match.status === "dismissed";
  const name = itemName(match.item);
  const toggle = dismissed ? undismissMatchAction : dismissMatchAction;
  return (
    <Card className="space-y-2 p-4">
      <p className="text-sm text-muted-foreground">Your {name}</p>
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline">{SOURCE_SHORT[recall.source]}</Badge>
        <SeverityBadge severity={recall.severity} />
        <span className="text-xs text-muted-foreground">{formatDate(recall.recall_date)}</span>
      </div>
      <h2 className="text-sm font-medium leading-snug">
        <Link
          href={`/recalls/${recall.id}`}
          className="hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
        >
          {recall.title}
        </Link>
      </h2>
      {recall.hazard && <p className="line-clamp-2 text-sm text-muted-foreground">{recall.hazard}</p>}
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          {signals.join(" · ")} · {Math.round(match.confidence * 100)}% sure
        </p>
        <form action={toggle.bind(null, match.id)}>
          <Button
            type="submit"
            variant="outline"
            size="sm"
            aria-label={`${dismissed ? "Restore" : "Dismiss"} the match for ${name}`}
          >
            {dismissed ? "Restore" : "Dismiss"}
          </Button>
        </form>
      </div>
    </Card>
  );
}

function NoMatches() {
  return (
    <Card className="flex flex-col items-center gap-4 border-dashed p-10 text-center">
      <ShieldCheck aria-hidden className="size-8 text-muted-foreground" />
      <p className="text-sm text-muted-foreground">
        No recalls match your items. We check again whenever new recalls arrive.
      </p>
      <Link href="/inventory" className={buttonVariants({ size: "sm", variant: "outline" })}>
        Add an item
      </Link>
    </Card>
  );
}

function SignedOut() {
  return (
    <Card className="flex flex-col items-center gap-4 border-dashed p-10 text-center">
      <ShieldCheck aria-hidden className="size-8 text-muted-foreground" />
      <p className="text-sm text-muted-foreground">Sign in to see recalls that match your items.</p>
      <div className="flex gap-3">
        <Link href="/sign-in" className={buttonVariants({ size: "sm" })}>
          Sign in
        </Link>
        <Link href="/sign-up" className={buttonVariants({ size: "sm", variant: "outline" })}>
          Create an account
        </Link>
      </div>
    </Card>
  );
}
