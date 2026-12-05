import { describe, expect, it } from "vitest";
import fixture from "./promotions.fixture.json";
import { applyOffers, isRunning, localTime, type Offer } from "./promotions";
import { paiseToString } from "./totals";

type ApplyCase = (typeof fixture.apply)[number];
type RunningCase = (typeof fixture.running)[number];

describe("offers match the server", () => {
  it.each(fixture.apply.map((c, i) => [i, c] as [number, ApplyCase]))("apply case %i", (_i, c) => {
    const got = applyOffers(
      c.offers as Offer[],
      c.items.map((x) => ({ productId: x.product_id, categoryId: x.category_id, unitPrice: x.unit_price, qty: x.qty })),
    );
    expect(got.map((g) => (g ? [g.offerId, paiseToString(g.amount)] : null))).toEqual(c.expected);
  });

  it.each(fixture.running.map((c, i) => [i, c] as [number, RunningCase]))("running case %i", (_i, c) => {
    const [date, time] = c.local.split("T");
    const weekday = (new Date(`${date}T00:00:00Z`).getUTCDay() + 6) % 7;
    expect(isRunning(c, c.at_store, { date, weekday, hour: Number(time.slice(0, 2)) })).toBe(c.expected);
  });
});

describe("local time", () => {
  it("reads the business's date, weekday and hour", () => {
    // 2026-12-05 20:30 UTC is Sunday 02:00 on 6 December in India
    expect(localTime(new Date("2026-12-05T20:30:00Z"), "Asia/Kolkata")).toEqual({ date: "2026-12-06", weekday: 6, hour: 2 });
    expect(localTime(new Date("2026-12-07T00:00:00Z"), "UTC")).toEqual({ date: "2026-12-07", weekday: 0, hour: 0 });
  });
});
