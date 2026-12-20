"use client";

import { useI18n } from "@/app/i18n";
import { siteListErrorKey } from "@/lib/siteList";

/**
 * サイト一覧を取得できなかったときの案内（46 番）。
 * Mist の 429 などで一覧が取れないとき、空の選択肢だけを出さずに理由と再読み込みを示す。
 */
export default function SiteListError({
  error, onRetry, className = "", alert = true,
}: { error: unknown; onRetry?: () => void; className?: string; alert?: boolean }) {
  const { t } = useI18n();
  const key = siteListErrorKey(error);
  if (!key) return null;
  return (
    <div role={alert ? "alert" : undefined} className={`text-xs flex flex-wrap items-center gap-2 ${className}`} style={{ color: "var(--red)" }}>
      <span>{t(key)}</span>
      {onRetry && (
        <button
          onClick={onRetry}
          className="px-2 py-0.5 rounded border"
          style={{ borderColor: "var(--border-cyan)", color: "var(--cyan)" }}
        >
          {t("sites.retry")}
        </button>
      )}
    </div>
  );
}
