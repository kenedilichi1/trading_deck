import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { renderAt } from "@tests/support/mockApi";
import { PageHeader, Stat } from "@/components/ui/Layout";

describe("PageHeader", () => {
  it("has one h1 with the description and actions beside it", () => {
    renderAt(
      <PageHeader
        title="Charts"
        description="Prices"
        actions={<button>Go</button>}
      />,
    );
    expect(
      screen.getByRole("heading", { level: 1, name: "Charts" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Prices")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go" })).toBeInTheDocument();
  });
});

describe("Stat", () => {
  it("shows label, value and hint", () => {
    renderAt(<Stat label="Balance" value="$100" hint="as of now" />);
    expect(screen.getByText("Balance")).toBeInTheDocument();
    expect(screen.getByText("$100")).toBeInTheDocument();
    expect(screen.getByText("as of now")).toBeInTheDocument();
  });
  it("shows a skeleton instead of the value while loading", () => {
    renderAt(<Stat label="Balance" value="$100" loading />);
    expect(screen.queryByText("$100")).toBeNull();
    expect(screen.getByTestId("stat-loading")).toBeInTheDocument();
  });
});
