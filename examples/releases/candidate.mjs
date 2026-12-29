// RolloutBench sends one JSON request on stdin for each invocation.
import { readFileSync } from "node:fs";

function quote({ method, subtotal_cents, discount_cents }) {
  if (
    !Number.isSafeInteger(subtotal_cents) ||
    !Number.isSafeInteger(discount_cents) ||
    discount_cents < 0 ||
    discount_cents > subtotal_cents
  ) {
    throw new Error("Invalid order totals");
  }

  switch (method) {
    case "pickup":
      return { fee_cents: 0 };
    case "express":
      return { fee_cents: 1299 };
    case "standard": {
      const net = subtotal_cents - discount_cents;
      return { fee_cents: net >= 5000 ? 0 : 499 };
    }
    default:
      throw new Error("Unsupported delivery method");
  }
}

const { input } = JSON.parse(readFileSync(0, "utf8"));
console.log(JSON.stringify(quote(input)));
