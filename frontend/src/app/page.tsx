"use client";

import { Wifi, WifiOff, Activity } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import useSWR from "swr";
import SiteListError from "@/app/components/SiteListError";
import { fetchSites, SiteInfo } from "@/lib/api";
import { resolveHomeTab } from "@/lib/nav";
import { useMask } from "./providers";
import { useShell } from "./components/AppShell";
import { useFeatures } from "./components/FeaturesContext";
import { useI18n } from "./i18n";
import FloorMapTab, { FloorMapTabHandle } from "./components/FloorMapTab";

function SiteCard({ site }: { site: SiteInfo }) {
  const onlineRate = site.ap_count > 0 ? (site.online_count / site.ap_count) * 100 : 0;

  return (
    <Link href={`/sites/${site.id}`}>
      <div
        className="m3-card p-5 cursor-pointer group"
      >
        <div className="flex items-start justify-between mb-4">
          <div>
            <h3
              className="font-display font-semibold text-lg transition-colors"
              style={{ color: "var(--text-primary)" }}
            >
              {site.name}
            </h3>
            {site.address && (
              <p className="text-xs mt-1" style={{ color: "var(--text-muted)" }}>
                {site.address}
              </p>
            )}
          </div>
          <Activity className="w-5 h-5 transition-colors" style={{ color: "var(--cyan)" }} />
        </div>

        <div className="grid grid-cols-3 gap-3 mb-4">
          <div className="text-center">
            <p className="text-3xl font-bold" style={{ color: "var(--text-primary)" }}>
              {site.ap_count}
            </p>
            <p className="text-sm" style={{ color: "var(--text-muted)" }}>TOTAL APs</p>
          </div>
          <div className="text-center">
            <p className="text-3xl font-bold" style={{ color: "var(--green)" }}>
              {site.online_count}
            </p>
            <p className="text-sm" style={{ color: "var(--text-muted)" }}>ONLINE</p>
          </div>
          <div className="text-center">
            <p className="text-3xl font-bold" style={{ color: "var(--red)" }}>
              {site.offline_count}
            </p>
            <p className="text-sm" style={{ color: "var(--text-muted)" }}>OFFLINE</p>
          </div>
        </div>

        <div className="space-y-1">
          <div className="flex justify-between text-sm" style={{ color: "var(--text-secondary)" }}>
            <span>Online Rate</span>
            <span>{onlineRate.toFixed(0)}%</span>
          </div>
          <div className="w-full rounded-full h-1.5" style={{ backgroundColor: "var(--bg-hover)" }}>
            <div
              className="h-1.5 rounded-full transition-all"
              style={{ width: `${onlineRate}%`, backgroundColor: "var(--cyan)" }}
            />
          </div>
        </div>
      </div>
    </Link>
  );
}

export default function HomePage() {
  // Site Overview / Floor Map の切替は左ナビ（AppShell）が持つ
  const { homeTab, setHomeTab, registerFloorMapRows } = useShell();
  const { t } = useI18n();
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const floorMapRef = useRef<FloorMapTabHandle>(null);
  const { masked, ready: maskReady } = useMask();
  // マスク状態が確定するまでと、マスク ON 中は Floor Map を作らない（背景画像を取りに行かせない）
  // Floor Map が無効なら作らない（取得もしない）。Site Overview が無効ならサイト一覧を取らない（51番）
  const { isEnabled } = useFeatures();
  const floorMapAllowed = maskReady && resolveHomeTab("floormap", masked) === "floormap" && isEnabled("floormap");
  const overviewEnabled = isEnabled("overview");

  // "/?tab=floormap" で来た場合（他ページの左ナビ・ブックマーク）は初期表示を合わせる。
  // マスク ON 中は左ナビと同じ判定で Site Overview に倒し、URL も "/" に戻す
  useEffect(() => {
    if (!maskReady) return;
    const requested = new URLSearchParams(window.location.search).get("tab");
    const tab = resolveHomeTab(requested, masked);
    setHomeTab(tab);
    if (requested === "floormap" && tab !== "floormap") {
      window.history.replaceState(null, "", "/");
    }
  }, [setHomeTab, masked, maskReady]);

  // 上部バーの Save Now が Floor Map の行も一緒に保存できるよう、取り出し口を登録する
  useEffect(() => {
    registerFloorMapRows(() => floorMapRef.current?.getRows() ?? null);
    return () => registerFloorMapRows(null);
  }, [registerFloorMapRows]);

  const { data: sites, isLoading, error: sitesError, mutate: mutateSites } = useSWR<SiteInfo[]>(
    overviewEnabled ? "sites" : null,
    () => fetchSites().then((d) => { setLastUpdated(new Date()); return d; }),
    { refreshInterval: 300000 }
  );

  const totalAps = sites?.reduce((s, x) => s + x.ap_count, 0) ?? 0;
  const totalOnline = sites?.reduce((s, x) => s + x.online_count, 0) ?? 0;

  return (
    <main className="min-h-screen p-6">
      <header className="flex items-center justify-between mb-6">
        <div>
          <h1 className="m3-page-title">
            {homeTab === "floormap" && floorMapAllowed ? t("nav.floormap") : t("nav.overview")}
          </h1>
          <p className="text-xs mt-1" style={{ color: "var(--text-muted)" }}>
            {t("app.subtitle")}
          </p>
        </div>
        <div className="text-right whitespace-nowrap">
          <p className="text-xs whitespace-nowrap" style={{ color: "var(--text-muted)" }}>{t("home.lastUpdated")}</p>
          <p className="text-xs font-mono whitespace-nowrap" style={{ color: "var(--text-secondary)" }}>
            {lastUpdated
              ? lastUpdated.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" })
              : "—"}
          </p>
        </div>
      </header>

      {/* Always mounted — visibility controlled by CSS to preserve state */}
      {floorMapAllowed && (
        <div className={homeTab === "floormap" ? "block" : "hidden"}>
          <FloorMapTab ref={floorMapRef} />
        </div>
      )}

      <div className={homeTab === "floormap" && floorMapAllowed ? "hidden" : "block"}>
        <div className="grid grid-cols-2 gap-4 mb-8 max-w-sm">
          <div
            className="m3-surface p-4 flex items-center gap-3"
          >
            <Wifi className="w-6 h-6" style={{ color: "var(--green)" }} />
            <div>
              <p className="text-3xl font-bold" style={{ color: "var(--text-primary)" }}>
                {totalOnline}
              </p>
              <p className="text-sm" style={{ color: "var(--text-muted)" }}>{t("home.onlineAps")}</p>
            </div>
          </div>
          <div
            className="m3-surface p-4 flex items-center gap-3"
          >
            <WifiOff className="w-6 h-6" style={{ color: "var(--red)" }} />
            <div>
              <p className="text-3xl font-bold" style={{ color: "var(--text-primary)" }}>
                {totalAps - totalOnline}
              </p>
              <p className="text-sm" style={{ color: "var(--text-muted)" }}>{t("home.offlineAps")}</p>
            </div>
          </div>
        </div>

        {isLoading && (
          <div className="flex justify-center py-20">
            <div className="text-sm animate-pulse" style={{ color: "var(--cyan)" }}>
              {t("home.loadingSites")}
            </div>
          </div>
        )}

        {!isLoading && sites && (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {sites.map((site) => (
              <SiteCard key={site.id} site={site} />
            ))}
          </div>
        )}

        {!isLoading && !sites && sitesError && (
          <div className="flex justify-center py-20">
            <SiteListError error={sitesError} onRetry={() => { void mutateSites(); }} />
          </div>
        )}

        {!isLoading && sites?.length === 0 && (
          <div className="text-center py-20" style={{ color: "var(--text-muted)" }}>
            {t("home.noSites")}
          </div>
        )}
      </div>

    </main>
  );
}
