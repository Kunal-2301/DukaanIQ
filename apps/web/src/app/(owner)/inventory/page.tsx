"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { DataTable, Empty, ErrorNote, Pager, QueryState } from "@/components/data";
import { FormGrid, Money, SearchBox, Toolbar, decimalInput, useDebounced, usePaged, useSave } from "@/components/kit";
import { Badge, Button, Dialog, Field, Input, PageHeader, Panel, Select, Stat, Tabs, Textarea } from "@/components/ui";
import { get, post } from "@/lib/api";
import { useCan } from "@/lib/auth";
import { date, dateTime, money, qty } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { useStockProducts } from "@/lib/refs";

type StockRow = {
  product_id: string;
  name: string;
  sku: string;
  unit_code: string;
  category: string | null;
  product_type: string;
  qty_on_hand: string;
  avg_cost: string;
  value: string;
  reorder_point: string | null;
  status: "ok" | "low" | "out" | "negative";
  last_sale_at: string | null;
  last_receipt_at: string | null;
};
type Movement = {
  id: string;
  product_name: string;
  movement_type: string;
  qty: string;
  unit_cost: string;
  value: string;
  balance_after: string;
  reason: string | null;
  occurred_at: string;
};

const STATUS_TONE = { ok: "good", low: "warn", out: "bad", negative: "bad" } as const;
const ADJUST = ["correction", "damage", "theft", "found", "expired", "internal_use", "other"] as const;
const WASTE = ["spoiled", "expired", "damaged", "preparation", "overproduction", "other"] as const;

export default function InventoryPage() {
  const t = useT();
  const { can } = useCan();
  const [tab, setTab] = useState<"stock" | "movements" | "expiring" | "slow">("stock");
  const [form, setForm] = useState<null | "wastage" | "adjust" | "opening">(null);
  return (
    <>
      <PageHeader
        title={t("inventory.title")}
        sub={t("inventory.sub")}
        actions={
          <>
            {can("inventory.adjust") ? (
              <>
                <Button onClick={() => setForm("wastage")}>{t("inventory.recordWastage")}</Button>
                <Button onClick={() => setForm("adjust")}>{t("inventory.adjust")}</Button>
                <Button variant="primary" onClick={() => setForm("opening")}>
                  <Plus className="size-4" />
                  {t("inventory.opening")}
                </Button>
              </>
            ) : null}
          </>
        }
      />
      <Panel>
        <Tabs
          className="-mx-4 -mt-4 mb-4 px-2"
          value={tab}
          onChange={setTab}
          items={[
            { key: "stock", label: t("inventory.tabs.stock") },
            { key: "movements", label: t("inventory.tabs.movements") },
            { key: "expiring", label: t("inventory.tabs.expiring") },
            { key: "slow", label: t("inventory.tabs.slow") },
          ]}
        />
        {tab === "stock" ? <StockTab /> : tab === "movements" ? <MovementsTab /> : tab === "expiring" ? <ExpiringTab /> : <SlowTab />}
      </Panel>
      {form ? <StockForm kind={form} onClose={() => setForm(null)} /> : null}
    </>
  );
}

function StockTab() {
  const t = useT();
  const [q, setQ] = useState("");
  const [only, setOnly] = useState("");
  const dq = useDebounced(q);
  const stock = useQuery({
    queryKey: ["stock", dq, only],
    queryFn: () => get<{ items: StockRow[]; total_value: string; valuation_method: string }>("/inventory/stock", { q: dq || undefined, only: only || undefined }),
  });
  return (
    <>
      <Toolbar>
        <SearchBox value={q} onChange={setQ} />
        <Select className="w-auto" value={only} onChange={(e) => setOnly(e.target.value)} aria-label={t("common.status")}>
          <option value="">{t("inventory.allItems")}</option>
          <option value="low,out,negative">{t("inventory.needsOrder")}</option>
          <option value="out,negative">{t("inventory.outOnly")}</option>
        </Select>
        {stock.data ? <Stat className="ml-auto text-right" label={t("inventory.totalValue")} value={money(stock.data.total_value)} /> : null}
      </Toolbar>
      <QueryState q={stock}>
        <DataTable
          rows={stock.data?.items ?? []}
          rowKey={(r) => r.product_id}
          empty={<Empty title={t("inventory.empty")}>{t("inventory.emptyHint")}</Empty>}
          columns={[
            {
              key: "name",
              header: t("common.name"),
              cell: (r) => (
                <div>
                  <p className="font-medium">{r.name}</p>
                  <p className="text-sm text-muted">{r.category ?? r.sku}</p>
                </div>
              ),
            },
            { key: "qty", header: t("inventory.onHand"), align: "right", cell: (r) => qty(r.qty_on_hand, r.unit_code) },
            { key: "rp", header: t("inventory.reorderAt"), align: "right", hideBelow: "md", cell: (r) => (r.reorder_point ? qty(r.reorder_point) : "—") },
            { key: "cost", header: t("inventory.avgCost"), align: "right", hideBelow: "md", cell: (r) => money(r.avg_cost, true) },
            { key: "value", header: t("inventory.value"), align: "right", cell: (r) => money(r.value) },
            { key: "status", header: t("common.status"), cell: (r) => <Badge tone={STATUS_TONE[r.status]}>{t(`inventory.status.${r.status}`)}</Badge> },
            { key: "sold", header: t("inventory.lastSold"), hideBelow: "lg", cell: (r) => (r.last_sale_at ? dateTime(r.last_sale_at) : "—") },
          ]}
        />
        {stock.data ? <p className="mt-3 text-sm text-muted">{stock.data.valuation_method}</p> : null}
      </QueryState>
    </>
  );
}

function MovementsTab() {
  const t = useT();
  const [type, setType] = useState("");
  const { q, offset, setOffset, limit } = usePaged<Movement>(["movements"], "/inventory/movements", { movement_type: type || undefined });
  const types = ["sale", "recipe_consumption", "purchase_receipt", "purchase_return", "opening", "adjustment", "count_correction", "wastage", "sale_return", "sale_void", "transfer_in", "transfer_out"];
  return (
    <>
      <Toolbar>
        <Select className="w-auto" value={type} onChange={(e) => setType(e.target.value)} aria-label={t("inventory.movementType")}>
          <option value="">{t("inventory.allMovements")}</option>
          {types.map((x) => (
            <option key={x} value={x}>
              {t(`inventory.movement.${x}`)}
            </option>
          ))}
        </Select>
      </Toolbar>
      <QueryState q={q}>
        <DataTable
          dense
          rows={q.data?.items ?? []}
          rowKey={(r) => r.id}
          empty={<Empty title={t("inventory.noMovements")} />}
          columns={[
            { key: "when", header: t("common.date"), cell: (r) => dateTime(r.occurred_at) },
            { key: "item", header: t("inventory.item"), cell: (r) => r.product_name },
            { key: "type", header: t("inventory.movementType"), hideBelow: "md", cell: (r) => t(`inventory.movement.${r.movement_type}`) },
            {
              key: "qty",
              header: t("common.quantity"),
              align: "right",
              cell: (r) => <span className={Number(r.qty) < 0 ? "text-khata" : "text-leaf"}>{Number(r.qty) > 0 ? "+" : ""}{qty(r.qty)}</span>,
            },
            { key: "value", header: t("inventory.value"), align: "right", hideBelow: "md", cell: (r) => <Money v={r.value} paise /> },
            { key: "bal", header: t("inventory.balance"), align: "right", hideBelow: "sm", cell: (r) => qty(r.balance_after) },
            { key: "reason", header: t("common.reason"), hideBelow: "lg", cell: (r) => r.reason ?? "" },
          ]}
        />
        <Pager total={q.data?.total ?? 0} limit={limit} offset={offset} onChange={setOffset} />
      </QueryState>
    </>
  );
}

function ExpiringTab() {
  const t = useT();
  const [days, setDays] = useState("30");
  const q = useQuery({
    queryKey: ["expiring", days],
    queryFn: () => get<{ batch_id: string; product_name: string; batch_no: string | null; expiry_date: string; days_left: number | null; qty_remaining: string; unit_code: string; value_at_cost: string }[]>("/inventory/expiring", { days }),
  });
  return (
    <>
      <Toolbar>
        <Select className="w-auto" value={days} onChange={(e) => setDays(e.target.value)} aria-label={t("inventory.window")}>
          {["7", "15", "30", "60"].map((d) => (
            <option key={d} value={d}>
              {t("inventory.withinDays", { days: d })}
            </option>
          ))}
        </Select>
      </Toolbar>
      <QueryState q={q}>
        <DataTable
          rows={q.data ?? []}
          rowKey={(r) => r.batch_id}
          empty={<Empty title={t("inventory.nothingExpiring")}>{t("inventory.nothingExpiringHint")}</Empty>}
          columns={[
            { key: "n", header: t("inventory.item"), cell: (r) => r.product_name },
            { key: "b", header: t("inventory.batch"), cell: (r) => r.batch_no ?? "—" },
            {
              key: "e",
              header: t("inventory.expires"),
              cell: (r) => (
                <span className={r.days_left !== null && r.days_left <= 3 ? "text-khata" : undefined}>
                  {date(r.expiry_date)} {r.days_left !== null ? `(${t("inventory.daysLeft", { days: r.days_left })})` : ""}
                </span>
              ),
            },
            { key: "q", header: t("common.quantity"), align: "right", cell: (r) => qty(r.qty_remaining, r.unit_code) },
            { key: "v", header: t("inventory.value"), align: "right", cell: (r) => money(r.value_at_cost) },
          ]}
        />
      </QueryState>
    </>
  );
}

function SlowTab() {
  const t = useT();
  const [days, setDays] = useState("45");
  const q = useQuery({
    queryKey: ["dead-stock", days],
    queryFn: () => get<{ days: number; total_value: string; items: { product_id: string; name: string; qty_on_hand: string; value: string; last_sale_at: string | null }[] }>("/inventory/dead-stock", { days }),
  });
  return (
    <>
      <Toolbar>
        <Select className="w-auto" value={days} onChange={(e) => setDays(e.target.value)} aria-label={t("inventory.window")}>
          {["30", "45", "60", "90"].map((d) => (
            <option key={d} value={d}>
              {t("inventory.unsoldFor", { days: d })}
            </option>
          ))}
        </Select>
        {q.data ? <Stat className="ml-auto text-right" label={t("inventory.tiedUp")} value={money(q.data.total_value)} /> : null}
      </Toolbar>
      <QueryState q={q}>
        <DataTable
          rows={q.data?.items ?? []}
          rowKey={(r) => r.product_id}
          empty={<Empty title={t("inventory.noSlow")}>{t("inventory.noSlowHint")}</Empty>}
          columns={[
            { key: "n", header: t("inventory.item"), cell: (r) => r.name },
            { key: "q", header: t("inventory.onHand"), align: "right", cell: (r) => qty(r.qty_on_hand) },
            { key: "v", header: t("inventory.value"), align: "right", cell: (r) => money(r.value) },
            { key: "l", header: t("inventory.lastSold"), cell: (r) => (r.last_sale_at ? date(r.last_sale_at) : t("inventory.never")) },
          ]}
        />
      </QueryState>
    </>
  );
}

function StockForm({ kind, onClose }: { kind: "wastage" | "adjust" | "opening"; onClose: () => void }) {
  const t = useT();
  const products = useStockProducts();
  const [productId, setProductId] = useState("");
  const [amount, setAmount] = useState("");
  const [direction, setDirection] = useState<"add" | "remove">("remove");
  const [cost, setCost] = useState("");
  const [reason, setReason] = useState<string>(kind === "wastage" ? "spoiled" : "correction");
  const [notes, setNotes] = useState("");
  const p = products.data?.find((x) => x.id === productId);
  const save = useSave(
    () => {
      const txn = crypto.randomUUID();
      if (kind === "wastage") return post("/inventory/wastage", { product_id: productId, qty: amount, reason, notes: notes || null, client_txn_id: txn });
      if (kind === "opening") return post("/inventory/opening", { items: [{ product_id: productId, qty: amount, unit_cost: cost || "0" }] });
      return post("/inventory/adjustments", {
        reason_code: reason,
        notes: notes || null,
        client_txn_id: txn,
        items: [{ product_id: productId, qty_delta: direction === "remove" ? `-${amount}` : amount, ...(direction === "add" && cost ? { unit_cost: cost } : {}) }],
      });
    },
    [["stock"], ["movements"], ["products"]],
    onClose,
  );
  const needsCost = kind === "opening" || (kind === "adjust" && direction === "add");
  return (
    <Dialog
      open
      onClose={onClose}
      title={t(`inventory.form.${kind}`)}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={save.isPending} disabled={!productId || !Number(amount) || (kind === "opening" && cost === "")} onClick={() => save.mutate(undefined)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <p className="text-sm text-muted">{t(`inventory.form.${kind}Hint`)}</p>
        <Field label={t("inventory.item")} required>
          {(id) => (
            <Select id={id} value={productId} onChange={(e) => setProductId(e.target.value)}>
              <option value="">{t("common.choose")}</option>
              {products.data?.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name} ({x.unit_code})
                </option>
              ))}
            </Select>
          )}
        </Field>
        {kind === "adjust" ? (
          <div className="flex gap-2">
            {(["remove", "add"] as const).map((d) => (
              <Button key={d} size="sm" variant={direction === d ? "primary" : "secondary"} onClick={() => setDirection(d)}>
                {t(`inventory.direction.${d}`)}
              </Button>
            ))}
          </div>
        ) : null}
        <FormGrid>
          <Field label={p ? t("inventory.qtyIn", { unit: p.unit_code }) : t("common.quantity")} required>
            {(id) => <Input id={id} inputMode="decimal" value={amount} onChange={(e) => setAmount(decimalInput(e.target.value))} />}
          </Field>
          {needsCost ? (
            <Field label={t("inventory.unitCost")} hint={kind === "adjust" ? t("inventory.unitCostHint") : undefined} required={kind === "opening"}>
              {(id) => <Input id={id} inputMode="decimal" value={cost} onChange={(e) => setCost(decimalInput(e.target.value))} />}
            </Field>
          ) : null}
        </FormGrid>
        {kind !== "opening" ? (
          <Field label={t("common.reason")}>
            {(id) => (
              <Select id={id} value={reason} onChange={(e) => setReason(e.target.value)}>
                {(kind === "wastage" ? WASTE : ADJUST).map((r) => (
                  <option key={r} value={r}>
                    {t(`inventory.reasons.${r}`)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        ) : null}
        {kind !== "opening" ? (
          <Field label={t("common.notes")}>{(id) => <Textarea id={id} value={notes} onChange={(e) => setNotes(e.target.value)} />}</Field>
        ) : null}
        {save.isError ? <ErrorNote error={save.error} /> : null}
      </div>
    </Dialog>
  );
}
