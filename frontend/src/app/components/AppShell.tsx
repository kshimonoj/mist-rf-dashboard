"use client";

import { Play, Settings, Tag as TagIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext, MouseEvent as ReactMouseEvent, ReactNode, useCallback, useContext, useEffect,
  useMemo, useRef, useState,
} from "react";
import useSWR, { useSWRConfig } from "swr";
import { useMask } from "@/app/providers";
import { useI18n } from "@/app/i18n";
import { fetchLoopsStatus, FloorMapSaveRow } from "@/lib/api";
import { flag, registerM3e } from "@/lib/m3e";
import { LOOP_ACK_EVENT, LOOP_ACK_STORAGE_KEY, NavBadge, navBadge } from "@/lib/radioLoop";
import { createRebindingRef } from "@/lib/rebindListener";
import {
  getSettingsKey, maskedSettingsKey, setSettingsKey, SETTINGS_KEY_EVENT,
} from "@/lib/settingsKey";
import {
  HomeTab, NAV_COLLAPSED_KEY, NAV_ITEMS, NavItem, activeNavId, isNavItemEnabled, resolveHomeTab,
} from "@/lib/nav";
import { featureForPath, homeFallback, visibleFeatureIds } from "@/lib/features";
import Dropdown from "./Dropdown";
import {
  AllDisabledPanel, FeatureDisabledPanel, FeatureSwitch, featureLabelKey, NoPastDataNotice, useFeatures,
} from "./FeaturesContext";
import PollNowButton from "./PollNowButton";
import SaveNowButton from "./SaveNowButton";
import SettingsButton, { SettingsModal } from "./SettingsModal";
import SnapshotButton, { SnapshotModal } from "./SnapshotModal";

// ── トップページの表示切替（Site Overview / Floor Map）────────────────────────
// 左ナビから切り替えるので、状態はシェルが持つ。トップページはこれを読むだけ。

interface ShellContextValue {
  homeTab: HomeTab;
  setHomeTab: (tab: HomeTab) => void;
  /** トップページの Floor Map が、Save Now 用に現在の行を取り出す関数を登録する */
  registerFloorMapRows: (getter: (() => FloorMapSaveRow[] | null) | null) => void;
}

const ShellContext = createContext<ShellContextValue>({
  homeTab: "overview",
  setHomeTab: () => {},
  registerFloorMapRows: () => {},
});

export const useShell = () => useContext(ShellContext);

// ── 小さなフック ───────────────────────────────────────────────────────────────

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(NAV_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

function writeCollapsed(v: boolean): void {
  try {
    window.localStorage.setItem(NAV_COLLAPSED_KEY, v ? "1" : "0");
  } catch {
    // 保存できなくても折りたたみ自体は効かせる
  }
}

/** 約 900px 未満はドロワー表示 */
const NARROW_QUERY = "(max-width: 899px)";

function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia(NARROW_QUERY);
    const update = () => setNarrow(mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);
  return narrow;
}

function useTheme(): [boolean, () => void] {
  const [dark, setDark] = useState(true);
  useEffect(() => {
    let saved: string | null = null;
    try { saved = window.localStorage.getItem("theme"); } catch { /* 既定（ダーク） */ }
    setDark(saved !== "light");
  }, []);
  const toggle = useCallback(() => {
    setDark((prev) => {
      const next = !prev;
      const theme = next ? "dark" : "light";
      try { window.localStorage.setItem("theme", theme); } catch { /* 表示だけ切り替える */ }
      document.documentElement.setAttribute("data-theme", theme);
      return next;
    });
  }, []);
  return [dark, toggle];
}

/**
 * m3e-switch の change を拾う（React 18 はカスタム要素の onChange を配線しない）。
 * 折りたたみ⇔展開でスイッチ要素は作り直されるので、callback ref で
 * 要素が付くたびにリスナーを付け直す（useEffect([]) だと新しい要素に付かない）。
 * 付け直しのロジックは lib/rebindListener.ts（tests/rebindListener.test.mjs で検証）。
 */
function useChangeEvent(handler: () => void) {
  const saved = useRef(handler);
  saved.current = handler;
  const [ref] = useState(() => createRebindingRef("change", () => saved.current));
  return ref;
}

// ── サイドバー下部の設定（言語 / テーマ / マスク）─────────────────────────────

function SettingRow({
  icon, label, compact, title, control, onActivate, pressed,
}: {
  icon: string;
  label: string;
  compact: boolean;
  title: string;
  control: ReactNode;
  onActivate: () => void;
  pressed: boolean;
}) {
  if (compact) {
    // 折りたたみ時はアイコンボタンだけ（ラベルは title / aria-label で出す）
    return (
      <m3e-icon-button
        toggle=""
        selected={flag(pressed)}
        title={title}
        aria-label={title}
        onClick={onActivate}
        class="app-setting-iconbtn"
      >
        <m3e-icon name={icon} />
      </m3e-icon-button>
    );
  }
  return (
    <div className="app-setting-row" title={title}>
      <m3e-icon name={icon} aria-hidden="true" />
      <span className="app-setting-label">{label}</span>
      {control}
    </div>
  );
}

/**
 * 管理パスワード（SETTINGS_SECRET。ヘッダ名は X-Settings-Key）。値は sessionStorage に保存し（lib/settingsKey.ts）、画面には伏せ字で出す。
 * 書き込み系 API（パケットキャプチャ・環境の追加／切替など）はこの値を付けて送る。
 */
function SettingsKeyRow({ compact, onExpand }: { compact: boolean; onExpand: () => void }) {
  const { t } = useI18n();
  const [stored, setStored] = useState("");
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");

  useEffect(() => {
    const update = () => setStored(getSettingsKey());
    update();
    window.addEventListener(SETTINGS_KEY_EVENT, update);
    return () => window.removeEventListener(SETTINGS_KEY_EVENT, update);
  }, []);

  const save = () => {
    setSettingsKey(draft);
    setDraft("");
    setEditing(false);
  };
  const clear = () => {
    setSettingsKey("");
    setDraft("");
    setEditing(false);
  };
  const status = stored ? `${t("settingsKey.set")} ${maskedSettingsKey(stored)}` : t("settingsKey.unset");
  const title = `${t("settingsKey.label")}: ${status}`;

  if (compact) {
    // 折りたたみ時は入力欄を出せないので、押したらレールを展開して入力欄を開く
    return (
      <m3e-icon-button
        title={title}
        aria-label={title}
        onClick={() => { onExpand(); setEditing(true); }}
        class="app-setting-iconbtn"
      >
        <m3e-icon name="key" />
      </m3e-icon-button>
    );
  }
  return (
    <div className="app-settings-key">
      <div className="app-setting-row" title={t("settingsKey.help")}>
        <m3e-icon name="key" aria-hidden="true" />
        <span className="app-setting-label">
          {t("settingsKey.label")}
          <span className="app-settings-key-status">{status}</span>
        </span>
        <button className="app-settings-key-btn" onClick={() => setEditing((v) => !v)} aria-expanded={editing}>
          {editing ? t("settingsKey.close") : stored ? t("settingsKey.change") : t("settingsKey.enter")}
        </button>
      </div>
      {editing && (
        <form
          className="app-settings-key-form"
          onSubmit={(e) => { e.preventDefault(); save(); }}
        >
          <input
            type="password"
            autoComplete="off"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={t("settingsKey.placeholder")}
            aria-label={t("settingsKey.label")}
          />
          <button type="submit" className="app-settings-key-btn" disabled={!draft.trim()}>
            {t("settingsKey.save")}
          </button>
          {stored && (
            <button type="button" className="app-settings-key-btn" onClick={clear}>
              {t("settingsKey.clear")}
            </button>
          )}
          <p className="app-settings-key-hint">{t("settingsKey.hint")}</p>
        </form>
      )}
    </div>
  );
}

function SidebarSettings({ compact, onExpand }: { compact: boolean; onExpand: () => void }) {
  const { t, lang, setLang } = useI18n();
  const { masked, toggle: toggleMask } = useMask();
  const { adminEnabled } = useFeatures();
  const [dark, toggleTheme] = useTheme();

  const themeRef = useChangeEvent(toggleTheme);
  const maskRef = useChangeEvent(toggleMask);

  const nextLang = lang === "ja" ? "en" : "ja";
  const langTitle = lang === "ja" ? t("shell.switchToEn") : t("shell.switchToJa");

  return (
    <div className="app-settings" role="group" aria-label={t("shell.settingsSection")}>
      <SettingRow
        icon="translate"
        label={t("shell.language")}
        compact={compact}
        title={langTitle}
        pressed={lang === "en"}
        onActivate={() => setLang(nextLang)}
        control={
          <div className="app-lang-toggle" role="radiogroup" aria-label={t("shell.language")}>
            {(["ja", "en"] as const).map((l) => (
              <button
                key={l}
                role="radio"
                aria-checked={lang === l}
                onClick={() => setLang(l)}
                className={lang === l ? "is-selected" : undefined}
              >
                {l === "ja" ? "JA" : "EN"}
              </button>
            ))}
          </div>
        }
      />
      <SettingRow
        icon={dark ? "dark_mode" : "light_mode"}
        label={t("shell.darkMode")}
        compact={compact}
        title={dark ? t("shell.toLight") : t("shell.toDark")}
        pressed={dark}
        onActivate={toggleTheme}
        control={
          <m3e-switch
            ref={themeRef}
            checked={flag(dark)}
            aria-label={t("shell.darkMode")}
          />
        }
      />
      <SettingRow
        icon={masked ? "visibility_off" : "visibility"}
        label={t("shell.mask")}
        compact={compact}
        title={masked ? t("mask.disableTitle") : t("mask.enableTitle")}
        pressed={masked}
        onActivate={toggleMask}
        control={
          <m3e-switch
            ref={maskRef}
            checked={flag(masked)}
            aria-label={t("shell.mask")}
            class="app-mask-switch"
          />
        }
      />
      {/* 管理パスワードの欄は、管理パスワードが有効（SETTINGS_SECRET_ENABLED=true）なときだけ出す */}
      {adminEnabled && <SettingsKeyRow compact={compact} onExpand={onExpand} />}
    </div>
  );
}

// ── ナビ ───────────────────────────────────────────────────────────────────────

/**
 * Radio Stuck Check の印（47番）: 再起動ループ検証の実行中はシアン、検出で止まったら赤。
 * 赤は Radio Stuck Check のページを開くと消える（ページ側が localStorage に「見た」印を付けてイベントを出す）。
 */
function useRadioLoopBadge(): NavBadge {
  // Radio Stuck Check が無効なら問い合わせない（API も拒否される）
  const { isEnabled } = useFeatures();
  const { data } = useSWR(isEnabled("radiocheck") ? "rc-loops-status" : null, fetchLoopsStatus, {
    refreshInterval: 15000, shouldRetryOnError: false,
  });
  const [acked, setAcked] = useState<string | null>(null);
  useEffect(() => {
    const read = () => {
      try { setAcked(window.localStorage.getItem(LOOP_ACK_STORAGE_KEY)); } catch { setAcked(null); }
    };
    read();
    window.addEventListener(LOOP_ACK_EVENT, read);
    window.addEventListener("storage", read);
    return () => {
      window.removeEventListener(LOOP_ACK_EVENT, read);
      window.removeEventListener("storage", read);
    };
  }, []);
  return navBadge(data, acked);
}

function NavRail({
  compact, onNavigate, onOpenSettings,
}: {
  compact: boolean;
  onNavigate: () => void;
  onOpenSettings: () => void;
}) {
  const { t } = useI18n();
  const { masked } = useMask();
  const { enabled, loaded: featuresLoaded } = useFeatures();
  // 有効な機能だけを出す（51番）。状態を読み込むまでは何も出さない（無効の項目が一瞬出ないように）
  const items = featuresLoaded ? visibleFeatureIds(NAV_ITEMS, enabled) : [];
  const pathname = usePathname();
  const router = useRouter();
  const { homeTab, setHomeTab } = useShell();
  const active = activeNavId(pathname, homeTab);
  const radioBadge = useRadioLoopBadge();

  const go = (item: NavItem, e: ReactMouseEvent<HTMLElement>) => {
    // 新しいタブで開く操作（Ctrl/⌘/Shift/中クリック）はブラウザに任せる
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    if (!isNavItemEnabled(item, masked)) return;
    if (pathname === "/" && (item.id === "overview" || item.id === "floormap")) {
      // トップページ内の切替。URL だけ合わせる（再読み込みも再マウントもしない）
      setHomeTab(item.id);
      window.history.replaceState(null, "", item.href);
    } else {
      router.push(item.href);
    }
    onNavigate();
  };

  if (featuresLoaded && items.length === 0) {
    // すべて無効: 設定への案内
    return (
      <div className="app-rail px-3 py-4 text-xs" data-nav-empty="" style={{ color: "var(--text-muted)" }}>
        {compact ? (
          <m3e-icon-button title={t("features.navEmpty")} aria-label={t("features.openSettings")} onClick={onOpenSettings}>
            <m3e-icon name="settings" />
          </m3e-icon-button>
        ) : (
          <>
            <p className="mb-2">{t("features.navEmpty")}</p>
            <button type="button" onClick={onOpenSettings} className="underline" style={{ color: "var(--cyan)" }}>
              {t("features.openSettings")}
            </button>
          </>
        )}
      </div>
    );
  }

  return (
    <m3e-nav-rail mode={compact ? "compact" : "expanded"} aria-label={t("nav.ariaLabel")} class="app-rail">
      {items.map((item) => {
        const enabled = isNavItemEnabled(item, masked);
        const label = t(item.labelKey);
        const reason = !enabled && item.blockedReasonKey ? t(item.blockedReasonKey) : undefined;
        const badge = item.id === "radiocheck" ? radioBadge : null;
        const badgeText = badge === "alert" ? t("rc.nav.alert") : badge === "running" ? t("rc.nav.running") : undefined;
        return (
          <m3e-nav-item
            key={item.id}
            href={enabled ? item.href : undefined}
            selected={flag(active === item.id)}
            disabled-interactive={flag(!enabled)}
            aria-disabled={enabled ? undefined : "true"}
            title={reason ?? (compact ? (badgeText ? `${label}: ${badgeText}` : label) : badgeText)}
            // m3e-nav-item は href があると自前でページ遷移する（microtask を挟んでから
            // defaultPrevented を見る）。バブリングの onClick では間に合わないので、
            // キャプチャ段階で止めてクライアント遷移（router.push）にする
            onClickCapture={(e) => go(item, e)}
            data-nav-id={item.id}
          >
            {badge ? (
              <span slot="icon" className="relative inline-flex">
                <m3e-icon name={item.icon} />
                <span
                  className={`absolute -top-0.5 -right-1 w-2.5 h-2.5 rounded-full border${badge === "running" ? " animate-pulse" : ""}`}
                  style={{
                    backgroundColor: badge === "alert" ? "var(--red)" : "var(--cyan)",
                    borderColor: "var(--bg-card)",
                  }}
                  data-nav-badge={badge}
                  aria-hidden="true"
                />
              </span>
            ) : (
              <m3e-icon slot="icon" name={item.icon} />
            )}
            {label}
            {badgeText && <span className="sr-only">{badgeText}</span>}
          </m3e-nav-item>
        );
      })}
    </m3e-nav-rail>
  );
}

// ── シェル本体 ─────────────────────────────────────────────────────────────────

export default function AppShell({
  banner, children,
}: {
  /** マスク中のバナー（上部バーと一緒に固定し、本文と重ならないようにする） */
  banner?: ReactNode;
  children: ReactNode;
}) {
  const { t } = useI18n();
  const { mutate } = useSWRConfig();
  const pathname = usePathname();
  const narrow = useNarrow();
  const [collapsed, setCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [modal, setModal] = useState<"settings" | "snapshot" | null>(null);
  const [homeTab, setHomeTab] = useState<HomeTab>("overview");
  const floorMapRows = useRef<(() => FloorMapSaveRow[] | null) | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const router = useRouter();
  const { masked, ready: maskReady } = useMask();
  const {
    loaded: featuresLoaded, error: featuresError, enabled, isEnabled, collectionActive,
  } = useFeatures();
  const [featureError, setFeatureError] = useState<string | null>(null);
  // トップページは ?tab= で Site Overview / Floor Map が決まる。読む前に「無効」と判定しないよう、読んだかを持つ
  const [homeResolved, setHomeResolved] = useState(false);

  useEffect(() => {
    if (pathname !== "/") { setHomeResolved(false); return; }
    if (!maskReady) return;
    const requested = new URLSearchParams(window.location.search).get("tab");
    setHomeTab(resolveHomeTab(requested, masked));
    setHomeResolved(true);
  }, [pathname, maskReady, masked]);

  const currentFeature = featureForPath(pathname, homeTab);
  const decided = featuresLoaded && (pathname !== "/" || homeResolved);
  // トップページ（Site Overview）が無効で、ほかに有効な機能があればそちらへ移る
  const homeRedirect = decided && pathname === "/" && homeTab === "overview" && !isEnabled("overview")
    ? homeFallback(NAV_ITEMS, enabled) : null;

  useEffect(() => {
    if (!homeRedirect) return;
    if (homeRedirect === "/?tab=floormap") {
      setHomeTab("floormap");
      window.history.replaceState(null, "", homeRedirect);
    } else {
      router.replace(homeRedirect);
    }
  }, [homeRedirect, router]);

  useEffect(() => { setFeatureError(null); }, [currentFeature]);

  let content: ReactNode = children;
  if (!featuresLoaded) {
    // 状態を読めないとき（バックエンドに届かない等）は従来どおり画面を出す。読み込み中は出さない
    content = featuresError ? children : null;
  } else if (!decided || homeRedirect) {
    content = null;
  } else if (pathname === "/" && enabled.size === 0) {
    content = <AllDisabledPanel onOpenSettings={() => setModal("settings")} />;
  } else if (currentFeature && !isEnabled(currentFeature)) {
    content = <FeatureDisabledPanel id={currentFeature} />;
  } else if (currentFeature) {
    content = (
      <>
        <div className="px-6 pt-4"><NoPastDataNotice id={currentFeature} /></div>
        {children}
      </>
    );
  }

  const canPoll = collectionActive("ap_stats");
  const canSave = collectionActive("ap_metrics_log");
  const canSnapshot = isEnabled("overview") || isEnabled("floormap");

  useEffect(() => {
    registerM3e();
    setCollapsed(readCollapsed());
  }, []);

  // ページを移ったらドロワーは閉じる
  useEffect(() => { setDrawerOpen(false); }, [pathname]);

  // ドロワーは Esc で閉じる
  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setDrawerOpen(false); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  const toggleCollapsed = () => {
    setCollapsed((v) => {
      writeCollapsed(!v);
      return !v;
    });
  };

  const refreshAll = async () => {
    setRefreshing(true);
    try {
      // 表示中の SWR キャッシュをすべて取り直す（各ページの取得ロジックはそのまま）
      await mutate(() => true);
    } finally {
      setRefreshing(false);
    }
  };

  // ドロワー表示中は常に展開型（折りたたみはデスクトップのレールだけに効かせる）
  const compact = !narrow && collapsed;

  const registerFloorMapRows = useCallback(
    (getter: (() => FloorMapSaveRow[] | null) | null) => { floorMapRows.current = getter; },
    [],
  );
  const shellValue = useMemo<ShellContextValue>(
    () => ({ homeTab, setHomeTab, registerFloorMapRows }),
    [homeTab, registerFloorMapRows],
  );

  return (
    <ShellContext.Provider value={shellValue}>
      <div className={`app-shell ${compact ? "is-compact" : ""} ${narrow ? "is-narrow" : ""} ${banner ? "has-banner" : ""}`}>
        {narrow && drawerOpen && (
          <div className="app-scrim" onClick={() => setDrawerOpen(false)} aria-hidden="true" />
        )}
        <aside
          className={`app-sidebar ${narrow && drawerOpen ? "is-open" : ""}`}
          aria-hidden={narrow && !drawerOpen ? true : undefined}
          // ドロワーが閉じている間はフォーカスが入らないようにする
          inert={narrow && !drawerOpen ? ("" as unknown as boolean) : undefined}
        >
          <div className="app-sidebar-head">
            {narrow ? (
              <m3e-icon-button
                onClick={() => setDrawerOpen(false)}
                aria-label={t("nav.closeDrawer")}
                title={t("nav.closeDrawer")}
              >
                <m3e-icon name="close" />
              </m3e-icon-button>
            ) : (
              <m3e-icon-button
                onClick={toggleCollapsed}
                aria-label={compact ? t("nav.expand") : t("nav.collapse")}
                aria-expanded={!compact}
                title={compact ? t("nav.expand") : t("nav.collapse")}
              >
                <m3e-icon name={compact ? "menu" : "menu_open"} />
              </m3e-icon-button>
            )}
            {!compact && (
              <Link
                href="/"
                className="app-brand"
                title={t("app.subtitle")}
                // "/" に居るとページは作り直されないので、Floor Map 表示のまま残らないよう戻す
                onClick={() => { setHomeTab("overview"); setDrawerOpen(false); }}
              >
                {t("app.title")}
              </Link>
            )}
          </div>
          <NavRail
            compact={compact}
            onNavigate={() => setDrawerOpen(false)}
            onOpenSettings={() => { setDrawerOpen(false); setModal("settings"); }}
          />
          <SidebarSettings compact={compact} onExpand={() => { if (collapsed) toggleCollapsed(); }} />
        </aside>

        <div className="app-main">
          <div className="app-sticky">
            {banner}
            <div className="app-topbar">
              {narrow && (
                <m3e-icon-button
                  onClick={() => setDrawerOpen(true)}
                  aria-label={t("nav.openDrawer")}
                  aria-expanded={drawerOpen}
                  title={t("nav.openDrawer")}
                >
                  <m3e-icon name="menu" />
                </m3e-icon-button>
              )}
              {narrow && <span className="app-topbar-title">{t("app.title")}</span>}
              {/* 見出しの有効・無効スイッチ（51番）。今の画面の機能を切り替える */}
              {featuresLoaded && decided && currentFeature && (
                <div className="flex items-center gap-2 mr-auto pl-2 min-w-0" data-topbar-feature={currentFeature}>
                  <span className="text-sm font-bold truncate" style={{ color: "var(--text-primary)" }}>
                    {t(featureLabelKey(currentFeature))}
                  </span>
                  <FeatureSwitch id={currentFeature} onError={setFeatureError} />
                  {featureError && (
                    <span role="alert" className="text-xs truncate" style={{ color: "var(--red)" }} title={featureError}>
                      {featureError}
                    </span>
                  )}
                </div>
              )}
              <div className="app-topbar-actions">
                <m3e-button
                  variant="text"
                  onClick={refreshAll}
                  title={t("shell.refreshTitle")}
                  class={refreshing ? "is-spinning" : undefined}
                >
                  <m3e-icon slot="icon" name="refresh" />
                  {t("shell.refresh")}
                </m3e-button>
                {/* 手動実行は、その収集・機能が有効なときだけ出す（無効なら API も拒否される） */}
                {(canPoll || canSave || canSnapshot) && (
                  <Dropdown label={t("shell.run")} icon={<Play className="w-4 h-4" />}>
                    {(close) => (
                      <>
                        {canPoll && <PollNowButton asMenuItem onSuccess={() => { void mutate(() => true); }} />}
                        {canSave && (
                          <SaveNowButton
                            asMenuItem
                            getFloorMapRows={() => (collectionActive("floormap_log") ? floorMapRows.current?.() ?? null : null)}
                          />
                        )}
                        {canSnapshot && <SnapshotButton asMenuItem onOpen={() => { close(); setModal("snapshot"); }} />}
                      </>
                    )}
                  </Dropdown>
                )}
                <Dropdown ariaLabel={t("shell.settings")} icon={<Settings className="w-4 h-4" />}>
                  {(close) => (
                    <>
                      <SettingsButton asMenuItem onOpen={() => { close(); setModal("settings"); }} />
                      {isEnabled("overview") && (
                      <Link
                        href="/tags"
                        role="menuitem"
                        onClick={close}
                        className="w-full flex items-center gap-2 px-3 py-2 text-sm text-left transition-colors"
                        style={{ color: "var(--cyan)" }}
                        onMouseEnter={(e) => (e.currentTarget.style.backgroundColor = "var(--bg-hover)")}
                        onMouseLeave={(e) => (e.currentTarget.style.backgroundColor = "")}
                      >
                        <TagIcon className="w-4 h-4" />
                        {t("shell.tags")}
                      </Link>
                      )}
                    </>
                  )}
                </Dropdown>
              </div>
            </div>
          </div>
          <div className="app-content">{content}</div>
        </div>
      </div>
      {/* モーダルはドロップダウンの外で持つ（メニューを閉じても消えないように。描画は ModalShell が body へ） */}
      {modal === "settings" && <SettingsModal onClose={() => setModal(null)} />}
      {modal === "snapshot" && <SnapshotModal onClose={() => setModal(null)} />}
    </ShellContext.Provider>
  );
}
