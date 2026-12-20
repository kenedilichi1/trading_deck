import { createTheme } from "@mantine/core";

/** Calm, high-contrast personal-finance theme: one accent colour (indigo), green for gains,
 * red for losses, and neutral slate greys everywhere else. */
export const deskTheme = createTheme({
  primaryColor: "indigo",
  defaultRadius: "md",
  fontFamily:
    'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif',
  headings: {
    fontFamily:
      'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif',
    fontWeight: "600",
  },
  components: {
    Card: {
      defaultProps: {
        withBorder: true,
        radius: "md",
        padding: "lg",
      },
    },
    Paper: {
      defaultProps: {
        radius: "md",
      },
    },
    Button: {
      defaultProps: {
        radius: "md",
      },
    },
  },
});
