import { Spotlight, spotlight, type SpotlightActionData } from "@mantine/spotlight";
import { IconSearch } from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";
import { ALL_NAV_ITEMS } from "@/config/nav";

/** Ctrl/Cmd+K: type a page name, press Enter. Pages only; it never runs anything that writes. */
export function CommandPalette({ search }: { search: string }) {
  const navigate = useNavigate();
  const actions: SpotlightActionData[] = ALL_NAV_ITEMS.map((item) => ({
    id: item.to,
    label: item.label,
    description: item.hint,
    leftSection: <item.icon size={20} stroke={1.6} />,
    onClick: () => {
      void navigate({ pathname: item.to, search: item.keepRun ? search : "" });
    },
  }));
  return (
    <Spotlight
      actions={actions}
      shortcut={["mod + K"]}
      highlightQuery
      limit={12}
      nothingFound="No page matches. Try “news”, “risk” or “charts”."
      searchProps={{ leftSection: <IconSearch size={18} />, placeholder: "Jump to a page…" }}
    />
  );
}

export function openCommandPalette() {
  spotlight.open();
}
