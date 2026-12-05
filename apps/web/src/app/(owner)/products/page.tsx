"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { DataTable, ErrorNote, Pager, QueryState, Empty } from "@/components/data";
import { FormGrid, Money, SearchBox, Toolbar, decimalInput, nn, useDebounced, usePaged, useSave } from "@/components/kit";
import { Badge, Button, Check, Dialog, Field, Input, PageHeader, Panel, Select, Tabs } from "@/components/ui";
import { get, patch, post } from "@/lib/api";
import { useCan } from "@/lib/auth";
import { useCatalogueRefs } from "@/lib/refs";
import { dateTime, money, number, qty } from "@/lib/format";
import { useT } from "@/lib/i18n";

type Product = {
  id: string;
  name: string;
  local_name: string | null;
  sku: string;
  product_type: "standard" | "ingredient" | "menu_item" | "variant_parent";
  category_id: string | null;
  parent_id: string | null;
  unit_code: string;
  selling_price: string;
  mrp: string | null;
  min_selling_price: string | null;
  standard_cost: string | null;
  price_includes_tax: boolean;
  tax_rate_code: string | null;
  hsn_code: string | null;
  track_inventory: boolean;
  is_weighed: boolean;
  reorder_point: string | null;
  safety_stock: string | null;
  status: string;
  barcodes: { barcode: string }[] | string[];
  stock_qty: string | null;
  avg_cost: string | null;
  variant_attributes: Record<string, string>;
};
const TYPES = ["standard", "menu_item", "ingredient", "variant_parent"] as const;

export default function ProductsPage() {
  const t = useT();
  const { can } = useCan();
  const [q, setQ] = useState("");
  const [type, setType] = useState<string>("sellable");
  const [category, setCategory] = useState("");
  const [status, setStatus] = useState("active");
  const [edit, setEdit] = useState<Product | "new" | null>(null);
  const dq = useDebounced(q);
  const refs = useCatalogueRefs();
  const catName = (id: string | null) => refs.categories.find((c) => c.id === id)?.name ?? "—";
  const { q: list, offset, setOffset, limit } = usePaged<Product>(["products"], "/products", {
    q: dq || undefined,
    product_type: type === "sellable" ? undefined : type,
    sellable_only: type === "sellable" ? true : undefined,
    category_id: category || undefined,
    status: status || undefined,
    sort: "name",
  });

  return (
    <>
      <PageHeader
        title={t("products.title")}
        sub={t("products.sub")}
        actions={
          can("products.manage") ? (
            <Button variant="primary" onClick={() => setEdit("new")}>
              <Plus className="size-4" />
              {t("products.add")}
            </Button>
          ) : null
        }
      />
      <Panel>
        <Tabs
          className="-mx-4 -mt-4 mb-4 px-2"
          value={type}
          onChange={setType}
          items={[
            { key: "sellable", label: t("products.tabs.sellable") },
            { key: "ingredient", label: t("products.tabs.ingredient") },
            { key: "variant_parent", label: t("products.tabs.variant_parent") },
          ]}
        />
        <Toolbar>
          <SearchBox value={q} onChange={setQ} placeholder={t("products.search")} />
          <Select className="w-auto" value={category} onChange={(e) => setCategory(e.target.value)} aria-label={t("common.category")}>
            <option value="">{t("products.allCategories")}</option>
            {refs.categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          <Select className="w-auto" value={status} onChange={(e) => setStatus(e.target.value)} aria-label={t("common.status")}>
            <option value="active">{t("products.status.active")}</option>
            <option value="inactive">{t("products.status.inactive")}</option>
            <option value="discontinued">{t("products.status.discontinued")}</option>
            <option value="">{t("common.all")}</option>
          </Select>
        </Toolbar>
        <QueryState q={list}>
          <DataTable
            rows={list.data?.items ?? []}
            rowKey={(r) => r.id}
            onRowClick={(r) => setEdit(r)}
            empty={
              <Empty title={t("products.empty")} action={can("products.manage") ? <Button onClick={() => setEdit("new")}>{t("products.add")}</Button> : null}>
                {t("products.emptyHint")}
              </Empty>
            }
            columns={[
              {
                key: "name",
                header: t("common.name"),
                cell: (r) => (
                  <div>
                    <p className="font-medium">{r.name}</p>
                    <p className="text-sm text-muted">
                      {r.sku}
                      {r.local_name ? ` · ${r.local_name}` : ""}
                    </p>
                  </div>
                ),
              },
              { key: "cat", header: t("common.category"), cell: (r) => catName(r.category_id), hideBelow: "md" },
              { key: "type", header: t("products.type"), cell: (r) => <Badge>{t(`products.types.${r.product_type}`)}</Badge>, hideBelow: "lg" },
              { key: "price", header: t("common.price"), align: "right", cell: (r) => (r.product_type === "ingredient" ? "—" : money(r.selling_price, true)) },
              {
                key: "cost",
                header: t("products.avgCost"),
                align: "right",
                hideBelow: "md",
                cell: (r) => (r.avg_cost ? money(r.avg_cost, true) : r.standard_cost ? <span className="text-muted">{money(r.standard_cost, true)}*</span> : "—"),
              },
              {
                key: "stock",
                header: t("products.stock"),
                align: "right",
                cell: (r) => (r.track_inventory ? qty(r.stock_qty ?? "0", r.unit_code) : <span className="text-muted">{t("products.notTracked")}</span>),
              },
            ]}
          />
          <Pager total={list.data?.total ?? 0} limit={limit} offset={offset} onChange={setOffset} />
          <p className="mt-2 text-xs text-muted">{t("products.costNote")}</p>
        </QueryState>
      </Panel>
      {edit ? <ProductDialog product={edit === "new" ? null : edit} onClose={() => setEdit(null)} /> : null}
    </>
  );
}

function ProductDialog({ product, onClose }: { product: Product | null; onClose: () => void }) {
  const t = useT();
  const { can } = useCan();
  const refs = useCatalogueRefs();
  const editable = can("products.manage");
  const [tab, setTab] = useState<"details" | "history" | "costing">("details");
  const [f, setF] = useState(() => ({
    name: product?.name ?? "",
    local_name: product?.local_name ?? "",
    sku: product?.sku ?? "",
    product_type: product?.product_type ?? "standard",
    category_id: product?.category_id ?? "",
    unit_code: product?.unit_code ?? "pcs",
    selling_price: product?.selling_price ?? "",
    mrp: product?.mrp ?? "",
    min_selling_price: product?.min_selling_price ?? "",
    standard_cost: product?.standard_cost ?? "",
    price_includes_tax: product?.price_includes_tax ?? true,
    tax_rate_code: product?.tax_rate_code ?? "",
    hsn_code: product?.hsn_code ?? "",
    track_inventory: product?.track_inventory ?? true,
    is_weighed: product?.is_weighed ?? false,
    reorder_point: product?.reorder_point ?? "",
    safety_stock: product?.safety_stock ?? "",
    status: product?.status ?? "active",
    barcode: "",
    price_change_reason: "",
  }));
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((x) => ({ ...x, [k]: v }));
  const priceChanged = !!product && Number(f.selling_price) !== Number(product.selling_price);

  const save = useSave(
    async () => {
      const common = nn({
        name: f.name.trim(),
        local_name: f.local_name.trim(),
        category_id: f.category_id,
        selling_price: f.selling_price || "0",
        mrp: f.mrp,
        min_selling_price: f.min_selling_price,
        standard_cost: f.standard_cost,
        price_includes_tax: f.price_includes_tax,
        tax_rate_code: f.tax_rate_code,
        hsn_code: f.hsn_code.trim(),
        reorder_point: f.reorder_point,
        safety_stock: f.safety_stock,
      });
      if (product) {
        return patch(`/products/${product.id}`, { ...common, status: f.status, ...(priceChanged ? { price_change_reason: f.price_change_reason || null } : {}) });
      }
      return post("/products", {
        ...common,
        sku: f.sku.trim() || null,
        product_type: f.product_type,
        unit_code: f.unit_code,
        track_inventory: f.track_inventory,
        is_weighed: f.is_weighed,
        barcodes: f.barcode.trim() ? [f.barcode.trim()] : [],
      });
    },
    [["products"], ["pos"]],
    onClose,
  );

  const history = useQuery({
    queryKey: ["price-history", product?.id],
    queryFn: () => get<{ id: string; price_type: string; old_value: string | null; new_value: string; reason: string | null; changed_at: string }[]>(`/products/${product!.id}/price-history`),
    enabled: !!product && tab === "history",
  });
  const costing = useQuery({
    queryKey: ["costing", product?.id],
    queryFn: () => get<Record<string, unknown> & { has_recipe: boolean; lines?: { name: string; qty: string; unit_code: string; cost: string; cost_source: string }[] }>(`/products/${product!.id}/costing`),
    enabled: !!product && tab === "costing",
  });

  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={product ? product.name : t("products.add")}
      footer={
        editable && tab === "details" ? (
          <>
            <Button onClick={onClose}>{t("common.cancel")}</Button>
            <Button variant="primary" busy={save.isPending} disabled={!f.name.trim()} onClick={() => save.mutate(undefined)}>
              {t("common.save")}
            </Button>
          </>
        ) : null
      }
    >
      {product ? (
        <Tabs
          className="-mx-5 -mt-4 mb-4 px-3"
          value={tab}
          onChange={setTab}
          items={[
            { key: "details", label: t("common.details") },
            { key: "history", label: t("products.priceHistory") },
            ...(product.product_type === "menu_item" ? [{ key: "costing" as const, label: t("products.costing") }] : []),
          ]}
        />
      ) : null}
      {tab === "details" ? (
        <fieldset disabled={!editable} className="flex flex-col gap-4">
          <FormGrid>
            <Field label={t("common.name")} required>
              {(id) => <Input id={id} value={f.name} onChange={(e) => set("name", e.target.value)} />}
            </Field>
            <Field label={t("products.localName")} hint={t("products.localNameHint")}>
              {(id) => <Input id={id} value={f.local_name} onChange={(e) => set("local_name", e.target.value)} />}
            </Field>
            {!product ? (
              <Field label={t("products.type")}>
                {(id) => (
                  <Select id={id} value={f.product_type} onChange={(e) => set("product_type", e.target.value as Product["product_type"])}>
                    {TYPES.map((x) => (
                      <option key={x} value={x}>
                        {t(`products.types.${x}`)}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            ) : null}
            <Field label={t("common.category")}>
              {(id) => (
                <Select id={id} value={f.category_id} onChange={(e) => set("category_id", e.target.value)}>
                  <option value="">{t("common.none")}</option>
                  {refs.categories.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            {!product ? (
              <>
                <Field label={t("common.unit")}>
                  {(id) => (
                    <Select id={id} value={f.unit_code} onChange={(e) => set("unit_code", e.target.value)}>
                      {refs.units.map((u) => (
                        <option key={u.code} value={u.code}>
                          {u.name}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
                <Field label={t("products.sku")} hint={t("products.skuHint")}>
                  {(id) => <Input id={id} value={f.sku} onChange={(e) => set("sku", e.target.value)} />}
                </Field>
                <Field label={t("products.barcode")}>
                  {(id) => <Input id={id} value={f.barcode} inputMode="numeric" onChange={(e) => set("barcode", e.target.value)} />}
                </Field>
              </>
            ) : null}
          </FormGrid>

          {f.product_type !== "ingredient" ? (
            <FormGrid cols={3}>
              <Field label={t("products.sellingPrice")} required>
                {(id) => <Input id={id} inputMode="decimal" value={f.selling_price} onChange={(e) => set("selling_price", decimalInput(e.target.value))} />}
              </Field>
              <Field label={t("products.mrp")}>
                {(id) => <Input id={id} inputMode="decimal" value={f.mrp} onChange={(e) => set("mrp", decimalInput(e.target.value))} />}
              </Field>
              <Field label={t("products.minPrice")} hint={t("products.minPriceHint")}>
                {(id) => <Input id={id} inputMode="decimal" value={f.min_selling_price} onChange={(e) => set("min_selling_price", decimalInput(e.target.value))} />}
              </Field>
            </FormGrid>
          ) : null}
          {priceChanged ? (
            <Field label={t("products.priceReason")} hint={t("products.priceReasonHint")}>
              {(id) => <Input id={id} value={f.price_change_reason} onChange={(e) => set("price_change_reason", e.target.value)} />}
            </Field>
          ) : null}

          <FormGrid cols={3}>
            <Field label={t("products.gstRate")}>
              {(id) => (
                <Select id={id} value={f.tax_rate_code} onChange={(e) => set("tax_rate_code", e.target.value)}>
                  <option value="">{t("common.none")}</option>
                  {refs.rates.map((r) => (
                    <option key={r.code} value={r.code}>
                      {r.name} ({number(r.rate_pct)}%)
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label={t("products.hsn")}>
              {(id) => <Input id={id} value={f.hsn_code} onChange={(e) => set("hsn_code", e.target.value)} />}
            </Field>
            <Field label={t("products.standardCost")} hint={t("products.standardCostHint")}>
              {(id) => <Input id={id} inputMode="decimal" value={f.standard_cost} onChange={(e) => set("standard_cost", decimalInput(e.target.value))} />}
            </Field>
          </FormGrid>
          <div className="flex flex-wrap gap-x-6 gap-y-2">
            <Check label={t("products.priceIncludesTax")} checked={f.price_includes_tax} onChange={(v) => set("price_includes_tax", v)} />
            {!product ? <Check label={t("products.trackInventory")} checked={f.track_inventory} onChange={(v) => set("track_inventory", v)} /> : null}
            {!product ? <Check label={t("products.isWeighed")} checked={f.is_weighed} onChange={(v) => set("is_weighed", v)} /> : null}
          </div>
          {f.track_inventory ? (
            <FormGrid>
              <Field label={t("products.reorderPoint")} hint={t("products.reorderPointHint")}>
                {(id) => <Input id={id} inputMode="decimal" value={f.reorder_point} onChange={(e) => set("reorder_point", decimalInput(e.target.value))} />}
              </Field>
              <Field label={t("products.safetyStock")}>
                {(id) => <Input id={id} inputMode="decimal" value={f.safety_stock} onChange={(e) => set("safety_stock", decimalInput(e.target.value))} />}
              </Field>
            </FormGrid>
          ) : null}
          {product ? (
            <Field label={t("common.status")}>
              {(id) => (
                <Select id={id} value={f.status} onChange={(e) => set("status", e.target.value)}>
                  {["active", "inactive", "discontinued"].map((s) => (
                    <option key={s} value={s}>
                      {t(`products.status.${s}`)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
          {save.isError ? <ErrorNote error={save.error} /> : null}
        </fieldset>
      ) : tab === "history" ? (
        <QueryState q={history}>
          <DataTable
            rows={history.data ?? []}
            rowKey={(r) => r.id}
            columns={[
              { key: "when", header: t("common.date"), cell: (r) => dateTime(r.changed_at) },
              { key: "type", header: t("products.priceType"), cell: (r) => r.price_type.replace(/_/g, " ") },
              { key: "old", header: t("products.oldPrice"), align: "right", cell: (r) => (r.old_value ? money(r.old_value, true) : "—") },
              { key: "new", header: t("products.newPrice"), align: "right", cell: (r) => money(r.new_value, true) },
              { key: "reason", header: t("common.reason"), cell: (r) => r.reason ?? "—" },
            ]}
          />
        </QueryState>
      ) : (
        <QueryState q={costing}>
          {costing.data?.has_recipe ? (
            <div className="flex flex-col gap-3">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                {(["net_price_excl_tax", "cost_per_portion", "contribution_per_portion", "food_cost_pct"] as const).map((k) => (
                  <div key={k}>
                    <p className="text-sm text-muted">{t(`products.costingFields.${k}`)}</p>
                    <p className="font-figure text-xl">{k === "food_cost_pct" ? `${number(costing.data[k] as string)}%` : <Money v={costing.data[k] as string} paise />}</p>
                  </div>
                ))}
              </div>
              <DataTable
                dense
                rows={costing.data.lines ?? []}
                rowKey={(r) => r.name}
                columns={[
                  { key: "n", header: t("products.ingredient"), cell: (r) => r.name },
                  { key: "q", header: t("common.quantity"), align: "right", cell: (r) => qty(r.qty, r.unit_code) },
                  { key: "c", header: t("products.cost"), align: "right", cell: (r) => money(r.cost, true) },
                  { key: "s", header: t("products.costSource"), cell: (r) => <span className="text-sm text-muted">{r.cost_source.replace(/_/g, " ")}</span> },
                ]}
              />
              <p className="text-sm text-muted">{String(costing.data.basis ?? "")}</p>
            </div>
          ) : (
            <Empty title={t("products.noRecipe")}>{t("products.noRecipeHint")}</Empty>
          )}
        </QueryState>
      )}
    </Dialog>
  );
}
