"""Nationwide Philippine booking closures in Manila local dates."""
from datetime import timedelta

# Recurring fixed dates under RA 9492, RA 9256, and RA 10966.
FIXED_HOLIDAYS = frozenset({
    (1, 1), (4, 9), (5, 1), (6, 12), (8, 21), (11, 1), (11, 30),
    (12, 8), (12, 25), (12, 30), (12, 31),
})

# Movable and additional non-working dates from annual and supplemental proclamations.
# https://pco.gov.ph/wp-content/uploads/2025/09/20250903-PROC-1006-FRM.pdf
# https://pco.gov.ph/wp-content/uploads/2026/05/20260521-PROC-1264-FRM.pdf
# https://pco.gov.ph/issuances/proclamation-no-1427-declaring-the-regular-holidays-and-special-non-working-days-for-the-year-2027/
PROCLAIMED_HOLIDAYS = {
    2026: {(2, 17), (3, 20), (4, 2), (4, 3), (4, 4), (5, 27), (11, 2), (12, 24)},
    2027: {(2, 6), (3, 25), (3, 26), (3, 27), (11, 2), (12, 24)},
}


def is_philippine_holiday(day):
    month_day = (day.month, day.day)
    national_heroes_day = day.month == 8 and day.weekday() == 0 and (day + timedelta(days=7)).month == 9
    return (month_day in FIXED_HOLIDAYS or national_heroes_day
            or month_day in PROCLAIMED_HOLIDAYS.get(day.year, ()))
