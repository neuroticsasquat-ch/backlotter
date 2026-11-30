"""How a mail spells a day (NEU-2599). One place, so the digest and the deletion notice cannot
spell the same day two ways.

Fixed English names rather than `strftime("%A")`/`"%B"`, which follow the process locale: a
container started with another `LC_TIME` would otherwise mail the date in that language. The
spelling matches the feed's day heading (`public.service._day_heading`)."""

from datetime import date

DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def day_heading(d: date) -> str:
    """ "Monday, December 14, 2026" — the feed's day heading, spelled the same way."""
    return f"{DAY_NAMES[d.weekday()]}, {MONTH_NAMES[d.month - 1]} {d.day}, {d.year}"
