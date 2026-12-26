import { createTheme, type MantineColorsTuple } from "@mantine/core";

/** Dark-first desk theme. A cool charcoal ground, one indigo accent, and semantic colours that
 * are defined once in styles.css (--desk-gain, --desk-loss, --desk-warn, --desk-live) so every
 * price, money figure and status reads the same everywhere. */

// Mantine's dark scale: [0] is body text, [6] is a card, [7] is the page. Dimmed text (dark[2])
// is #8f9bad on #171d28, about 6:1, above the AA minimum of 4.5:1.
const dark: MantineColorsTuple = [
  "#c9d1dc",
  "#aeb8c6",
  "#8f9bad",
  "#6f7c90",
  "#3f4859",
  "#2d3543",
  "#1f2632",
  "#151a24",
  "#0f141c",
  "#0a0e14",
];

const FONT =
  'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif';

export const deskTheme = createTheme({
  primaryColor: "indigo",
  primaryShade: { light: 6, dark: 5 },
  colors: { dark },
  defaultRadius: "md",
  fontFamily: FONT,
  fontFamilyMonospace: 'ui-monospace, "SF Mono", Menlo, Consolas, monospace',
  /** A clear type scale: 12 / 14 / 16 / 18 / 22. Cards use at most two of these. */
  fontSizes: { xs: "12px", sm: "14px", md: "16px", lg: "18px", xl: "22px" },
  headings: {
    fontFamily: FONT,
    fontWeight: "650",
    sizes: {
      h1: { fontSize: "26px", lineHeight: "1.2" },
      h2: { fontSize: "22px", lineHeight: "1.25" },
      h3: { fontSize: "18px", lineHeight: "1.3" },
      h4: { fontSize: "16px", lineHeight: "1.35" },
    },
  },
  spacing: { xs: "8px", sm: "12px", md: "16px", lg: "20px", xl: "28px" },
  focusRing: "auto",
  respectReducedMotion: true,
  components: {
    Card: { defaultProps: { withBorder: true, radius: "md", padding: "md" } },
    Paper: { defaultProps: { radius: "md" } },
    Button: { defaultProps: { radius: "md" } },
    Badge: { defaultProps: { radius: "sm" } },
  },
});
