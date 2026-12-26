

/** How current a chart's newest price is, in words the owner can read at a glance. */
export type Freshness = {
  level: "fresh" | "closed" | "stale" | "none";
  text: string;
};
