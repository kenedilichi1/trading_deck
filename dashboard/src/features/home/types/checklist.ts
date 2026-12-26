import type { Icon } from "@tabler/icons-react";

export interface ChecklistStep {
  done: boolean;
  label: string;
  to: string;
  icon: Icon;
}
