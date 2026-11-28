/**
 * M3E（@m3e/web）のカスタム要素を JSX で書くための型。
 *
 * React 18 はカスタム要素の属性を文字列で setAttribute する。真偽属性に `false` を
 * 渡すと "false" という値で付いてしまう（= 真になる）ので、真偽属性は
 * `""`（付ける）/ `undefined`（付けない）だけを受け付ける型にしてある（lib/m3e.ts の `flag()`）。
 */
import type { DetailedHTMLProps, HTMLAttributes } from "react";

type Flag = "" | undefined;

type M3eBase = DetailedHTMLProps<HTMLAttributes<HTMLElement>, HTMLElement> & {
  class?: string;
  slot?: string;
};

declare global {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace JSX {
    interface IntrinsicElements {
      "m3e-nav-rail": M3eBase & { mode?: "compact" | "expanded" | "auto" };
      "m3e-nav-item": M3eBase & {
        href?: string;
        selected?: Flag;
        disabled?: Flag;
        "disabled-interactive"?: Flag;
      };
      "m3e-icon": M3eBase & { name: string; filled?: Flag };
      "m3e-icon-button": M3eBase & {
        variant?: "standard" | "outlined" | "tonal" | "filled";
        size?: "extra-small" | "small" | "medium" | "large" | "extra-large";
        toggle?: Flag;
        selected?: Flag;
        disabled?: Flag;
      };
      "m3e-button": M3eBase & {
        variant?: "text" | "outlined" | "tonal" | "filled" | "elevated";
        size?: "extra-small" | "small" | "medium" | "large" | "extra-large";
        disabled?: Flag;
        "disabled-interactive"?: Flag;
      };
      "m3e-switch": M3eBase & { checked?: Flag; disabled?: Flag; icons?: "none" | "selected" | "both" };
      "m3e-segmented-button": M3eBase & { disabled?: Flag };
      "m3e-button-segment": M3eBase & { checked?: Flag; value?: string; disabled?: Flag };
    }
  }
}

export {};
