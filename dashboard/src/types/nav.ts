import type { Icon } from "@tabler/icons-react";

export interface NavItem {
  to: string;
  label: string;
  icon: Icon;
  /** One line shown in the command palette. */
  hint: string;
  /** Extra path prefixes (old routes) that count as this page. */
  aliases?: string[];
  /** Carry the selected run along when navigating here. */
  keepRun?: boolean;
}

export interface NavSection {
  title: string;
  items: NavItem[];
}
