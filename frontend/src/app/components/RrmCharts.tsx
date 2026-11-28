"use client";

import {
  Bar, BarChart, CartesianGrid, Cell, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import {
  RrmClassification, RrmHourlyBucket, RrmMeta, rrmClassColor,
} from "@/lib/api";
import { useI18n } from "@/app/i18n";

/**
 * RRM / RADAR 分析のグラフ（recharts）。**新しいライブラリは足さない。**
 *
 * - 時間帯別のチャネル変更回数 / インパクトは **積み上げ棒**。3 分類の内訳が
 *   分かることが目的なので、合計だけの棒にしない。
 * - 棒の色は **バックエンド（meta.class_colors）** を使う。ここで定義し直さない。
 * - 凡例は recharts の `Legend`（系列＝分類なので標準の凡例で足りる）。
 */

const CHART_HEIGHT = 260;
const AXIS_TICK = { fill: "var(--text-muted)", fontSize: 10 };

const cardStyle = { borderColor: "var(--border-cyan)", backgroundColor: "var(--bg-card)" };

const CLASS_LABEL_KEYS: Record<string, string> = {
  RADAR: "rrmChart.class.RADAR",
  POST_RADAR: "rrmChart.class.POST_RADAR",
  RRM: "rrmChart.class.RRM",
};

function classifications(meta: RrmMeta): RrmClassification[] {
  return (meta.classifications ?? ["RADAR", "POST_RADAR", "RRM"]) as RrmClassification[];
}

/** 期間が 1 日に収まるなら `HH:00`、またがるなら `MM/DD HH:00` */
function bucketLabel(bucket: string, singleDay: boolean): string {
  const time = bucket.slice(11, 16);
  return singleDay ? time : `${bucket.slice(5, 10)} ${time}`;
}

function ChartCard({
  title, note, children,
}: {
  title: string;
  note?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="border rounded-lg p-4" style={cardStyle}>
      <p className="text-xs mb-1" style={{ color: "var(--cyan)" }}>{title}</p>
      {note && (
        <p className="text-[10px] mb-2" style={{ color: "var(--text-muted)" }}>{note}</p>
      )}
      {children}
    </div>
  );
}

function EmptyChart({ label }: { label: string }) {
  return (
    <div
      className="py-12 text-center text-sm"
      style={{ color: "var(--text-muted)", height: CHART_HEIGHT }}
    >
      {label}
    </div>
  );
}

function StackedTooltip({ active, payload, label, unit }: {
  active?: boolean;
  payload?: { name: string; value: number; color: string }[];
  label?: string;
  unit: string;
}) {
  const { t } = useI18n();
  if (!active || !payload?.length) return null;
  const total = payload.reduce((sum, p) => sum + (p.value ?? 0), 0);
  return (
    <div
      className="border rounded-lg px-3 py-2 text-xs"
      style={{ borderColor: "var(--border-cyan)", backgroundColor: "var(--bg-card)" }}
    >
      <p className="font-mono mb-1" style={{ color: "var(--text-primary)" }}>{label}</p>
      {payload.map((p) => (
        <p key={p.name} style={{ color: p.color }}>
          {p.name} {p.value} {unit}
        </p>
      ))}
      <p style={{ color: "var(--text-secondary)" }}>{t("rrmChart.total", { n: total, unit })}</p>
    </div>
  );
}

/** 時間帯別の積み上げ棒（`changes` = 変更回数 / `impact` = インパクト合計） */
function HourlyStack({
  meta, kind, unit,
}: {
  meta: RrmMeta;
  kind: "changes" | "impact";
  unit: string;
}) {
  const { t } = useI18n();
  const hourly: RrmHourlyBucket[] = meta.hourly ?? [];
  if (hourly.length === 0) return <EmptyChart label={t("rrmChart.noBuckets")} />;

  const days = new Set(hourly.map((h) => h.bucket.slice(0, 10)));
  const data = hourly.map((h) => ({
    ...h,
    label: bucketLabel(h.bucket, days.size <= 1),
  }));

  return (
    <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
      <BarChart data={data} margin={{ top: 4, right: 8, bottom: 4, left: 0 }}>
        <CartesianGrid stroke="var(--chart-grid)" strokeDasharray="3 3" vertical={false} />
        <XAxis
          dataKey="label"
          tick={AXIS_TICK}
          interval="preserveStartEnd"
          axisLine={{ stroke: "var(--chart-grid)" }}
          tickLine={false}
        />
        <YAxis
          allowDecimals={false}
          tick={AXIS_TICK}
          axisLine={{ stroke: "var(--chart-grid)" }}
          tickLine={false}
        />
        <Tooltip content={<StackedTooltip unit={unit} />} cursor={{ fill: "var(--bg-hover)" }} />
        <Legend wrapperStyle={{ fontSize: 11, color: "var(--text-secondary)" }} />
        {classifications(meta).map((name) => (
          <Bar
            key={name}
            dataKey={`${kind}_${name}`}
            name={CLASS_LABEL_KEYS[name] ? t(CLASS_LABEL_KEYS[name]) : name}
            stackId="rrm"
            isAnimationActive={false}
            fill={rrmClassColor(name, meta)}
          />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

/** 分類別のインパクト合計（変更前に接続していた端末数の合計） */
function ClassImpact({ meta }: { meta: RrmMeta }) {
  const { t } = useI18n();
  const data = (meta.by_classification ?? []).map((item) => ({
    classification: item.classification,
    label: CLASS_LABEL_KEYS[item.classification] ? t(CLASS_LABEL_KEYS[item.classification]) : item.classification,
    impact_total: item.impact_total ?? 0,
  }));
  if (data.length === 0) return <EmptyChart label={t("rrmChart.noClasses")} />;

  return (
    <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
      <BarChart data={data} margin={{ top: 4, right: 8, bottom: 4, left: 0 }}>
        <CartesianGrid stroke="var(--chart-grid)" strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="classification" tick={AXIS_TICK}
               axisLine={{ stroke: "var(--chart-grid)" }} tickLine={false} />
        <YAxis allowDecimals={false} tick={AXIS_TICK}
               axisLine={{ stroke: "var(--chart-grid)" }} tickLine={false} />
        <Tooltip content={<StackedTooltip unit={t("rrmChart.unit.clients")} />} cursor={{ fill: "var(--bg-hover)" }} />
        <Bar dataKey="impact_total" name={t("rrm.stat.impact")} isAnimationActive={false}>
          {data.map((row) => (
            <Cell key={row.classification} fill={rrmClassColor(row.classification, meta)} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

export default function RrmCharts({ meta }: { meta: RrmMeta }) {
  const { t } = useI18n();
  const bucketMinutes = Math.round((meta.bucket_seconds ?? 3600) / 60);
  return (
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
      <ChartCard
        title={t("rrmChart.hourlyChanges", { n: bucketMinutes })}
        note={t("rrmChart.hourlyChangesNote")}
      >
        <HourlyStack meta={meta} kind="changes" unit={t("rrmChart.unit.count")} />
      </ChartCard>

      <ChartCard
        title={t("rrmChart.hourlyImpact", { n: bucketMinutes })}
        note={t("rrmChart.hourlyImpactNote")}
      >
        <HourlyStack meta={meta} kind="impact" unit={t("rrmChart.unit.clients")} />
      </ChartCard>

      <ChartCard title={t("rrmChart.classImpact")}>
        <ClassImpact meta={meta} />
      </ChartCard>

      <ChartCard
        title={t("rrmChart.byAp", { n: meta.top_ap_count ?? 30 })}
        note={t("rrmChart.byApNote")}
      >
        <div className="overflow-x-auto" style={{ maxHeight: CHART_HEIGHT }}>
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b text-left" style={{ borderColor: "var(--chart-grid)" }}>
                {["AP", t("rrm.tbl.site"), t("rrm.tbl.changes"), "RADAR", "POST_RADAR", "RRM", t("rrmChart.impact")].map((h) => (
                  <th key={h} className="py-1.5 px-2 font-normal whitespace-nowrap"
                      style={{ color: "var(--text-muted)" }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(meta.by_ap ?? []).map((row) => (
                <tr key={`${row.ap_mac}/${row.ap_name}`} className="border-b"
                    style={{ borderColor: "var(--chart-grid)" }}>
                  <td className="py-1.5 px-2 font-mono whitespace-nowrap"
                      style={{ color: "var(--text-primary)" }}>{row.ap_name}</td>
                  <td className="py-1.5 px-2" style={{ color: "var(--text-secondary)" }}>{row.site_name}</td>
                  <td className="py-1.5 px-2 font-mono" style={{ color: "var(--cyan)" }}>{row.changes}</td>
                  <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{row.changes_RADAR}</td>
                  <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{row.changes_POST_RADAR}</td>
                  <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{row.changes_RRM}</td>
                  <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{row.impact_total}</td>
                </tr>
              ))}
              {(meta.by_ap ?? []).length === 0 && (
                <tr>
                  <td colSpan={7} className="py-6 text-center" style={{ color: "var(--text-muted)" }}>
                    {t("rrmChart.noChanges")}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </ChartCard>
    </div>
  );
}
