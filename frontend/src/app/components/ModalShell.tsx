"use client";

import { ReactNode, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";

/**
 * モーダルの外枠（背景・位置・閉じ方・フォーカス）。
 *
 * - **document.body にポータルで描画する。** 上部バー（`.app-topbar`）は `backdrop-filter` を持つため、
 *   その子孫の `position: fixed` は画面ではなく上部バーを基準に配置される。上部バーのドロップダウンの中に
 *   モーダルを置くと、高さ 52px の上部バーの中央に寄せられ、上半分が画面外に出ていた（45 番）
 * - 高さは画面に収め（`max-height: calc(100dvh - 2rem)`）、本文だけをスクロールする
 * - Esc と外側クリックで閉じる（重なっているときは一番上のモーダルだけ）。`dismissible=false` の間は閉じない
 * - 開いたらモーダルにフォーカスを移し、閉じたら開く前の要素に戻す
 */

// 開いているモーダルの重なり順（Esc を一番上だけに効かせる）
const stack: string[] = [];

interface ModalShellProps {
  onClose: () => void;
  /** 見出し（aria-labelledby に使う） */
  title: ReactNode;
  /** 見出しの右側（閉じるボタンなど）。省略可 */
  headerExtra?: ReactNode;
  children: ReactNode;
  /** 本文の下に固定で出すもの（トーストなど） */
  footer?: ReactNode;
  /** Tailwind の max-w-* クラス */
  widthClass?: string;
  /** false の間は Esc・外側クリックで閉じない（処理中など） */
  dismissible?: boolean;
  /** 重なり順（入れ子のモーダルは大きくする） */
  zIndex?: number;
  /** 本文の余白・間隔のクラス */
  bodyClass?: string;
}

export default function ModalShell({
  onClose, title, headerExtra, children, footer, widthClass = "max-w-2xl",
  dismissible = true, zIndex = 50, bodyClass = "p-5 space-y-6",
}: ModalShellProps) {
  const id = useId();
  const titleId = `${id}-title`;
  const dialogRef = useRef<HTMLDivElement>(null);
  const [mounted, setMounted] = useState(false);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const dismissRef = useRef(dismissible);
  dismissRef.current = dismissible;

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    if (!mounted) return;
    const prev = document.activeElement as HTMLElement | null;
    stack.push(id);
    dialogRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || stack[stack.length - 1] !== id) return;
      e.stopPropagation();
      if (dismissRef.current) closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      const i = stack.lastIndexOf(id);
      if (i >= 0) stack.splice(i, 1);
      if (prev && document.contains(prev)) prev.focus();
    };
  }, [mounted, id]);

  if (!mounted) return null;

  return createPortal(
    <div
      className="fixed inset-0 flex items-center justify-center p-4"
      style={{ backgroundColor: "rgba(0,0,0,0.6)", zIndex }}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && dismissRef.current) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={`w-full ${widthClass} rounded-xl shadow-2xl border flex flex-col outline-none`}
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-cyan)",
          maxHeight: "calc(100dvh - 2rem)",
        }}
      >
        <div
          className="flex items-center justify-between gap-3 p-4 border-b flex-shrink-0"
          style={{ borderColor: "var(--border-cyan)" }}
        >
          <h2 id={titleId} className="font-display font-semibold tracking-wider text-sm" style={{ color: "var(--cyan)" }}>
            {title}
          </h2>
          {headerExtra}
        </div>
        <div className={`${bodyClass} overflow-y-auto min-h-0`}>{children}</div>
        {footer}
      </div>
    </div>,
    document.body,
  );
}
