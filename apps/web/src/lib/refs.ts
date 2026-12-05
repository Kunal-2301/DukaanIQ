"use client";

/* Reference lists used across pages (categories, units, GST rates, suppliers), cached for the session. */

import { useQuery } from "@tanstack/react-query";
import { get, type Page } from "./api";

export type Category = { id: string; name: string; parent_id?: string | null };
export type Unit = { code: string; name: string; allows_fraction: boolean };
export type Rate = { code: string; name: string; rate_pct: string };
export type SupplierRef = { id: string; name: string; lead_time_days: number; payment_terms_days: number; is_active: boolean };
export type ProductRef = { id: string; name: string; sku: string; unit_code: string; product_type: string; avg_cost: string | null; standard_cost: string | null };

export function useCatalogueRefs() {
  const categories = useQuery({ queryKey: ["categories"], queryFn: () => get<Category[]>("/categories"), staleTime: 5 * 60_000 });
  const units = useQuery({ queryKey: ["units"], queryFn: () => get<Unit[]>("/units"), staleTime: 60 * 60_000 });
  const rates = useQuery({ queryKey: ["tax-rates"], queryFn: () => get<Rate[]>("/tax/rates", undefined, { noStore: true }), staleTime: 60 * 60_000 });
  return { categories: categories.data ?? [], units: units.data ?? [], rates: rates.data ?? [] };
}

export function useSupplierRefs() {
  return useQuery({
    queryKey: ["suppliers", "refs"],
    queryFn: async () => (await get<Page<SupplierRef>>("/suppliers", { limit: 500, sort: "name" })).items,
    staleTime: 5 * 60_000,
  });
}

/** Products that can be stocked or bought (not menu items or variant parents). */
export function useStockProducts() {
  return useQuery({
    queryKey: ["products", "stockable"],
    queryFn: async () =>
      (await get<Page<ProductRef>>("/products", { limit: 500, status: "active", sort: "name" })).items.filter(
        (p) => p.product_type === "standard" || p.product_type === "ingredient",
      ),
    staleTime: 60_000,
  });
}
