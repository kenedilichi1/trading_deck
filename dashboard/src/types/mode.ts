

/** What to call a replay of the whole desk on saved prices. On a demo account that is a
 * "practice run". On a Live account the word practice (like demo or fake money) must not appear:
 * it would read as if real money were not at stake, so it is called a simulation. */
export interface RunWords {
  /** "Practice run" / "Simulation" */
  title: string;
  plural: string;
  lower: string;
  lowerPlural: string;
  /** One sentence on what it is. */
  blurb: string;
  /** Label for the starting balance field. */
  balanceLabel: string;
}
