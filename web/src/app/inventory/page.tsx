import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { Car, Package } from "lucide-react";

import { signOutAction } from "@/app/actions";
import { DeleteItemButton } from "@/components/delete-item-button";
import { ItemForm } from "@/components/item-form";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ApiError, getItems, type Item } from "@/lib/api";
import { formatDate } from "@/lib/labels";
import { getSessionToken } from "@/lib/session";

export const metadata: Metadata = { title: "My items" };

const MAX_ITEMS = 100; // the most the API returns at once

export default function InventoryPage() {
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">My items</h1>
      {/* Reads the session cookie, so it streams in at request time. */}
      <Suspense fallback={<div className="h-40 animate-pulse rounded-lg bg-muted" />}>
        <Inventory />
      </Suspense>
    </div>
  );
}

async function loadItems() {
  const token = await getSessionToken();
  if (!token) return null;
  try {
    return await getItems(token, { limit: MAX_ITEMS });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null; // expired session
    throw error;
  }
}

async function Inventory() {
  const page = await loadItems();
  if (!page) return <SignedOut />;
  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <p className="text-sm text-muted-foreground">
          {page.total} {page.total === 1 ? "item" : "items"}
          {page.total > page.items.length && ` · showing the newest ${page.items.length}`}
        </p>
        <form action={signOutAction}>
          <Button type="submit" variant="outline" size="sm">
            Sign out
          </Button>
        </form>
      </div>
      {page.items.length > 0 && (
        <ul className="grid gap-3 md:grid-cols-2">
          {page.items.map((item) => (
            <li key={item.id}>
              <ItemCard item={item} />
            </li>
          ))}
        </ul>
      )}
      <ItemForm />
    </div>
  );
}

function ItemCard({ item }: { item: Item }) {
  const vehicle = [item.vehicle_year, item.vehicle_make, item.vehicle_model]
    .filter(Boolean)
    .join(" ");
  const product = [item.brand, item.model_number].filter(Boolean).join(" ");
  const name = item.nickname || vehicle || product || `UPC ${item.upc}`;
  const details = [
    vehicle,
    product,
    item.upc && `UPC ${item.upc}`,
    item.serial_or_lot && `Serial/lot ${item.serial_or_lot}`,
    item.vin && `VIN ${item.vin}`,
    item.purchased_on && `Bought ${formatDate(item.purchased_on)}`,
  ].filter((detail) => detail && detail !== name);
  const Icon = vehicle ? Car : Package;
  return (
    <Card className="flex h-full items-start gap-3 p-4">
      <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-muted-foreground" />
      <div className="min-w-0 flex-1 space-y-1 break-words">
        <h2 className="text-sm font-medium">{name}</h2>
        <p className="text-sm text-muted-foreground">{details.join(" · ")}</p>
      </div>
      <DeleteItemButton id={item.id} name={name} />
    </Card>
  );
}

function SignedOut() {
  return (
    <Card className="flex flex-col items-center gap-4 border-dashed p-10 text-center">
      <Package aria-hidden className="size-8 text-muted-foreground" />
      <p className="text-sm text-muted-foreground">Sign in to save the things you own.</p>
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
