import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        bg: "#0a0e1a",
        cyan: {
          accent: "#00d4ff",
        },
        purple: {
          accent: "#7c3aed",
        },
      },
      fontFamily: {
        // 外部 CDN のフォントは読まない。端末にあるフォントで組む（globals.css の --app-font-*）
        mono: ["var(--app-font-mono)"],
        display: ["var(--app-font-sans)"],
      },
      borderRadius: {
        // M3 shape scale（rounded-lg = medium 12px）。カード・ボタン・パネルの角丸を揃える
        lg: "var(--md-sys-shape-corner-medium)",
        xl: "var(--md-sys-shape-corner-large)",
      },
    },
  },
  plugins: [],
};

export default config;
