"use client";

import { AnchorHTMLAttributes, MouseEvent, ReactNode, useEffect, useRef, useState } from "react";
import { DownloadError, fetchDownload, saveBlob } from "@/lib/download";
import { settingsKeyHeaders } from "@/lib/settingsKey";
import { useMask } from "@/app/providers";
import { useI18n } from "@/app/i18n";

interface DownloadLinkProps extends Pick<AnchorHTMLAttributes<HTMLAnchorElement>, "download"> {
  href: string;
  className?: string;
  style?: React.CSSProperties;
  children: ReactNode;
  /** マスクとは別の理由での無効化（ファイル未生成など）。マスクと OR で効く */
  disabled?: boolean;
  /** 無効化されていないときの title */
  title?: string;
  /**
   * 管理パスワード（X-Settings-Key）が要るダウンロード。
   * ヘッダ付きで fetch して保存する（URL にはキーを載せない）。401 / 403 のときは理由を出す
   */
  auth?: boolean;
}

/**
 * ファイルをダウンロードする `<a>`。**マスク ON 中は一律で無効化する**
 * （29番: 壊れるものだけを止めると、押せるものと押せないものが混在して危険なため）。
 * ダウンロード導線は必ずこのコンポーネントを通すこと。
 */
export default function DownloadLink({
  href, className, style, download, children, disabled, title, auth,
}: DownloadLinkProps) {
  const { masked, ready } = useMask();
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const busyRef = useRef(false); // 二重クリックの排他（state は再描画まで古い）
  const maskedRef = useRef(masked); // 取得中にマスクが ON になったら保存しない
  useEffect(() => { maskedRef.current = masked; }, [masked]);
  // マスク状態を読み終える前（初回描画）は masked が false のままなので、押せないようにしておく
  const blocked = masked || !ready || disabled;

  if (blocked) {
    return (
      <span
        className={`${className ?? ""} pointer-events-none opacity-40 cursor-not-allowed`}
        style={style}
        title={masked || !ready ? t("mask.downloadDisabled") : title}
        aria-disabled="true"
      >
        {children}
      </span>
    );
  }

  if (auth) {
    const onClick = async (ev: MouseEvent<HTMLAnchorElement>) => {
      ev.preventDefault();
      if (busyRef.current) return;
      busyRef.current = true;
      setBusy(true);
      setError(null);
      try {
        const fallback = decodeURIComponent(href.split("?")[0].split("/").pop() || "download");
        const { blob, filename } = await fetchDownload(href, settingsKeyHeaders(), fallback);
        if (maskedRef.current) return; // 取得中にマスクが ON になった: 実データは保存しない
        saveBlob(blob, filename);
      } catch (e) {
        if (e instanceof DownloadError) setError(e.authKey ? t(e.authKey) : `${t("download.failed")}: ${e.message}`);
        else setError(t("download.failed"));
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    };
    return (
      <>
        <a href={href} onClick={onClick} className={`${className ?? ""}${busy ? " opacity-60" : ""}`}
          style={style} title={title} aria-busy={busy}>
          {children}
        </a>
        {error && (
          <span role="alert" className="block w-full" style={{ color: "var(--red)" }} data-testid="download-error">
            {error}
          </span>
        )}
      </>
    );
  }

  return (
    <a href={href} download={download} className={className} style={style} title={title}>
      {children}
    </a>
  );
}
