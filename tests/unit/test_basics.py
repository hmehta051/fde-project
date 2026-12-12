from datetime import datetime

import pytest

from samadhan.formatting import inr, pct, ratio_pct
from samadhan.timeutil import fmt_date, fmt_dt, fmt_time, parse_date, parse_ts


class TestTime:
    def test_z_suffix_is_ist_wall_clock_not_utc(self):
        # The customer announces this instant as "Tue 15 Dec, 10:00 AM IST".
        assert parse_ts("2026-12-15T10:00:00Z") == datetime(2026, 12, 15, 10, 0)

    def test_explicit_offset_is_normalised_to_ist(self):
        assert parse_ts("2026-12-15T04:30:00+00:00") == datetime(2026, 12, 15, 10, 0)

    @pytest.mark.parametrize("value", [None, "", "not a date", "2026-13-45T00:00:00Z"])
    def test_unparseable_returns_none(self, value):
        assert parse_ts(value) is None

    def test_parse_date(self):
        assert parse_date("2026-12-24").isoformat() == "2026-12-24"
        assert parse_date("2026-12-24T11:00:00Z").isoformat() == "2026-12-24"
        assert parse_date(None) is None

    @pytest.mark.parametrize(
        ("moment", "expected"),
        [
            (datetime(2026, 12, 15, 10, 0), "Tue 15 Dec 2026, 10:00 AM IST"),
            (datetime(2026, 12, 24, 19, 30), "Thu 24 Dec 2026, 7:30 PM IST"),
            (datetime(2026, 12, 1, 0, 5), "Tue 1 Dec 2026, 12:05 AM IST"),
            (datetime(2026, 12, 1, 12, 0), "Tue 1 Dec 2026, 12:00 PM IST"),
        ],
    )
    def test_formatting(self, moment, expected):
        assert fmt_dt(moment) == expected

    def test_none_passthrough(self):
        assert fmt_dt(None) is None and fmt_date(None) is None

    def test_fmt_time(self):
        assert fmt_time(datetime(2026, 1, 1, 23, 59)) == "11:59 PM"


class TestFormatting:
    @pytest.mark.parametrize(
        ("amount", "expected"),
        [
            (0, "₹0"),
            (999, "₹999"),
            (6250, "₹6,250"),
            (25000, "₹25,000"),
            (150000, "₹1,50,000"),
            (10000000, "₹1,00,00,000"),
        ],
    )
    def test_inr_uses_indian_grouping(self, amount, expected):
        assert inr(amount) == expected

    def test_pct(self):
        assert pct(84.0) == "84%"
        assert pct(88.372) == "88.4%"

    def test_ratio_pct(self):
        assert ratio_pct(38, 43) == 88.4
        assert ratio_pct(1, 0) is None
