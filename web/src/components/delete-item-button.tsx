"use client";

import { Trash2 } from "lucide-react";

import { deleteItemAction } from "@/app/actions";
import { Button } from "@/components/ui/button";

export function DeleteItemButton({ id, name }: { id: string; name: string }) {
  return (
    <form
      action={deleteItemAction.bind(null, id)}
      onSubmit={(event) => {
        if (!confirm(`Delete ${name}?`)) event.preventDefault();
      }}
    >
      <Button type="submit" variant="ghost" size="sm" aria-label={`Delete ${name}`}>
        <Trash2 aria-hidden className="size-4" />
      </Button>
    </form>
  );
}
