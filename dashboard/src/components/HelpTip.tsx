import { ActionIcon, Tooltip } from "@mantine/core";
import { IconHelpCircle } from "@tabler/icons-react";

/** Tiny `?` helper beside an unavoidable trading word. One-sentence plain-English explanation. */
export function HelpTip({ text, label = "What does this mean?" }: { text: string; label?: string }) {
  return (
    <Tooltip label={text} multiline w={260} withArrow withinPortal>
      <ActionIcon
        variant="subtle"
        color="gray"
        size="xs"
        aria-label={label}
        style={{ verticalAlign: "middle" }}
      >
        <IconHelpCircle size={14} />
      </ActionIcon>
    </Tooltip>
  );
}
