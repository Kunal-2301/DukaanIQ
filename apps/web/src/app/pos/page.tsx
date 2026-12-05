"use client";

import Link from "next/link";
import { memo, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import {
  Banknote,
  CloudOff,
  CreditCard,
  LayoutDashboard,
  LogOut,
  Minus,
  NotebookPen,
  Plus,
  Printer,
  RefreshCw,
  Search,
  Smartphone,
  SplitSquareHorizontal,
  Star,
  Trash2,
  User,
  Wifi,
} from "lucide-react";
import { ErrorNote, Loading } from "@/components/data";
import { Badge, Button, Dialog, Field, Input, Select, cx } from "@/components/ui";
import { ApiError, api, get, post } from "@/lib/api";
import { AuthGate, signOut, useCan, useOrg } from "@/lib/auth";
import { dateTime, money } from "@/lib/format";
import { useMinute, useResetOn } from "@/lib/hooks";
import { LANGS, useI18n, useT } from "@/lib/i18n";
import { printText } from "@/lib/print";
import { session } from "@/lib/session";
import {
  loadCached,
  maxPoints,
  offersFor,
  offlineReceipt,
  pointsValue,
  priceBill,
  refresh,
  submitBill,
  syncOutbox,
  type AppliedOffer,
  type BillInput,
  type CartLine,
  type Channel,
  type Payment,
  type PosData,
  type PosLoyalty,
  type PosProduct,
  type SaleOut,
} from "@/lib/pos/engine";
import { counts, list as listOutbox, retry as retryOutbox, subscribe as subscribeOutbox, type QueuedSale } from "@/lib/pos/queue";
import { paiseToString, toScaled } from "@/lib/pos/totals";

/* ------------------------------------------------------------------ hooks */

function useOnline(): boolean {
  return useSyncExternalStore(
    (cb) => {
      window.addEventListener("online", cb);
      window.addEventListener("offline", cb);
      return () => {
        window.removeEventListener("online", cb);
        window.removeEventListener("offline", cb);
      };
    },
    () => navigator.onLine,
    () => true,
  );
}

function useOutbox() {
  const [c, setC] = useState({ pending: 0, failed: 0 });
  useEffect(() => {
    const load = () => counts().then(setC).catch(() => undefined);
    load();
    return subscribeOutbox(load);
  }, []);
  return c;
}

/** Counter data: the device's copy at once, then the server's when reachable. */
function usePosData(orgId: string, storeId: string, online: boolean) {
  const [data, setData] = useState<PosData | undefined>();
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const load = useCallback(
    () =>
      refresh(orgId, storeId)
        .then(
          (d) => {
            setData(d);
            setError(null);
          },
          (e: unknown) => setError(e),
        )
        .finally(() => setLoading(false)),
    [orgId, storeId],
  );
  useEffect(() => {
    let alive = true;
    loadCached(orgId, storeId).then((c) => {
      if (alive && c) {
        setData((d) => d ?? c);
        setLoading(false);
      }
    });
    load();
    return () => {
      alive = false;
    };
  }, [orgId, storeId, load]);
  useEffect(() => {
    if (online) load();
  }, [online, load]);
  return { data, error, loading, reload: load };
}

/* ------------------------------------------------------------------ helpers */

function addQty(q: string, d: number, weighed: boolean): string {
  const n = Math.round((Number(q) + d) * 1000) / 1000;
  return String(Math.max(0, weighed ? n : Math.round(n)));
}

function rupees(p: bigint): string {
  return money(paiseToString(p), p % 100n !== 0n);
}

const CHANNELS: Record<string, Channel[]> = {
  qsr: ["counter", "takeaway", "delivery", "dine_in"],
  restaurant: ["dine_in", "takeaway", "delivery", "counter"],
  kirana: ["counter", "delivery"],
  retail: ["counter", "delivery"],
};

/* ------------------------------------------------------------------ page */

export default function PosPage() {
  // start loading products and prices while the sign-in is checked: one round trip less on a phone's first visit
  useEffect(() => {
    const org = session.orgId();
    const store = session.storeId();
    if (session.isSignedIn() && org && store) refresh(org, store).catch(() => undefined);
  }, []);
  return (
    <AuthGate>
      <Pos />
    </AuthGate>
  );
}

function Pos() {
  const t = useT();
  const online = useOnline();
  const orgId = session.orgId() ?? "";
  const storeId = session.storeId() ?? "";
  const { can } = useCan();
  const org = useOrg().data;
  const pos = usePosData(orgId, storeId, online);
  const outbox = useOutbox();

  const [cart, setCart] = useState<CartLine[]>([]);
  const [discount, setDiscount] = useState("0");
  const [picked, setChannel] = useState<Channel | null>(null);
  const [customer, setCustomer] = useState<{ phone: string; name: string }>({ phone: "", name: "" });
  const [member, setMember] = useState<{ phone: string; points: number } | null>(null); // points looked up online
  const [points, setPoints] = useState(0);
  const [dialog, setDialog] = useState<
    null | "pay" | "discount" | "customer" | "points" | "outbox" | "register" | "bill" | { qty: number }
  >(null);
  const [result, setResult] = useState<null | { res: Awaited<ReturnType<typeof submitBill>>; bill: BillInput; receipt?: string }>(null);

  const channels = CHANNELS[org?.business_type ?? "qsr"] ?? CHANNELS.qsr;
  const channel: Channel = picked && channels.includes(picked) ? picked : channels[0];

  // send queued bills when the connection returns, and every 30 s while any wait
  useEffect(() => {
    if (!online) return;
    syncOutbox().catch(() => undefined);
    const id = setInterval(() => {
      counts().then((c) => {
        if (c.pending) syncOutbox().catch(() => undefined);
      });
    }, 30_000);
    return () => clearInterval(id);
  }, [online]);

  // running offers apply by themselves (re-checked every minute: happy hours start and end)
  const minute = useMinute();
  const offers = useMemo(() => offersFor(cart, pos.data, new Date(minute * 60_000)), [cart, pos.data, minute]);
  const loyalty = pos.data?.offers?.loyalty;
  const beforePoints = useMemo(() => priceBill(cart, pos.data?.tax, discount, offers), [cart, pos.data?.tax, discount, offers]);
  // points need the server (it checks and locks the balance), so they are offered only online
  const balance = online && member && member.phone === customer.phone ? member.points : null;
  const pointsMax = balance !== null ? maxPoints(balance, loyalty, beforePoints) : 0;
  const usedPoints = Math.min(points, pointsMax);
  const pointsPaise = pointsValue(usedPoints, loyalty);
  const priced = useMemo(
    () => priceBill(cart, pos.data?.tax, discount, offers, pointsPaise),
    [cart, pos.data?.tax, discount, offers, pointsPaise],
  );

  const lookUp = (phone: string) => {
    setMember(null);
    setPoints(0);
    if (!phone || !online || !loyalty?.enabled) return;
    get<{ loyalty_points: number }>("/pos/customer", { phone }).then(
      (c) => setMember({ phone, points: c.loyalty_points }),
      (e: unknown) => setMember(e instanceof ApiError && e.status === 404 ? { phone, points: 0 } : null),
    );
  };

  const add = useCallback((p: PosProduct, qty = "1") => {
    setCart((c) => {
      const i = c.findIndex((l) => l.product.id === p.id);
      if (i < 0) return [...c, { product: p, qty }];
      const next = [...c];
      next[i] = { ...next[i], qty: addQty(next[i].qty, Number(qty), p.is_weighed) };
      return next;
    });
  }, []);
  const setQty = (i: number, qty: string) =>
    setCart((c) => (Number(qty) <= 0 ? c.filter((_, j) => j !== i) : c.map((l, j) => (j === i ? { ...l, qty } : l))));

  const clear = () => {
    setCart([]);
    setDiscount("0");
    setCustomer({ phone: "", name: "" });
    setMember(null);
    setPoints(0);
    setChannel(null);
  };

  if (!can("sales.create")) {
    return (
      <div className="mx-auto max-w-md p-8">
        <ErrorNote error={new ApiError(403, "forbidden", "")} />
      </div>
    );
  }

  const count = cart.length;
  const billPanel = (
    <BillPanel
      cart={cart}
      priced={priced}
      offers={offers}
      points={usedPoints}
      pointsPaise={pointsPaise}
      balance={loyalty?.enabled ? balance : null}
      onPoints={pointsMax > 0 ? () => setDialog("points") : undefined}
      discount={discount}
      channel={channel}
      channels={channels}
      customer={customer}
      onChannel={setChannel}
      onQty={setQty}
      onEditQty={(i) => setDialog({ qty: i })}
      onDiscount={() => setDialog("discount")}
      onCustomer={() => setDialog("customer")}
      onClear={clear}
      onCharge={() => setDialog("pay")}
      gstRegular={pos.data?.tax.gst_status === "regular"}
    />
  );

  return (
    <div className="flex h-dvh flex-col bg-canvas">
      <TopBar
        online={online}
        outbox={outbox}
        storeName={pos.data?.store.name}
        stale={pos.data && pos.error ? pos.data.fetched_at : null}
        onOutbox={() => setDialog("outbox")}
        onRegister={() => setDialog("register")}
        onReload={pos.reload}
      />

      <main className="flex min-h-0 flex-1 flex-col">
        <h1 className="sr-only">{t("nav.pos")}</h1>
        {pos.loading && !pos.data ? (
          <div className="p-6">
            <Loading rows={6} />
          </div>
        ) : !pos.data ? (
          <div className="mx-auto max-w-lg p-6">
            <ErrorNote error={pos.error} onRetry={pos.reload} />
            <p className="mt-3 text-sm text-muted">{t("pos.needsFirstLoad")}</p>
          </div>
        ) : (
          <div className="flex min-h-0 flex-1">
            <ProductPane data={pos.data} cart={cart} onAdd={add} setDialog={setDialog} />
            <aside aria-label={t("pos.bill")} className="hidden w-[420px] shrink-0 border-l border-rule bg-paper lg:flex lg:flex-col">
              {billPanel}
            </aside>
          </div>
        )}

        {/* phones and portrait tablets: the bill opens over the products */}
        {pos.data ? (
          <div className="border-t border-rule bg-paper p-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] lg:hidden">
            <Button variant={count ? "charge" : "secondary"} size="lg" className="w-full justify-between" onClick={() => setDialog("bill")} disabled={!count}>
              <span>{t("pos.viewBill", { count })}</span>
              <span className="font-figure text-xl">{rupees(priced.grandTotal)}</span>
            </Button>
          </div>
        ) : null}
      </main>
      <Dialog open={dialog === "bill"} onClose={() => setDialog(null)} title={t("pos.bill")}>
        <div className="-mx-5 -my-4 flex h-[calc(100dvh-7.5rem)] flex-col sm:h-[70dvh]">{billPanel}</div>
      </Dialog>

      {pos.data ? (
        <>
          <PayDialog
            open={dialog === "pay"}
            total={priced.grandTotal}
            customer={customer}
            onCustomer={setCustomer}
            onClose={() => setDialog(null)}
            onPaid={async (payments) => {
              const bill: BillInput = {
                lines: cart,
                payments,
                billDiscount: discount,
                offers,
                points: usedPoints,
                channel,
                customer: customer.phone ? customer : undefined,
                registerSessionId: localStorage.getItem(`diq.rs.${storeId}`),
              };
              const res = await submitBill(bill, pos.data!, online);
              const receipt = res.kind === "queued" ? offlineReceipt(bill, pos.data!, org?.name ?? "", res.provisional, priced) : undefined;
              setResult({ res, bill, receipt });
              setDialog(null);
              clear();
            }}
          />
          <DiscountDialog
            open={dialog === "discount"}
            gross={priced.gross}
            value={discount}
            onClose={() => setDialog(null)}
            onSave={(v) => {
              setDiscount(v);
              setDialog(null);
            }}
          />
          <CustomerDialog
            open={dialog === "customer"}
            value={customer}
            onClose={() => setDialog(null)}
            onSave={(c) => {
              setCustomer(c);
              if (c.phone !== member?.phone) lookUp(c.phone);
              setDialog(null);
            }}
          />
          <PointsDialog
            open={dialog === "points"}
            balance={balance ?? 0}
            max={pointsMax}
            value={usedPoints}
            loyalty={loyalty}
            onClose={() => setDialog(null)}
            onSave={(n) => {
              setPoints(n);
              setDialog(null);
            }}
          />
          {typeof dialog === "object" && dialog !== null && "qty" in dialog ? (
            <QtyDialog
              line={cart[dialog.qty]}
              onClose={() => setDialog(null)}
              onSave={(q) => {
                setQty(dialog.qty, q);
                setDialog(null);
              }}
            />
          ) : null}
          <OutboxDialog open={dialog === "outbox"} online={online} onClose={() => setDialog(null)} />
          {can("register.manage") ? <RegisterDialog open={dialog === "register"} storeId={storeId} onClose={() => setDialog(null)} /> : null}
          <ResultDialog result={result} onClose={() => setResult(null)} />
        </>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ top bar */

function TopBar({
  online,
  outbox,
  storeName,
  stale,
  onOutbox,
  onRegister,
  onReload,
}: {
  online: boolean;
  outbox: { pending: number; failed: number };
  storeName?: string;
  stale: string | null;
  onOutbox: () => void;
  onRegister: () => void;
  onReload: () => void;
}) {
  const { t, lang, setLang } = useI18n();
  const { can } = useCan();
  const router = useRouter();
  const qc = useQueryClient();
  const waiting = outbox.pending + outbox.failed;
  return (
    <header className="on-ink flex h-14 shrink-0 items-center gap-2 bg-ink px-2 text-paper sm:px-4">
      {can("analytics.view") ? (
        <Link href="/overview" className="rounded p-2 hover:bg-ink-soft" aria-label={t("pos.dashboard")}>
          <LayoutDashboard className="size-5" />
        </Link>
      ) : null}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src="/icon.svg" alt="" className="size-7 max-sm:hidden" />
      <div className="min-w-0 flex-1">
        <p className="truncate font-heading text-[17px] leading-tight">{storeName ?? t("nav.pos")}</p>
        {stale ? <p className="truncate text-xs text-paper/70">{t("pos.usingSaved")}</p> : null}
      </div>
      <button
        type="button"
        onClick={onOutbox}
        className={cx(
          "flex items-center gap-1.5 rounded-full px-3 py-1 text-sm",
          outbox.failed ? "bg-khata text-paper" : online ? "bg-paper/10 text-paper" : "bg-marigold text-ink",
        )}
      >
        {online ? <Wifi className="size-4" /> : <CloudOff className="size-4" />}
        <span>
          {outbox.failed
            ? t("pos.needsAttention", { count: outbox.failed })
            : waiting
              ? t("pos.waiting", { count: waiting })
              : online
                ? t("pos.online")
                : t("pos.offline")}
        </span>
      </button>
      {can("register.manage") ? (
        <Button variant="ghost" size="sm" className="text-paper hover:bg-ink-soft max-sm:hidden" onClick={onRegister}>
          <Banknote className="size-4" />
          {t("pos.register")}
        </Button>
      ) : null}
      <Button variant="ghost" size="sm" className="text-paper hover:bg-ink-soft" onClick={onReload} aria-label={t("pos.reload")}>
        <RefreshCw className="size-4" />
      </Button>
      <button
        type="button"
        className="rounded px-2 py-1 text-sm hover:bg-ink-soft"
        onClick={() => setLang(lang === "en" ? "hi" : "en")}
        lang={lang === "en" ? "hi" : "en"}
      >
        {LANGS.find((l) => l.code !== lang)?.label}
      </button>
      <Button
        variant="ghost"
        size="sm"
        className="text-paper hover:bg-ink-soft"
        aria-label={t("shell.signOut")}
        onClick={async () => {
          const c = await counts();
          if (c.pending + c.failed && !window.confirm(t("pos.signOutWaiting", { count: c.pending + c.failed }))) return;
          await signOut();
          qc.clear();
          router.replace("/login");
        }}
      >
        <LogOut className="size-4" />
      </Button>
    </header>
  );
}

/* ------------------------------------------------------------------ products */

/* A shop can have thousands of items. The grid shows the first TILES matches (search, scan or a category finds the
   rest; "Show more" adds the next ones), it is memoised so opening a dialog does not touch it, and a tile re-renders
   only when its own quantity changes. Measured on an emulated low-end phone: scripts/low-end-check.mjs. */
const TILES = 120;

const ProductPane = memo(function ProductPane({
  data,
  cart,
  onAdd,
  setDialog,
}: {
  data: PosData;
  cart: CartLine[];
  onAdd: (p: PosProduct, qty?: string) => void;
  setDialog: (d: { qty: number }) => void;
}) {
  const t = useT();
  const [q, setQ] = useState("");
  const [cat, setCat] = useState<string>("all");
  const [limit, setLimit] = useState(TILES);
  useResetOn(`${q}\u0000${cat}`, () => setLimit(TILES));
  const input = useRef<HTMLInputElement>(null);
  const inCart = useMemo(() => new Map(cart.map((l, i) => [l.product.id, { qty: l.qty, i }])), [cart]);
  const usedCats = useMemo(() => {
    const ids = new Set(data.catalogue.map((p) => p.category_id));
    return data.categories.filter((c) => ids.has(c.id)).sort((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name));
  }, [data]);
  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return data.catalogue.filter(
      (p) =>
        (cat === "all" || p.category_id === cat) &&
        (!s || p.name.toLowerCase().includes(s) || p.sku.toLowerCase() === s || (p.local_name ?? "").includes(q.trim()) || p.barcodes.includes(q.trim())),
    );
  }, [data, q, cat]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "/" && document.activeElement?.tagName !== "INPUT") {
        e.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const tap = (p: PosProduct) => {
    if (p.is_weighed) {
      const existing = inCart.get(p.id);
      if (existing) setDialog({ qty: existing.i });
      else {
        onAdd(p, "1");
        setTimeout(() => setDialog({ qty: cart.length }), 0);
      }
      return;
    }
    onAdd(p);
  };
  // tiles get one stable handler that always runs the current `tap`
  const latestTap = useRef(tap);
  useEffect(() => {
    latestTap.current = tap;
  });
  const onTap = useCallback((p: PosProduct) => latestTap.current(p), []);

  return (
    <section className="flex min-w-0 flex-1 flex-col">
      <div className="flex flex-col gap-2 border-b border-rule bg-paper p-3">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const code = q.trim();
            if (!code) return;
            // a scanner types the barcode and Enter: exact barcode or SKU first, else the only match
            const exact = data.catalogue.find((p) => p.barcodes.includes(code) || p.sku.toLowerCase() === code.toLowerCase());
            const pick = exact ?? (shown.length === 1 ? shown[0] : undefined);
            if (pick) {
              tap(pick);
              setQ("");
            }
          }}
          className="relative"
        >
          <Search className="pointer-events-none absolute left-3 top-1/2 size-5 -translate-y-1/2 text-muted" />
          <Input
            ref={input}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t("pos.searchPlaceholder")}
            aria-label={t("pos.search")}
            className="h-12 pl-10 text-base"
            autoComplete="off"
            inputMode="search"
          />
        </form>
        <div className="-mx-3 flex gap-1.5 overflow-x-auto px-3 pb-0.5" role="tablist" aria-label={t("common.category")}>
          {[{ id: "all", name: t("common.all") }, ...usedCats].map((c) => (
            <button
              key={c.id}
              type="button"
              role="tab"
              aria-selected={cat === c.id}
              onClick={() => setCat(c.id)}
              className={cx(
                "h-9 shrink-0 rounded-full border px-3.5 text-[15px]",
                cat === c.id ? "border-ink bg-ink text-paper" : "border-rule bg-paper text-ink hover:border-ink/40",
              )}
            >
              {c.name}
            </button>
          ))}
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {shown.length ? (
          <>
            <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5">
              {shown.slice(0, limit).map((p) => (
                <ProductTile key={p.id} p={p} qty={inCart.get(p.id)?.qty} onTap={onTap} />
              ))}
            </ul>
            {shown.length > limit ? (
              <div className="flex flex-col items-center gap-2 p-4 text-center text-sm text-muted">
                <p>{t("pos.showing", { count: limit, total: shown.length })}</p>
                <Button variant="secondary" onClick={() => setLimit((n) => n + TILES)}>
                  {t("pos.showMore")}
                </Button>
              </div>
            ) : null}
          </>
        ) : (
          <p className="p-6 text-center text-muted">{data.catalogue.length ? t("pos.noMatch") : t("pos.noProducts")}</p>
        )}
      </div>
    </section>
  );
});

const ProductTile = memo(function ProductTile({ p, qty, onTap }: { p: PosProduct; qty: string | undefined; onTap: (p: PosProduct) => void }) {
  const t = useT();
  const out = p.stock_qty !== null && Number(p.stock_qty) <= 0;
  return (
    <li>
      <button
        type="button"
        onClick={() => onTap(p)}
        className={cx(
          "relative flex h-full min-h-[88px] w-full flex-col justify-between gap-2 rounded-[var(--radius-ctl)] border bg-paper p-3 text-left",
          "active:bg-sunk",
          qty ? "border-ink" : "border-rule hover:border-ink/40",
        )}
      >
        <span className="line-clamp-2 font-medium leading-snug">{p.name}</span>
        {p.local_name ? <span className="-mt-1.5 line-clamp-1 text-sm text-muted">{p.local_name}</span> : null}
        <span className="flex items-end justify-between gap-2">
          <span className="font-figure text-lg">
            {money(p.selling_price, Number(p.selling_price) % 1 !== 0)}
            {p.is_weighed ? <span className="font-sans text-sm font-normal text-muted">/{p.unit_code}</span> : null}
          </span>
          {out ? <Badge tone="bad">{t("pos.outOfStock")}</Badge> : null}
        </span>
        {qty ? (
          <span className="absolute -right-1.5 -top-1.5 grid h-6 min-w-6 place-items-center rounded-full bg-ink px-1.5 text-sm font-semibold text-paper tnum">
            {qty}
          </span>
        ) : null}
      </button>
    </li>
  );
});

/* ------------------------------------------------------------------ bill */

function BillPanel({
  cart,
  priced,
  offers,
  points,
  pointsPaise,
  balance,
  onPoints,
  discount,
  channel,
  channels,
  customer,
  gstRegular,
  onChannel,
  onQty,
  onEditQty,
  onDiscount,
  onCustomer,
  onClear,
  onCharge,
}: {
  cart: CartLine[];
  priced: ReturnType<typeof priceBill>;
  offers: AppliedOffer[];
  points: number;
  pointsPaise: bigint;
  balance: number | null; // the customer's points, when known
  onPoints?: () => void; // absent when no points can be used on this bill
  discount: string;
  channel: Channel;
  channels: Channel[];
  customer: { phone: string; name: string };
  gstRegular: boolean;
  onChannel: (c: Channel) => void;
  onQty: (i: number, q: string) => void;
  onEditQty: (i: number) => void;
  onDiscount: () => void;
  onCustomer: () => void;
  onClear: () => void;
  onCharge: () => void;
}) {
  const t = useT();
  const offered = offers.reduce((a, o) => a + (o?.amount ?? 0n), 0n);
  const manual = priced.discount - offered - pointsPaise;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center gap-2 border-b border-rule px-3 py-2">
        <div role="radiogroup" aria-label={t("pos.channel")} className="flex flex-1 gap-1 overflow-x-auto">
          {channels.map((c) => (
            <button
              key={c}
              type="button"
              role="radio"
              aria-checked={channel === c}
              onClick={() => onChannel(c)}
              className={cx(
                "h-8 shrink-0 rounded px-2.5 text-sm",
                channel === c ? "bg-ink text-paper" : "text-ink-soft hover:bg-sunk",
              )}
            >
              {t(`pos.channels.${c}`)}
            </button>
          ))}
        </div>
        {cart.length ? (
          <Button variant="ghost" size="sm" onClick={onClear} aria-label={t("pos.clear")}>
            <Trash2 className="size-4" />
          </Button>
        ) : null}
      </div>

      <div className="khata-margin min-h-0 flex-1 overflow-y-auto">
        {cart.length ? (
          <ol className="khata-lines min-h-full pl-9 pr-3">
            {cart.map((l, i) => (
              <li key={l.product.id} className="flex min-h-[44px] items-center gap-2 border-b border-rule/0 py-1">
                <div className="min-w-0 flex-1">
                  <p className="truncate leading-tight">{l.product.name}</p>
                  <p className="text-xs text-muted tnum">
                    {money(l.product.selling_price, true)}
                    {l.product.is_weighed ? `/${l.product.unit_code}` : ""}
                  </p>
                  {offers[i] ? (
                    <p className="truncate text-xs text-leaf">
                      {offers[i]!.name} <span className="tnum">−{rupees(offers[i]!.amount)}</span>
                    </p>
                  ) : null}
                </div>
                <div className="flex items-center rounded-[var(--radius-ctl)] border border-rule bg-paper">
                  <button
                    type="button"
                    className="grid size-9 place-items-center hover:bg-sunk"
                    aria-label={t("pos.less")}
                    onClick={() => onQty(i, addQty(l.qty, l.product.is_weighed ? -0.25 : -1, l.product.is_weighed))}
                  >
                    <Minus className="size-4" />
                  </button>
                  <button type="button" className="min-w-10 px-1 text-center tnum font-medium" onClick={() => onEditQty(i)}>
                    {l.qty}
                  </button>
                  <button
                    type="button"
                    className="grid size-9 place-items-center hover:bg-sunk"
                    aria-label={t("pos.more")}
                    onClick={() => onQty(i, addQty(l.qty, l.product.is_weighed ? 0.25 : 1, l.product.is_weighed))}
                  >
                    <Plus className="size-4" />
                  </button>
                </div>
                <span className="w-20 text-right tnum font-medium">{rupees(priced.lines[i]?.lineTotal ?? 0n)}</span>
              </li>
            ))}
          </ol>
        ) : (
          <div className="khata-lines h-full pl-9 pr-3 pt-3 text-muted">{t("pos.emptyBill")}</div>
        )}
      </div>

      <div className="border-t border-rule px-3 pb-3 pt-2">
        <div className="mb-2 flex gap-2">
          <Button size="sm" variant="ghost" onClick={onCustomer} className="min-w-0 flex-1 justify-start">
            <User className="size-4" />
            <span className="truncate">{customer.phone ? customer.name || customer.phone : t("pos.addCustomer")}</span>
            {balance !== null && customer.phone ? <span className="shrink-0 text-xs text-muted tnum">{t("pos.pointsBalance", { points: balance })}</span> : null}
          </Button>
          {onPoints ? (
            <Button size="sm" variant="ghost" onClick={onPoints}>
              <Star className="size-4" />
              {points ? t("pos.pointsUsed", { points }) : t("pos.usePoints")}
            </Button>
          ) : null}
          <Button size="sm" variant="ghost" onClick={onDiscount} disabled={!cart.length}>
            {Number(discount) > 0 ? t("pos.discountAmount", { amount: money(discount, true) }) : t("pos.addDiscount")}
          </Button>
        </div>
        <dl className="space-y-0.5 text-sm">
          {offered > 0n ? (
            <div className="flex justify-between text-leaf">
              <dt>{t("pos.offers")}</dt>
              <dd className="tnum">−{rupees(offered)}</dd>
            </div>
          ) : null}
          {pointsPaise > 0n ? (
            <div className="flex justify-between text-muted">
              <dt>{t("pos.pointsLine", { points })}</dt>
              <dd className="tnum">−{rupees(pointsPaise)}</dd>
            </div>
          ) : null}
          {manual > 0n ? (
            <div className="flex justify-between text-muted">
              <dt>{t("pos.discount")}</dt>
              <dd className="tnum">−{rupees(manual)}</dd>
            </div>
          ) : null}
          {gstRegular && priced.tax > 0n ? (
            <div className="flex justify-between text-muted">
              <dt>{t("pos.gstIncluded")}</dt>
              <dd className="tnum">{rupees(priced.tax)}</dd>
            </div>
          ) : null}
          {priced.roundOff !== 0n ? (
            <div className="flex justify-between text-muted">
              <dt>{t("pos.roundOff")}</dt>
              <dd className="tnum">{paiseToString(priced.roundOff)}</dd>
            </div>
          ) : null}
        </dl>
        <div className="mt-1 flex items-baseline justify-between">
          <span className="text-muted">{t("pos.total")}</span>
          <span className="font-figure text-[40px] leading-none">{rupees(priced.grandTotal)}</span>
        </div>
        <Button variant="charge" size="xl" className="mt-3 w-full" disabled={!cart.length || priced.grandTotal < 0n} onClick={onCharge}>
          {t("pos.charge", { amount: rupees(priced.grandTotal) })}
        </Button>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ payment */

const METHODS: { m: Payment["method"]; icon: typeof Banknote }[] = [
  { m: "cash", icon: Banknote },
  { m: "upi", icon: Smartphone },
  { m: "card", icon: CreditCard },
  { m: "credit", icon: NotebookPen },
];

function PayDialog({
  open,
  total,
  customer,
  onCustomer,
  onClose,
  onPaid,
}: {
  open: boolean;
  total: bigint;
  customer: { phone: string; name: string };
  onCustomer: (c: { phone: string; name: string }) => void;
  onClose: () => void;
  onPaid: (p: Payment[]) => Promise<void>;
}) {
  const t = useT();
  const [method, setMethod] = useState<Payment["method"] | "split">("cash");
  const [tendered, setTendered] = useState("");
  const [reference, setReference] = useState("");
  const [split, setSplit] = useState<Payment[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const totalStr = paiseToString(total);

  useResetOn(open ? totalStr : null, () => {
    if (!open) return;
    setMethod("cash");
    setTendered("");
    setReference("");
    setSplit([
      { method: "cash", amount: totalStr },
      { method: "upi", amount: "0.00" },
    ]);
    setError(null);
    setBusy(false);
  });

  const tenderedP = tendered ? toScaled(tendered, 2) : 0n;
  const change = tenderedP - total;
  const splitSum = split.reduce((a, p) => a + toScaled(p.amount || "0", 2), 0n);
  const needsCustomer = method === "credit" || (method === "split" && split.some((p) => p.method === "credit" && Number(p.amount) > 0));
  const valid =
    method === "split"
      ? splitSum === total && (!needsCustomer || customer.phone)
      : method === "cash"
        ? !tendered || tenderedP >= total
        : method === "credit"
          ? !!customer.phone
          : true;

  const payments = (): Payment[] => {
    if (method === "split") return split.filter((p) => Number(p.amount) > 0).map((p) => ({ ...p, amount: Number(p.amount).toFixed(2) }));
    if (method === "cash") return [{ method, amount: totalStr, ...(tendered ? { tendered_amount: Number(tendered).toFixed(2) } : {}) }];
    return [{ method, amount: totalStr, ...(reference ? { reference } : {}) }];
  };

  const quick = useMemo(() => {
    const r = Number(totalStr);
    const set = new Set([Math.ceil(r / 10) * 10, Math.ceil(r / 50) * 50, Math.ceil(r / 100) * 100, Math.ceil(r / 500) * 500, 2000].filter((x) => x >= r));
    return [...set].sort((a, b) => a - b).slice(0, 4);
  }, [totalStr]);

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("pos.payTitle", { amount: rupees(total) })}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button
            variant="charge"
            size="lg"
            busy={busy}
            disabled={!valid}
            onClick={async () => {
              setBusy(true);
              setError(null);
              try {
                await onPaid(payments());
              } catch (e) {
                setError(e);
                setBusy(false);
              }
            }}
          >
            {t("pos.saveBill")}
          </Button>
        </>
      }
    >
      <div role="radiogroup" aria-label={t("pos.method")} className="grid grid-cols-5 gap-1.5">
        {[...METHODS, { m: "split" as const, icon: SplitSquareHorizontal }].map(({ m, icon: Icon }) => (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={method === m}
            onClick={() => setMethod(m)}
            className={cx(
              "flex flex-col items-center gap-1 rounded-[var(--radius-ctl)] border py-2.5 text-sm",
              method === m ? "border-ink bg-ink text-paper" : "border-rule hover:border-ink/40",
            )}
          >
            <Icon className="size-5" />
            {t(`pos.methods.${m}`)}
          </button>
        ))}
      </div>

      <div className="mt-4 flex flex-col gap-3">
        {method === "cash" ? (
          <>
            <Field label={t("pos.tendered")} hint={t("pos.tenderedHint")}>
              {(id) => (
                <Input id={id} inputMode="decimal" value={tendered} onChange={(e) => setTendered(e.target.value.replace(/[^\d.]/g, ""))} className="h-12 text-lg tnum" />
              )}
            </Field>
            <div className="flex flex-wrap gap-2">
              {quick.map((v) => (
                <Button key={v} size="sm" onClick={() => setTendered(String(v))}>
                  {money(v)}
                </Button>
              ))}
            </div>
            {tendered ? (
              <p className={cx("font-figure text-2xl", change < 0n ? "text-khata" : "text-leaf")}>
                {change < 0n ? t("pos.short", { amount: rupees(-change) }) : t("pos.change", { amount: rupees(change) })}
              </p>
            ) : null}
          </>
        ) : null}
        {method === "upi" || method === "card" ? (
          <Field label={t("pos.reference")} hint={method === "card" ? t("pos.cardHint") : t("pos.upiHint")}>
            {(id) => <Input id={id} value={reference} maxLength={60} onChange={(e) => setReference(e.target.value)} />}
          </Field>
        ) : null}
        {needsCustomer ? (
          <div className="rounded-[var(--radius-ctl)] bg-canvas p-3">
            <p className="mb-2 text-sm">{t("pos.creditNeedsCustomer")}</p>
            <div className="grid gap-2 sm:grid-cols-2">
              <Input inputMode="tel" placeholder={t("pos.customerPhone")} value={customer.phone} onChange={(e) => onCustomer({ ...customer, phone: e.target.value })} />
              <Input placeholder={t("pos.customerName")} value={customer.name} onChange={(e) => onCustomer({ ...customer, name: e.target.value })} />
            </div>
          </div>
        ) : null}
        {method === "split" ? (
          <div className="flex flex-col gap-2">
            {split.map((p, i) => (
              <div key={i} className="flex gap-2">
                <Select
                  className="w-36"
                  value={p.method}
                  onChange={(e) => setSplit(split.map((x, j) => (j === i ? { ...x, method: e.target.value as Payment["method"] } : x)))}
                >
                  {METHODS.map(({ m }) => (
                    <option key={m} value={m}>
                      {t(`pos.methods.${m}`)}
                    </option>
                  ))}
                </Select>
                <Input
                  inputMode="decimal"
                  className="tnum"
                  value={p.amount}
                  onChange={(e) => setSplit(split.map((x, j) => (j === i ? { ...x, amount: e.target.value.replace(/[^\d.]/g, "") } : x)))}
                />
                {split.length > 2 ? (
                  <Button variant="ghost" onClick={() => setSplit(split.filter((_, j) => j !== i))} aria-label={t("common.remove")}>
                    <Trash2 className="size-4" />
                  </Button>
                ) : null}
              </div>
            ))}
            <div className="flex items-center justify-between text-sm">
              <Button size="sm" variant="ghost" onClick={() => setSplit([...split, { method: "card", amount: "0" }])}>
                <Plus className="size-4" />
                {t("pos.addPayment")}
              </Button>
              <span className={cx("tnum", splitSum === total ? "text-leaf" : "text-khata")}>
                {splitSum === total ? t("pos.splitOk") : t("pos.splitLeft", { amount: rupees(total - splitSum) })}
              </span>
            </div>
          </div>
        ) : null}
        {error ? <ErrorNote error={error} /> : null}
      </div>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ small dialogs */

function DiscountDialog({ open, gross, value, onClose, onSave }: { open: boolean; gross: bigint; value: string; onClose: () => void; onSave: (v: string) => void }) {
  const t = useT();
  const [mode, setMode] = useState<"amount" | "pct">("amount");
  const [v, setV] = useState("");
  useResetOn(open ? value : null, () => {
    if (!open) return;
    setMode("amount");
    setV(Number(value) > 0 ? value : "");
  });
  const amount = mode === "amount" ? (v ? toScaled(v, 2) : 0n) : (gross * toScaled(v || "0", 2) + 5000n) / 10000n;
  const tooMuch = amount > gross;
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("pos.discountTitle")}
      footer={
        <>
          <Button onClick={() => onSave("0")}>{t("pos.noDiscount")}</Button>
          <Button variant="primary" disabled={tooMuch} onClick={() => onSave(paiseToString(amount))}>
            {t("common.apply")}
          </Button>
        </>
      }
    >
      <div className="mb-3 flex gap-1">
        {(["amount", "pct"] as const).map((m) => (
          <Button key={m} size="sm" variant={mode === m ? "primary" : "secondary"} onClick={() => setMode(m)}>
            {t(`pos.discountMode.${m}`)}
          </Button>
        ))}
      </div>
      <Input inputMode="decimal" autoFocus value={v} onChange={(e) => setV(e.target.value.replace(/[^\d.]/g, ""))} className="h-12 text-lg tnum" />
      <p className={cx("mt-2 text-sm", tooMuch ? "text-khata" : "text-muted")}>
        {tooMuch ? t("pos.discountTooMuch") : t("pos.discountIs", { amount: rupees(amount) })} {t("pos.discountLimitNote")}
      </p>
    </Dialog>
  );
}

function CustomerDialog({
  open,
  value,
  onClose,
  onSave,
}: {
  open: boolean;
  value: { phone: string; name: string };
  onClose: () => void;
  onSave: (c: { phone: string; name: string }) => void;
}) {
  const t = useT();
  const [c, setC] = useState(value);
  useResetOn(open ? value : null, () => {
    if (open) setC(value);
  });
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("pos.customerTitle")}
      footer={
        <>
          <Button onClick={() => onSave({ phone: "", name: "" })}>{t("pos.noCustomer")}</Button>
          <Button variant="primary" disabled={!!c.phone && !/^\+?\d{10,13}$/.test(c.phone.replace(/\s/g, ""))} onClick={() => onSave({ ...c, phone: c.phone.replace(/\s/g, "") })}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-3">
        <Field label={t("pos.customerPhone")} hint={t("pos.customerHint")}>
          {(id) => <Input id={id} inputMode="tel" autoFocus value={c.phone} onChange={(e) => setC({ ...c, phone: e.target.value })} />}
        </Field>
        <Field label={t("pos.customerName")}>{(id) => <Input id={id} value={c.name} onChange={(e) => setC({ ...c, name: e.target.value })} />}</Field>
      </div>
    </Dialog>
  );
}

function PointsDialog({
  open,
  balance,
  max,
  value,
  loyalty,
  onClose,
  onSave,
}: {
  open: boolean;
  balance: number;
  max: number;
  value: number;
  loyalty: PosLoyalty | undefined;
  onClose: () => void;
  onSave: (points: number) => void;
}) {
  const t = useT();
  const [v, setV] = useState("");
  useResetOn(open, () => {
    if (open) setV(String(value || max));
  });
  const n = Number(v || "0");
  const tooMany = n > max;
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("pos.pointsTitle")}
      footer={
        <>
          <Button onClick={() => onSave(0)}>{t("pos.pointsNone")}</Button>
          <Button variant="primary" disabled={tooMany || !Number.isInteger(n)} onClick={() => onSave(n)}>
            {t("common.apply")}
          </Button>
        </>
      }
    >
      <p className="mb-3 text-sm text-muted">{t("pos.pointsHint", { balance, max })}</p>
      <Field label={t("pos.pointsToUse")}>
        {(id) => (
          <Input id={id} inputMode="numeric" autoFocus value={v} onChange={(e) => setV(e.target.value.replace(/\D/g, ""))} className="h-12 text-lg tnum" />
        )}
      </Field>
      <p className={cx("mt-2 text-sm", tooMany ? "text-khata" : "text-muted")}>
        {tooMany ? t("pos.pointsTooMany", { max }) : t("pos.pointsValue", { amount: rupees(pointsValue(n, loyalty)) })}
      </p>
    </Dialog>
  );
}

function QtyDialog({ line, onClose, onSave }: { line?: CartLine; onClose: () => void; onSave: (q: string) => void }) {
  const t = useT();
  const [v, setV] = useState(line?.qty ?? "1");
  useResetOn(line, () => setV(line?.qty ?? "1"));
  if (!line) return null;
  const weighed = line.product.is_weighed;
  const ok = v !== "" && Number(v) >= 0 && (weighed ? /^\d+(\.\d{1,3})?$/.test(v) : /^\d+$/.test(v));
  return (
    <Dialog
      open
      onClose={onClose}
      title={line.product.name}
      footer={
        <>
          <Button variant="danger" onClick={() => onSave("0")}>
            {t("common.remove")}
          </Button>
          <Button variant="primary" disabled={!ok} onClick={() => onSave(String(Number(v)))}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <Field label={weighed ? t("pos.weight", { unit: line.product.unit_code }) : t("common.quantity")}>
        {(id) => (
          <Input id={id} autoFocus inputMode="decimal" value={v} onChange={(e) => setV(e.target.value.replace(/[^\d.]/g, ""))} className="h-14 text-2xl tnum" />
        )}
      </Field>
      {weighed ? (
        <div className="mt-3 flex flex-wrap gap-2">
          {["0.25", "0.5", "1", "2", "5"].map((x) => (
            <Button key={x} size="sm" onClick={() => setV(x)}>
              {x} {line.product.unit_code}
            </Button>
          ))}
        </div>
      ) : null}
      <p className="mt-3 text-sm text-muted">{t("pos.lineAmount", { amount: money(Number(line.product.selling_price) * Number(v || 0), true) })}</p>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ result, outbox, register */

function ResultDialog({
  result,
  onClose,
}: {
  result: null | { res: Awaited<ReturnType<typeof submitBill>>; bill: BillInput; receipt?: string };
  onClose: () => void;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const newBill = useRef<HTMLButtonElement>(null);
  useResetOn(result, () => setError(null));
  useEffect(() => {
    if (!result) return;
    const id = setTimeout(() => newBill.current?.focus(), 50);
    return () => clearTimeout(id);
  }, [result]);
  if (!result) return null;
  const { res } = result;
  const cash = result.bill.payments.find((p) => p.method === "cash" && p.tendered_amount);
  const change = cash ? Number(cash.tendered_amount) - Number(cash.amount) : 0;
  const sale: SaleOut | null = res.kind === "saved" ? res.sale : null;
  return (
    <Dialog
      open
      onClose={onClose}
      title={res.kind === "saved" ? t("pos.saved") : t("pos.savedOffline")}
      footer={
        <>
          <Button
            busy={busy}
            onClick={async () => {
              setBusy(true);
              setError(null);
              try {
                const text = sale
                  ? await api<string>(`/sales/${sale.id}/receipt`, { query: { format: "text", width: 58 } })
                  : (result.receipt ?? "");
                await printText(text);
              } catch (e) {
                setError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            <Printer className="size-4" />
            {t("pos.print")}
          </Button>
          <Button ref={newBill} variant="primary" onClick={onClose}>
            {t("pos.newBill")}
          </Button>
        </>
      }
    >
      <p className="text-muted">{t("pos.billNumber")}</p>
      <p className="font-figure text-2xl">{sale ? sale.bill_number : res.kind === "queued" ? res.provisional : ""}</p>
      <p className="mt-3 text-muted">{t("pos.total")}</p>
      <p className="font-figure text-3xl">{money(sale ? sale.grand_total : res.kind === "queued" ? res.grandTotal : "0", true)}</p>
      {change > 0 ? <p className="mt-3 font-figure text-3xl text-leaf">{t("pos.giveChange", { amount: money(change, change % 1 !== 0) })}</p> : null}
      {res.kind === "queued" ? <p className="mt-3 rounded-[var(--radius-ctl)] bg-marigold-wash p-3">{t("pos.queuedNote")}</p> : null}
      {sale?.replayed ? <p className="mt-3 text-sm text-muted">{t("pos.replayed")}</p> : null}
      {sale?.warnings.length ? (
        <ul className="mt-3 list-disc pl-5 text-sm text-amber">
          {sale.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
      {error ? (
        <div className="mt-3">
          <ErrorNote error={error} />
        </div>
      ) : null}
    </Dialog>
  );
}

function OutboxDialog({ open, online, onClose }: { open: boolean; online: boolean; onClose: () => void }) {
  const t = useT();
  const [rows, setRows] = useState<QueuedSale[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    const load = () => listOutbox().then(setRows);
    load();
    return subscribeOutbox(load);
  }, [open]);
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("pos.outboxTitle")}
      wide
      footer={
        <Button
          variant="primary"
          busy={busy}
          disabled={!online || !rows.some((r) => r.status === "pending")}
          onClick={async () => {
            setBusy(true);
            await syncOutbox().catch(() => undefined);
            setBusy(false);
          }}
        >
          <RefreshCw className="size-4" />
          {t("pos.sendNow")}
        </Button>
      }
    >
      <p className="mb-3 text-muted">{online ? t("pos.outboxOnline") : t("pos.outboxOffline")}</p>
      {rows.length ? (
        <ul className="divide-y divide-rule">
          {rows.map((r) => (
            <li key={r.client_txn_id} className="flex flex-wrap items-center gap-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="font-medium tnum">{r.provisional_bill_number}</p>
                <p className="text-sm text-muted">
                  {dateTime(r.queued_at)} · {money(r.grand_total, true)}
                </p>
                {r.last_error ? (
                  <p className={cx("text-sm", r.status === "failed" ? "text-khata" : "text-muted")}>{r.last_error.message}</p>
                ) : null}
              </div>
              {r.status === "failed" ? (
                <>
                  <Badge tone="bad">{t("pos.refused")}</Badge>
                  <Button size="sm" onClick={() => retryOutbox(r.client_txn_id)}>
                    {t("common.retry")}
                  </Button>
                </>
              ) : (
                <Badge tone="warn">{t("pos.waitingOne")}</Badge>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-muted">{t("pos.outboxEmpty")}</p>
      )}
    </Dialog>
  );
}

type Register = { id: string; name: string; is_active: boolean; open_session_id: string | null };
type RegisterSession = {
  id: string;
  status: string;
  opened_at: string;
  opening_float: string;
  expected_cash: string | null;
  counted_cash: string | null;
  variance: string | null;
  totals: Record<string, string | number | Record<string, { count: number; amount: string }>>;
};

/** The store's registers and, if this device opened one (its session id is kept locally), that session. */
async function registerState(k: string): Promise<{ rs: Register[]; mine: RegisterSession | null }> {
  const rs = await get<Register[]>("/registers");
  const saved = localStorage.getItem(k);
  const open = rs.find((r) => r.open_session_id && r.open_session_id === saved);
  if (open?.open_session_id) return { rs, mine: await get<RegisterSession>(`/register-sessions/${open.open_session_id}`) };
  localStorage.removeItem(k);
  return { rs, mine: null };
}

function RegisterDialog({ open, storeId, onClose }: { open: boolean; storeId: string; onClose: () => void }) {
  const t = useT();
  const k = `diq.rs.${storeId}`;
  const [regs, setRegs] = useState<Register[] | null>(null);
  const [sess, setSess] = useState<RegisterSession | null>(null);
  const [regId, setRegId] = useState("");
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(
    () =>
      registerState(k).then(({ rs, mine }) => {
        setError(null);
        setRegs(rs);
        setSess(mine);
        setRegId((cur) => cur || rs[0]?.id || "");
      }, setError),
    [k],
  );
  useResetOn(open, () => {
    if (open) setAmount("");
  });
  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const run = async (f: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await f();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} title={t("pos.registerTitle")}>
      {!regs && !error ? <Loading rows={2} /> : null}
      {regs && !regs.length ? (
        <div className="flex flex-col gap-3">
          <p className="text-muted">{t("pos.noRegisters")}</p>
          <Button
            variant="primary"
            busy={busy}
            onClick={() =>
              run(async () => {
                await post("/registers", { name: t("pos.defaultRegister") });
                await load();
              })
            }
          >
            {t("pos.createRegister")}
          </Button>
        </div>
      ) : null}
      {regs?.length && !sess ? (
        <div className="flex flex-col gap-3">
          <p className="text-muted">{t("pos.registerClosed")}</p>
          <Field label={t("pos.registerName")}>
            {(id) => (
              <Select id={id} value={regId} onChange={(e) => setRegId(e.target.value)}>
                {regs.map((r) => (
                  <option key={r.id} value={r.id} disabled={!!r.open_session_id}>
                    {r.name}
                    {r.open_session_id ? ` (${t("pos.inUse")})` : ""}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={t("pos.openingFloat")}>
            {(id) => <Input id={id} inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} />}
          </Field>
          <Button
            variant="primary"
            busy={busy}
            disabled={!regId}
            onClick={() =>
              run(async () => {
                const s = await post<RegisterSession>("/register-sessions", { register_id: regId, opening_float: amount || "0" });
                localStorage.setItem(k, s.id);
                setAmount("");
                await load();
              })
            }
          >
            {t("pos.openRegister")}
          </Button>
        </div>
      ) : null}
      {sess ? (
        <div className="flex flex-col gap-3">
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <dt className="text-muted">{t("pos.openedAt")}</dt>
            <dd>{dateTime(sess.opened_at)}</dd>
            <dt className="text-muted">{t("pos.openingFloat")}</dt>
            <dd className="tnum">{money(sess.opening_float, true)}</dd>
            {Object.entries(sess.totals)
              .filter(([key, v]) => typeof v !== "object" && key !== "basis")
              .map(([key, v]) => (
                <FragmentRow key={key} k={key} v={v as string | number} />
              ))}
            {Object.entries((sess.totals.by_method ?? {}) as Record<string, { count: number; amount: string }>).map(([m, v]) => (
              <FragmentRow key={m} k={`method_${m}`} v={v.amount} />
            ))}
          </dl>
          {typeof sess.totals.basis === "string" ? <p className="text-xs text-muted">{sess.totals.basis}</p> : null}
          <Field label={t("pos.countedCash")} hint={t("pos.countedHint")}>
            {(id) => <Input id={id} inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} />}
          </Field>
          <Button
            variant="danger"
            busy={busy}
            disabled={!amount}
            onClick={() =>
              run(async () => {
                const s = await post<RegisterSession>(`/register-sessions/${sess.id}/close`, { counted_cash: amount });
                localStorage.removeItem(k);
                setSess(null);
                window.alert(t("pos.closedVariance", { expected: money(s.expected_cash, true), counted: money(s.counted_cash, true), variance: money(s.variance, true) }));
                await load();
              })
            }
          >
            {t("pos.closeRegister")}
          </Button>
        </div>
      ) : null}
      {error ? (
        <div className="mt-3">
          <ErrorNote error={error} onRetry={load} />
        </div>
      ) : null}
    </Dialog>
  );
}

function FragmentRow({ k, v }: { k: string; v: string | number }) {
  const t = useT();
  const label = k.startsWith("method_") ? t(`pos.methods.${k.slice(7)}`) : t(`pos.totals.${k}`);
  return (
    <>
      <dt className="text-muted">{label.startsWith("pos.") ? k.replace(/_/g, " ") : label}</dt>
      <dd className="tnum">{typeof v === "number" ? v : money(v, true)}</dd>
    </>
  );
}
