import { Button, Stack } from "@mantine/core";
import { Component, type ErrorInfo, type ReactNode } from "react";
import { ErrorNote } from "@/components/States";

/** A page that crashes shows a plain message here instead of blanking the whole dashboard, so
 * the top bar and the stop button stay usable. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Page crashed", error, info.componentStack);
  }

  render() {
    if (this.state.error === null) return this.props.children;
    return (
      <Stack gap="md" data-testid="page-crashed">
        <ErrorNote
          message={`This page hit a problem: ${this.state.error.message}`}
          hint="Your trading is not affected. Try again, or open another page from the menu."
        />
        <div>
          <Button
            variant="light"
            onClick={() => {
              this.setState({ error: null });
            }}
          >
            Try again
          </Button>
        </div>
      </Stack>
    );
  }
}
