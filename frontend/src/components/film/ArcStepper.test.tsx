import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ArcStage } from "@/api/types";
import { ArcStepper } from "@/components/film/ArcStepper";

const STEPS = ["In development", "Shooting", "Wrapped", "Released"];

function currentLabel(): string | null | undefined {
  const current = document.querySelectorAll('[aria-current="step"]');
  expect(current).toHaveLength(1);
  return current[0].textContent;
}

describe("ArcStepper", () => {
  it("renders exactly the four reachable stages, in order", () => {
    render(<ArcStepper current="wrapped" />);
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(STEPS);
  });

  it("does not render removed stages", () => {
    render(<ArcStepper current="wrapped" />);
    for (const label of ["Announced", "Cast", "Dated", "Trailer"]) {
      expect(screen.queryByText(label)).not.toBeInTheDocument();
    }
  });

  it("highlights exactly the current stage with text-blue-400", () => {
    render(<ArcStepper current="wrapped" />);
    expect(document.querySelectorAll('[aria-current="step"]')).toHaveLength(1);
    expect(screen.getByText("Wrapped")).toHaveClass("text-blue-400");
  });

  it("does not highlight non-current stages", () => {
    render(<ArcStepper current="wrapped" />);
    expect(screen.getByText("In development")).not.toHaveClass("text-blue-400");
    expect(screen.getByText("Shooting")).not.toHaveClass("text-blue-400");
    expect(screen.getByText("Released")).not.toHaveClass("text-blue-400");
  });

  it.each([
    ["in_development", "In development"],
    ["shooting", "Shooting"],
    ["wrapped", "Wrapped"],
    ["released", "Released"],
  ] as const)("marks %s as %s", (stage, label) => {
    render(<ArcStepper current={stage} />);
    expect(currentLabel()).toBe(label);
  });

  it.each(["announced", "in_limbo"])(
    "marks the first step for a stage it does not know (%s)",
    (stage) => {
      // An older API sends `announced`; the label reads it as In development, so the stepper
      // agrees with it rather than marking no step (NEU-3083, D-6).
      render(<ArcStepper current={stage as ArcStage} />);
      expect(currentLabel()).toBe("In development");
      expect(document.querySelectorAll(".bg-blue-700")).toHaveLength(0);
    },
  );
});
