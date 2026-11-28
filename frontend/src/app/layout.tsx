import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: "Mist RF Dashboard",
  description: "HPE Mist AP監視ダッシュボード",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ja" suppressHydrationWarning>
      <head>
        {/* テーマフラッシュ防止: ハイドレーション前にlocalStorageから読み込む。
            <html lang> も保存済みの言語に合わせる（本文は I18nProvider がマウント後に切り替える）。
            localStorage が使えない環境でも既定（ダーク / ja）で動くよう try で囲む */}
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){var d=document.documentElement,t=null,l=null;try{t=localStorage.getItem('theme');l=localStorage.getItem('lang');}catch(e){}d.setAttribute('data-theme',t==='light'?'light':'dark');d.lang=l==='en'?'en':'ja';})()`,
          }}
        />
      </head>
      <body className="min-h-screen" style={{ backgroundColor: "var(--bg-primary)" }}>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
