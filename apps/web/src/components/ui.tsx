"use client";

/* Small component kit. Borders over shadows; 6px radius on controls, 10px on panels; ink for primary actions;
   marigold only for the money action at the counter. */

import {
  forwardRef,
  useEffect,
  useId,
  useRef,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";
import { X } from "lucide-react";
import { useT } from "@/lib/i18n";

export function cx(...c: (string | false | null | undefined)[]): string {
  return c.filter(Boolean).join(" ");
}

/* ---------------------------------------------------------------- buttons */

type Variant = "primary" | "secondary" | "ghost" | "danger" | "charge";
type Size = "sm" | "md" | "lg" | "xl";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-ink text-paper hover:bg-ink-soft border border-ink",
  secondary: "bg-paper text-ink border border-rule hover:border-ink/40 hover:bg-canvas",
  ghost: "bg-transparent text-ink border border-transparent hover:bg-sunk",
  danger: "bg-paper text-khata border border-khata/40 hover:bg-khata-wash",
  charge: "bg-marigold text-ink border border-marigold-deep hover:bg-marigold-deep font-figure",
};
const SIZES: Record<Size, string> = {
  sm: "h-8 px-3 text-sm gap-1.5",
  md: "h-10 px-4 gap-2",
  lg: "h-12 px-5 text-base gap-2",
  xl: "h-16 px-6 text-xl gap-3",
};

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: Size; busy?: boolean };

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", busy, className, children, disabled, type = "button", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      className={cx(
        "inline-flex select-none items-center justify-center whitespace-nowrap rounded-[var(--radius-ctl)] font-medium",
        "transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        VARIANTS[variant],
        SIZES[size],
        className,
      )}
      {...rest}
    >
      {busy ? <Spinner /> : null}
      {children}
    </button>
  );
});

export function Spinner({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cx("inline-block size-4 animate-spin rounded-full border-2 border-current border-r-transparent", className)}
    />
  );
}

/* ---------------------------------------------------------------- form fields */

/** A default utility that yields when the caller's className already sets the same property (Tailwind classes of one
    property conflict by stylesheet order, not by the order they are listed in). */
const unless = (className: string | undefined, re: RegExp, fallback: string) => (re.test(className ?? "") ? "" : fallback);
/** Controls fill their container unless the caller sets a width (w-auto, w-40, ...). */
const width = (className?: string) => unless(className, /(^|\s)(max-sm:|sm:)?w-/, "w-full");

const control =
  "rounded-[var(--radius-ctl)] border border-rule bg-paper px-3 text-ink placeholder:text-muted/70 " +
  "focus:border-ink focus:outline-none disabled:bg-canvas disabled:text-muted aria-[invalid=true]:border-khata";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Input(
  { className, ...rest },
  ref,
) {
  return <input ref={ref} className={cx(control, width(className), "h-10", className)} {...rest} />;
});

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(function Select(
  { className, children, ...rest },
  ref,
) {
  return (
    <select ref={ref} className={cx(control, width(className), "h-10 pr-8", className)} {...rest}>
      {children}
    </select>
  );
});

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(function Textarea(
  { className, ...rest },
  ref,
) {
  return <textarea ref={ref} className={cx(control, width(className), unless(className, /(^|\s)min-h-/, "min-h-20"), "py-2", className)} {...rest} />;
});

/** Label + control + hint/error. The control is the single child; it receives the generated id. */
export function Field({
  label,
  hint,
  error,
  children,
  className,
  required,
}: {
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  children: (id: string) => ReactNode;
  className?: string;
  required?: boolean;
}) {
  const id = useId();
  return (
    <div className={cx("flex flex-col gap-1.5", className)}>
      <label htmlFor={id} className="text-sm font-medium text-ink">
        {label}
        {required ? <span className="text-khata"> *</span> : null}
      </label>
      {children(id)}
      {error ? (
        <p className="text-sm text-khata" role="alert">
          {error}
        </p>
      ) : hint ? (
        <p className="text-sm text-muted">{hint}</p>
      ) : null}
    </div>
  );
}

export function Check({
  label,
  checked,
  onChange,
  disabled,
}: {
  label: ReactNode;
  checked: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label className="inline-flex cursor-pointer items-center gap-2 text-sm">
      <input
        type="checkbox"
        className="size-4 accent-ink"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      {label}
    </label>
  );
}

/* ---------------------------------------------------------------- surfaces */

export function Panel({
  title,
  actions,
  children,
  className,
  bodyClassName,
  id,
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
  id?: string;
}) {
  return (
    <section id={id} className={cx("rounded-[var(--radius-panel)] border border-rule bg-paper", className)}>
      {title || actions ? (
        <header className="flex min-h-12 flex-wrap items-center justify-between gap-2 border-b border-rule px-4 py-2">
          {title ? <h2 className="font-heading text-[17px]">{title}</h2> : <span />}
          {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
        </header>
      ) : null}
      <div className={cx(unless(bodyClassName, /(^|\s)p-\d/, "p-4"), bodyClassName)}>{children}</div>
    </section>
  );
}

export function PageHeader({ title, sub, actions }: { title: ReactNode; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="font-heading text-[28px] leading-tight">{title}</h1>
        {sub ? <p className="mt-1 max-w-[70ch] text-muted">{sub}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

type Tone = "neutral" | "good" | "warn" | "bad" | "info" | "accent";
const TONES: Record<Tone, string> = {
  neutral: "bg-sunk text-ink-soft",
  good: "bg-leaf-wash text-leaf",
  warn: "bg-amber-wash text-amber",
  bad: "bg-khata-wash text-khata",
  info: "bg-canvas text-ink border border-rule",
  accent: "bg-marigold-wash text-ink",
};

export function Badge({ tone = "neutral", children, className }: { tone?: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={cx("inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[13px] font-medium", TONES[tone], className)}>
      {children}
    </span>
  );
}

/** A figure with its label and an optional comparison line. */
export function Stat({
  label,
  value,
  note,
  tone,
  className,
}: {
  label: ReactNode;
  value: ReactNode;
  note?: ReactNode;
  tone?: "good" | "bad" | "neutral";
  className?: string;
}) {
  return (
    <div className={cx("min-w-0", className)}>
      <div className="text-sm text-muted">{label}</div>
      <div className="font-figure mt-0.5 truncate text-[length:var(--text-figure)] leading-[var(--text-figure--line-height)]">
        {value}
      </div>
      {note ? (
        <div className={cx("mt-1 text-sm", tone === "good" ? "text-leaf" : tone === "bad" ? "text-khata" : "text-muted")}>
          {note}
        </div>
      ) : null}
    </div>
  );
}

/* ---------------------------------------------------------------- tabs */

export function Tabs<K extends string>({
  value,
  onChange,
  items,
  className,
}: {
  value: K;
  onChange: (k: K) => void;
  items: { key: K; label: ReactNode; count?: number }[];
  className?: string;
}) {
  // arrow keys move between tabs (and select them); only the selected tab is in the Tab order
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = items.findIndex((it) => it.key === value);
    const next =
      e.key === "ArrowRight" ? (i + 1) % items.length
      : e.key === "ArrowLeft" ? (i - 1 + items.length) % items.length
      : e.key === "Home" ? 0
      : e.key === "End" ? items.length - 1
      : -1;
    if (next < 0 || !items.length) return;
    e.preventDefault();
    onChange(items[next].key);
    e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  };
  return (
    <div role="tablist" onKeyDown={onKeyDown} className={cx("flex gap-1 overflow-x-auto border-b border-rule", className)}>
      {items.map((it) => (
        <button
          key={it.key}
          role="tab"
          type="button"
          aria-selected={value === it.key}
          tabIndex={value === it.key ? 0 : -1}
          onClick={() => onChange(it.key)}
          className={cx(
            "-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-[15px]",
            value === it.key ? "border-ink font-semibold text-ink" : "border-transparent text-muted hover:text-ink",
          )}
        >
          {it.label}
          {it.count !== undefined ? <span className="ml-1.5 text-sm text-muted tnum">{it.count}</span> : null}
        </button>
      ))}
    </div>
  );
}

/* ---------------------------------------------------------------- dialog */

/** Modal dialog on the native <dialog> element (focus trap, Escape, backdrop). On phones it fills the screen. */
export function Dialog({
  open,
  onClose,
  title,
  children,
  footer,
  wide,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  // closing because `open` turned false is not the user closing it: don't report it (another dialog may be opening)
  const closingFromProp = useRef(false);
  const t = useT();
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) {
      closingFromProp.current = true;
      d.close();
    }
  }, [open]);
  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      onClose={() => {
        if (closingFromProp.current) closingFromProp.current = false;
        else onClose();
      }}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className={cx(
        "m-auto w-full max-w-none rounded-none border-0 bg-paper p-0 text-ink backdrop:bg-ink/40",
        "max-sm:h-dvh max-sm:max-h-none sm:max-h-[90dvh] sm:rounded-[var(--radius-panel)] sm:border sm:border-rule",
        wide ? "sm:max-w-3xl" : "sm:max-w-lg",
      )}
    >
      {open ? (
        <div className="flex max-h-[inherit] flex-col max-sm:h-full">
          <header className="flex items-center justify-between gap-3 border-b border-rule px-5 py-3">
            <h2 id={titleId} className="font-heading text-lg">
              {title}
            </h2>
            <Button variant="ghost" size="sm" onClick={onClose} aria-label={t("common.close")}>
              <X className="size-4" />
            </Button>
          </header>
          <div className="flex-1 overflow-y-auto px-5 py-4">{children}</div>
          {footer ? <footer className="flex flex-wrap justify-end gap-2 border-t border-rule px-5 py-3">{footer}</footer> : null}
        </div>
      ) : null}
    </dialog>
  );
}
