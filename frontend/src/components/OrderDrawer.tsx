import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, type OrderDetail } from "../lib/api";
import { day } from "../lib/format";
import { OrderDetailBody } from "./OrderDetail";

export function OrderDrawer({ orderKey, qs, onClose }: { orderKey: string; qs: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["order", orderKey, qs], queryFn: ({ signal }) => api.order(orderKey, qs, signal) });
  const closeBtn = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    closeBtn.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const o: OrderDetail | undefined = q.data;
  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true" aria-label="Order details">
      <button type="button" aria-label="Close details" className="absolute inset-0 cursor-default bg-black/30" onClick={onClose} />
      <div className="relative flex h-full w-full max-w-xl flex-col overflow-y-auto bg-surface shadow-2xl">
        <div className="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-line bg-surface px-5 py-4">
          <div className="min-w-0">
            <div className="text-xs text-ink-2">{o ? day(o.ist_date) : ""}</div>
            <h2 className="text-base font-semibold text-ink">{o?.company_name ?? "Loading…"}</h2>
            {o?.headline && <p className="mt-0.5 text-xs text-ink-2">{o.headline}</p>}
          </div>
          <button ref={closeBtn} type="button" onClick={onClose} className="rounded-md border border-line px-2 py-1 text-xs text-ink hover:bg-hover">
            Close
          </button>
        </div>

        {q.isError && <p className="p-5 text-sm text-[color:var(--status-critical)]">Could not load this order: {String(q.error)}</p>}

        {o && <OrderDetailBody o={o} />}
      </div>
    </div>
  );
}
