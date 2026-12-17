import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { RELEASE_DATES_INFO_TEXT, ReleaseDates } from "@/components/film/ReleaseDates";
import type { ReleaseDate } from "@/api/types";

/** Three US rows — the theatrical arc plus the home release, digital (D-26; physical is no
 *  longer displayable, NEU-1542) — and one GB (origin-country) theatrical row. `type_label` is the backend's own short bucket label, the
 *  string `public.release` emits for each TMDB type. */
const multiCountryDates: ReleaseDate[] = [
  {
    country: "US",
    release_type: 3,
    type_label: "Wide",
    date: "2026-06-25T00:00:00Z",
    certification: "PG-13",
  },
  {
    country: "US",
    release_type: 4,
    type_label: "Digital",
    date: "2026-06-25T23:30:00Z", // late-UTC instant — must NOT roll to Jun 26
    certification: "",
  },
  {
    country: "US",
    release_type: 2,
    type_label: "Limited",
    date: "2026-06-10T00:00:00Z",
    certification: null,
  },
  {
    country: "GB",
    release_type: 3,
    type_label: "Wide",
    date: "2026-07-04T00:00:00Z",
    certification: null,
  },
];

/** Single-country slice (no GB row). */
const singleCountryDates: ReleaseDate[] = [
  {
    country: "US",
    release_type: 3,
    type_label: "Wide",
    date: "2026-06-25T00:00:00Z",
    certification: "PG-13",
  },
  {
    country: "US",
    release_type: 4,
    type_label: "Digital",
    date: "2026-08-12T00:00:00Z",
    certification: null,
  },
];

describe("ReleaseDates", () => {
  describe("with multiple countries", () => {
    it("renders a section heading", () => {
      render(<ReleaseDates dates={multiCountryDates} />);
      expect(screen.getByRole("heading", { name: /release dates/i })).toBeInTheDocument();
    });

    it("shows type_label for each row, the home release included", () => {
      render(<ReleaseDates dates={multiCountryDates} />);
      expect(screen.getAllByText("Wide")).toHaveLength(2);
      expect(screen.getByText("Digital")).toBeInTheDocument();
      expect(screen.getByText("Limited")).toBeInTheDocument();
    });

    it("shows UTC-formatted date in a <time dateTime={iso}> element", () => {
      render(<ReleaseDates dates={multiCountryDates} />);
      // Two rows share Jun 25 — getAllByText to avoid "multiple elements" error
      expect(screen.getAllByText("Jun 25, 2026")).toHaveLength(2);
      expect(screen.getByText("Jul 4, 2026")).toBeInTheDocument();
      // Verify <time> elements carry the ISO datetime attribute
      const timeEls = document.querySelectorAll("time[dateTime]");
      const dateTimes = Array.from(timeEls).map((el) => el.getAttribute("dateTime"));
      expect(dateTimes).toContain("2026-06-25T00:00:00Z");
      expect(dateTimes).toContain("2026-07-04T00:00:00Z");
    });

    it("late-UTC instant (T23:30:00Z) does NOT roll the day — stays Jun 25", () => {
      render(<ReleaseDates dates={multiCountryDates} />);
      // The Digital row has date 2026-06-25T23:30:00Z — must display as Jun 25, NOT Jun 26
      const timeEl = document.querySelector('time[dateTime="2026-06-25T23:30:00Z"]');
      expect(timeEl).not.toBeNull();
      expect(timeEl?.textContent).toBe("Jun 25, 2026");
    });

    it("does not render the certification on release-date rows", () => {
      render(<ReleaseDates dates={multiCountryDates} />);
      expect(screen.queryByText("PG-13")).not.toBeInTheDocument();
    });

    it("shows country tag for each row when multiple distinct countries", () => {
      render(<ReleaseDates dates={multiCountryDates} />);
      // There are three "US" rows and one "GB" row
      expect(screen.getAllByText("US")).toHaveLength(3);
      expect(screen.getByText("GB")).toBeInTheDocument();
    });
  });

  describe("which dates we show (ADR-0024, amended by NEU-3086 D-5)", () => {
    it("prints no caption under the heading", () => {
      render(<ReleaseDates dates={multiCountryDates} />);
      expect(screen.queryByText(/US dates, plus theatrical dates/)).toBeNull();
    });

    it("says it in a panel beside the heading instead", async () => {
      render(<ReleaseDates dates={multiCountryDates} />);
      expect(screen.getByRole("heading", { name: "Release dates" })).toBeInTheDocument();
      await userEvent.click(screen.getByRole("button", { name: "About which dates we show" }));
      const panel = screen.getByRole("dialog", { name: "Which dates we show" });
      expect(panel).toHaveTextContent(RELEASE_DATES_INFO_TEXT);
      expect(RELEASE_DATES_INFO_TEXT).toBe(
        "US dates, plus theatrical dates in the film's own country. We leave out other countries' dates.",
      );
    });
  });

  describe("with a single country", () => {
    it("renders a section heading", () => {
      render(<ReleaseDates dates={singleCountryDates} />);
      expect(screen.getByRole("heading", { name: /release dates/i })).toBeInTheDocument();
    });

    it("shows country tag even when all rows share one country", () => {
      render(<ReleaseDates dates={singleCountryDates} />);
      expect(screen.getAllByText("US")).toHaveLength(2);
    });
  });

  describe("empty case", () => {
    it("renders nothing when dates is empty", () => {
      const { container } = render(<ReleaseDates dates={[]} />);
      expect(container.firstChild).toBeNull();
      expect(screen.queryByRole("heading", { name: /release dates/i })).toBeNull();
      expect(screen.queryByRole("button", { name: "About which dates we show" })).toBeNull();
    });
  });

  it("puts the US rows first, the rest in the API's order", () => {
    const { container } = render(
      <ReleaseDates
        dates={[
          { ...multiCountryDates[3], type_label: "GB wide" },
          { ...multiCountryDates[2], type_label: "US limited" },
          { ...multiCountryDates[0], country: "FR", type_label: "FR wide" },
          { ...multiCountryDates[0], type_label: "US wide" },
        ]}
      />,
    );
    const rows = Array.from(container.querySelectorAll("li")).map(
      (li) => li.querySelector("span")?.textContent,
    );
    expect(rows).toEqual(["US limited", "US wide", "GB wide", "FR wide"]);
  });
});
