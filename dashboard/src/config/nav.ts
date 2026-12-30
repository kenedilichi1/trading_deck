import { IconCalendarEvent, IconChartBar, IconChartCandle, IconCompass, IconCurrencyBitcoin, IconDatabase, IconFlask, IconHome, IconNews, IconShieldCheck, IconSparkles, IconWallet } from "@tabler/icons-react";
import type { NavItem, NavSection } from "@/types/nav";

export const NAV_SECTIONS: NavSection[] = [
  {
    title: "Desk",
    items: [
      { to: "/", label: "Home", icon: IconHome, hint: "Am I OK? Status, today and what to do next", keepRun: true },
      { to: "/safety", label: "Safety", icon: IconShieldCheck, hint: "Stop or resume all trading", aliases: ["/system"], keepRun: true },
    ],
  },
  {
    title: "Trade",
    items: [
      { to: "/strategies", label: "Strategies", icon: IconSparkles, hint: "Pick a strategy and test it", aliases: ["/run"] },
      {
        to: "/results",
        label: "Results",
        icon: IconChartBar,
        hint: "What each test or replay did, and why",
        aliases: ["/decisions", "/journal", "/jobs"],
        keepRun: true,
      },
    ],
  },
  {
    title: "Market",
    items: [
      { to: "/charts", label: "Charts", icon: IconChartCandle, hint: "Prices, sessions and news events" },
      { to: "/crypto", label: "Crypto", icon: IconCurrencyBitcoin, hint: "Gate.io funding rates, pairs and crypto strategies" },
      { to: "/news", label: "News", icon: IconNews, hint: "Market now: currency shocks, calendar, headlines" },
      { to: "/day-review", label: "Day review", icon: IconCalendarEvent, hint: "What each strategy would have done on a day" },
    ],
  },
  {
    title: "Set up",
    items: [
      { to: "/risk", label: "My money & risk", icon: IconWallet, hint: "How much you can lose, in dollars", aliases: ["/settings"] },
      { to: "/data", label: "Market data", icon: IconDatabase, hint: "Is the price history complete?" },
      { to: "/get-started", label: "Get started", icon: IconCompass, hint: "First-time setup, step by step" },
    ],
  },
  {
    title: "Lab",
    items: [{ to: "/research", label: "Research lab", icon: IconFlask, hint: "Stress tests and regimes for a strategy" }],
  },
];

export const ALL_NAV_ITEMS: NavItem[] = NAV_SECTIONS.flatMap((s) => s.items);

export function isActivePath(item: NavItem, pathname: string): boolean {
  if (item.to === "/") return pathname === "/";
  return [item.to, ...(item.aliases ?? [])].some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

