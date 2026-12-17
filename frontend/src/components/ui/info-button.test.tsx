import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { InfoButton } from "@/components/ui/info-button";

function renderButton() {
  return render(
    <div>
      <h2>Release dates</h2>
      <InfoButton label="About which dates we show" title="Which dates we show">
        <p>US dates only.</p>
      </InfoButton>
      <p>Outside the panel</p>
    </div>,
  );
}

const button = () => screen.getByRole("button", { name: "About which dates we show" });

describe("InfoButton (NEU-3086, D-1)", () => {
  it("is named for what it explains, and starts closed", () => {
    renderButton();
    expect(button()).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("opens by click into a dialog named by its title", async () => {
    renderButton();
    await userEvent.click(button());
    const panel = screen.getByRole("dialog", { name: "Which dates we show" });
    expect(panel).toHaveTextContent("US dates only.");
  });

  it("does not open on hover", async () => {
    renderButton();
    await userEvent.hover(button());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it.each(["{Enter}", " "])("opens by keyboard (%s)", async (key) => {
    renderButton();
    button().focus();
    await userEvent.keyboard(key);
    expect(screen.getByRole("dialog", { name: "Which dates we show" })).toBeInTheDocument();
  });

  it("moves focus into the panel, and Escape closes it and returns focus to the button", async () => {
    renderButton();
    await userEvent.click(button());
    const panel = screen.getByRole("dialog");
    expect(panel).toHaveFocus();

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(button()).toHaveFocus();
  });

  it("closes on a click outside, and on a second press", async () => {
    renderButton();
    await userEvent.click(button());
    await userEvent.click(screen.getByText("Outside the panel"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await userEvent.click(button());
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await userEvent.click(button());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("sits beside the heading, so the heading's name is unchanged", () => {
    renderButton();
    expect(screen.getByRole("heading", { level: 2 })).toHaveAccessibleName("Release dates");
  });
});
