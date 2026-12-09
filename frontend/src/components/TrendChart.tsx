import { useMemo } from "react";
import type { SectionId, Summary } from "../lib/api";
import { cr, crTick, count, dayShort, esc, monthLabel, SECTIONS } from "../lib/format";
import type { Metric } from "../lib/filters";
import { useChartColors } from "../lib/theme";
import { EChart, type ChartOption } from "./EChart";
import { DataTable, Swatch } from "./ui";

const SLOT: Record<SectionId, 0 | 1 | 2 | 3> = { government: 0, private: 1, international: 2, mixed: 3 };

function addDays(iso: string, n: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

function addMonths(iso: string, n: number): string {
  const d = new Date(`${iso.slice(0, 7)}-01T00:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() + n);
  return d.toISOString().slice(0, 10);
}

function bucketStart(iso: string, bucket: Summary["bucket"]): string {
  if (bucket === "day") return iso;
  if (bucket === "month") return `${iso.slice(0, 7)}-01`;
  const d = new Date(`${iso}T00:00:00Z`);
  const dow = (d.getUTCDay() + 6) % 7; // Monday = 0
  return addDays(iso, -dow);
}

/** Every bucket from the first to the last, so quiet days read as zero, not as missing. */
export function fillPeriods(seen: string[], bucket: Summary["bucket"], from?: string | null, to?: string | null): string[] {
  if (!seen.length && !(from && to)) return [];
  const sorted = [...seen].sort();
  let cur = bucketStart(from ?? sorted[0], bucket);
  const end = bucketStart(to ?? sorted[sorted.length - 1], bucket);
  const out: string[] = [];
  for (let guard = 0; cur <= end && guard < 2000; guard++) {
    out.push(cur);
    cur = bucket === "day" ? addDays(cur, 1) : bucket === "week" ? addDays(cur, 7) : addMonths(cur, 1);
  }
  return out;
}

function periodLabel(p: string, bucket: Summary["bucket"]): string {
  if (bucket === "month") return monthLabel(p);
  if (bucket === "week") return `wk of ${dayShort(p)}`;
  return dayShort(p);
}

/**
 * Columns per period, stacked by section in fixed slot order (government, private,
 * international, unclassified). One axis; the metric toggle switches between disclosed value
 * and order count instead of plotting both.
 */
export function TrendChart({
  summary,
  sections,
  metric,
  from,
  to,
  view,
}: {
  summary: Summary;
  sections: SectionId[];
  metric: Metric;
  from?: string | null;
  to?: string | null;
  view: "chart" | "table";
}) {
  const colors = useChartColors();
  const bucket = summary.bucket;
  const { periods, matrix } = useMemo(() => {
    const rows = summary.series.filter((r) => sections.includes(r.section));
    const periods = fillPeriods(
      rows.map((r) => r.period),
      bucket,
      from,
      to,
    );
    const idx = new Map(periods.map((p, i) => [p, i]));
    const matrix: Record<string, number[]> = {};
    for (const s of sections) matrix[s] = periods.map(() => 0);
    for (const r of rows) {
      const i = idx.get(bucketStart(r.period, bucket));
      if (i === undefined) continue;
      matrix[r.section][i] += metric === "value" ? (r.disclosed_cr ?? 0) : r.events;
    }
    return { periods, matrix };
  }, [summary, sections, metric, bucket, from, to]);

  const fmt = (v: number) => (metric === "value" ? `₹${cr(v)} Cr` : `${count(v)} order${v === 1 ? "" : "s"}`);

  const option = useMemo<ChartOption>(() => {
    const totals = periods.map((_, i) => sections.reduce((a, s) => a + matrix[s][i], 0));
    // only the topmost non-zero segment of each column gets the rounded data end
    const top = periods.map((_, i) => {
      for (let k = sections.length - 1; k >= 0; k--) if (matrix[sections[k]][i] > 0) return sections[k];
      return null;
    });
    return {
      animation: false,
      aria: { enabled: true },
      grid: { left: 8, right: 8, top: 12, bottom: 4, containLabel: true },
      tooltip: {
        trigger: "item",
        backgroundColor: colors.surface,
        borderColor: colors.grid,
        textStyle: { color: colors.ink, fontSize: 12 },
        extraCssText: "border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.12);",
        formatter: (p: unknown) => {
          const q = p as { dataIndex: number; seriesName: string; value: number | { value: number } };
          const i = q.dataIndex;
          const v = typeof q.value === "number" ? q.value : q.value.value;
          const sec = sections.find((s) => SECTIONS[s].label === q.seriesName) ?? sections[0];
          const lines = [
            `<div style="font-weight:600;margin-bottom:4px">${esc(periodLabel(periods[i], bucket))}</div>`,
            `<div style="display:flex;gap:8px;align-items:baseline"><span style="display:inline-block;width:12px;height:2px;border-radius:2px;background:${colors.series[SLOT[sec]]};transform:translateY(-3px)"></span><b>${esc(fmt(v))}</b><span style="color:${colors.ink2}">${esc(SECTIONS[sec].label)}</span></div>`,
          ];
          if (sections.length > 1)
            lines.push(`<div style="margin-top:4px;color:${colors.ink2}"><b style="color:${colors.ink}">${esc(fmt(totals[i]))}</b> all sections</div>`);
          return lines.join("");
        },
      },
      xAxis: {
        type: "category",
        data: periods.map((p) => periodLabel(p, bucket)),
        axisLine: { lineStyle: { color: colors.baseline, width: 1 } },
        axisTick: { show: false },
        axisLabel: { color: colors.ink2, fontSize: 11, hideOverlap: true },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: colors.grid, width: 1, type: "solid" } },
        axisLine: { show: false },
        axisLabel: { color: colors.ink2, fontSize: 11, formatter: (v: number) => (metric === "value" ? crTick(v) : count(v)) },
        name: metric === "value" ? "₹ Cr" : "orders",
        nameTextStyle: { color: colors.ink2, fontSize: 11, align: "left" },
        minInterval: metric === "count" ? 1 : undefined,
      },
      series: sections.map((s) => ({
        name: SECTIONS[s].label,
        type: "bar" as const,
        stack: "total",
        barMaxWidth: 24,
        barCategoryGap: "35%",
        emphasis: { focus: "none" as const, itemStyle: { opacity: 0.85 } },
        itemStyle: { color: colors.series[SLOT[s]], borderColor: colors.surface, borderWidth: sections.length > 1 ? 1 : 0 },
        data: matrix[s].map((v, i) => ({
          value: v,
          itemStyle: top[i] === s ? { borderRadius: [4, 4, 0, 0] } : { borderRadius: 0 },
        })),
      })),
    };
  }, [periods, matrix, sections, colors, bucket, metric]);

  if (view === "table") {
    return (
      <DataTable
        caption="Orders by period"
        columns={[{ label: "Period" }, ...sections.map((s) => ({ label: SECTIONS[s].label, align: "right" as const })), ...(sections.length > 1 ? [{ label: "Total", align: "right" as const }] : [])]}
        rows={periods.map((p, i) => {
          const vals = sections.map((s) => matrix[s][i]);
          const cells = vals.map((v) => (metric === "value" ? cr(v) : count(v)));
          if (sections.length > 1) cells.push(metric === "value" ? cr(vals.reduce((a, b) => a + b, 0)) : count(vals.reduce((a, b) => a + b, 0)));
          return [periodLabel(p, bucket), ...cells];
        })}
      />
    );
  }

  return (
    <div>
      {sections.length > 1 && (
        <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
          {sections.map((s) => (
            <span key={s} className="inline-flex items-center gap-1.5">
              <Swatch color={SECTIONS[s].color} />
              {SECTIONS[s].label}
            </span>
          ))}
        </div>
      )}
      {periods.length ? (
        <EChart option={option} height={240} label={`Orders per ${bucket}, ${metric === "value" ? "disclosed value in crore" : "count"}`} />
      ) : (
        <p className="py-10 text-center text-xs text-ink-2">No orders for these filters</p>
      )}
    </div>
  );
}
