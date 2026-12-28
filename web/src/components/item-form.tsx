"use client";

import { useActionState } from "react";

import { addItemAction } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";

export function ItemForm() {
  const [state, action, pending] = useActionState(addItemAction, null);
  // React resets the form after every submit; refill it when the item was rejected.
  const field = (name: string) => ({ name, defaultValue: state?.values[name] });

  return (
    <Card className="p-5">
      <form action={action} className="space-y-5">
        <h2 className="font-medium">Add an item</h2>
        <Field label="Nickname (optional)" placeholder="Kid's car seat" maxLength={80} {...field("nickname")} />
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="mb-2 text-sm text-muted-foreground">
            Product: fill in whatever is on the label
          </legend>
          <Field label="Brand" maxLength={80} {...field("brand")} />
          <Field label="Model number" maxLength={80} {...field("model_number")} />
          <Field label="UPC (barcode number)" inputMode="numeric" maxLength={32} {...field("upc")} />
          <Field label="Serial or lot number" maxLength={80} {...field("serial_or_lot")} />
        </fieldset>
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="mb-2 text-sm text-muted-foreground">Or a vehicle</legend>
          <Field label="Make" maxLength={64} {...field("vehicle_make")} />
          <Field label="Model" maxLength={128} {...field("vehicle_model")} />
          <Field label="Year" type="number" min={1900} max={2100} {...field("vehicle_year")} />
          <Field label="VIN (optional)" maxLength={32} {...field("vin")} />
        </fieldset>
        <Field label="Purchase date (optional)" type="date" {...field("purchased_on")} />
        {state && (
          <p role="alert" className="text-sm text-critical">
            {state.error}
          </p>
        )}
        <Button type="submit" disabled={pending}>
          Add item
        </Button>
      </form>
    </Card>
  );
}
