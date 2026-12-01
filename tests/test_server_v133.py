#!/usr/bin/env python3
"""Tests for my2d-server v1.3.3 (USD parser fix for the verified
/market-prices shape) + v1.2/v1.3/v1.3.1/v1.3.2 regressions.

Run:  python3 tests/test_server_v133.py
Stdlib only. Imports server/server.py by file path; no real HTTP.

The shape below is the VERIFIED live shape, from Po's Dec 1 16:00:08
pm2 log ("SetLive prices slot 1600: keys ['as_of', 'currencies',
'gold', 'petrol', 'regions', 'world_gold']; gold keys ['quote',
'series', 'stale']; currencies: [{'series': {'id': 42, 'kind':
'currency', 'code': 'usd', ...}, 'quote': {'buy': '5210', 'sell':
'5310', ...}}]") plus the values the live server actually stored
(/api/prices Dec 1 18:15: gold grade "16peye", buy 10170000, sell
10270000, usd_mmk null). The currencies entry is verbatim from the
log fragment; the gold list order (15peye first) is deliberate — the
parser must PREFER 16peye by series.code, not by list order.

Root cause fixed here: the v1.3.2 parser looked for buy/sell at the
item's top level and for the code in top-level "code"/"name" keys,
but the real items carry the descriptor in item["series"] and the
prices in item["quote"], so every currency item looked anonymous and
usd_mmk stayed null. v1.3.3 teaches _price_item_code to read the
nested series dict, and _usd_from_item now returns the SELL price
(5310 — the displayed dollar price, consistent with gold's sell
display) instead of buy.
"""

import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(HERE, "..", "server", "server.py")

_spec = importlib.util.spec_from_file_location("my2d_server_v133", SERVER_PATH)
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)


def _usd_entry(code, buy, sell, extra_series=None):
    series = {"id": 42, "kind": "currency", "code": code,
              "slug": "currency-%s" % code.lower(),
              "name": {"en": "United States Dollar",
                       "my": "အမေရိကန် ဒေါ်လာ"},
              "unit": "unit", "quote_type": "two_way",
              "quote_currency": "MMK", "symbol": "$", "region": None}
    if extra_series:
        series.update(extra_series)
    quote = {"recorded_at": "2026-12-01T09:08:34+06:30",
             "date": "2026-12-01", "buy": buy, "buy_change": "30",
             "sell": sell, "sell_change": "-35", "source": "test"}
    return {"series": series, "quote": quote}


def _eur_entry():
    return {"series": {"id": 43, "kind": "currency", "code": "eur",
                       "slug": "currency-eur",
                       "name": {"en": "Euro", "my": "ယူရို"},
                       "unit": "unit", "quote_type": "two_way",
                       "quote_currency": "MMK", "symbol": "€",
                       "region": None},
            "quote": {"recorded_at": "2026-12-01T09:08:34+06:30",
                      "date": "2026-12-01", "buy": "6100",
                      "sell": "6200"}}


def _thb_entry():
    return {"series": {"id": 44, "kind": "currency", "code": "thb",
                       "slug": "currency-thb",
                       "name": {"en": "Thai Baht", "my": "ထိုင်းဘတ်"},
                       "unit": "unit", "quote_type": "two_way",
                       "quote_currency": "MMK", "symbol": "฿",
                       "region": None},
            "quote": {"recorded_at": "2026-12-01T09:08:34+06:30",
                      "date": "2026-12-01", "buy": "150",
                      "sell": "160"}}


def _gold_entry(code, buy, sell):
    return {"series": {"id": 1 if code == "16peye" else 2,
                       "kind": "gold", "code": code,
                       "slug": "gold-%s" % code,
                       "name": {"en": "16 Pe Ye" if code == "16peye"
                                else "15 Pe Ye",
                                "my": "၁၆ ပဲရည်" if code == "16peye"
                                else "၁၅ ပဲရည်"}},
            "quote": {"recorded_at": "2026-12-01T09:08:34+06:30",
                      "date": "2026-12-01", "buy": buy, "sell": sell},
            "stale": False}


# The verified Dec 1 16:00 answer (currencies verbatim from the log;
# gold 15peye deliberately listed first to prove preference).
VERIFIED_PAYLOAD = {
    "result": 1, "message": "success",
    "data": {
        "as_of": "2026-12-01T09:08:34+06:30",
        "currencies": [_usd_entry("usd", "5210", "5310"),
                       _eur_entry(), _thb_entry()],
        "gold": [_gold_entry("15peye", "9500000", "9600000"),
                 _gold_entry("16peye", "10170000", "10270000")],
        "petrol": [],
        "regions": [],
        "world_gold": {"price": 2650.5},
    },
}


class VerifiedShapeTests(unittest.TestCase):
    def test_usd_is_sell_not_buy(self):
        out = srv.extract_prices(VERIFIED_PAYLOAD)
        self.assertEqual(out["usd_mmk"], 5310.0)
        self.assertNotEqual(out["usd_mmk"], 5210.0)

    def test_gold_16peye_preferred_over_15peye_listed_first(self):
        out = srv.extract_prices(VERIFIED_PAYLOAD)
        self.assertIsNotNone(out["gold"])
        self.assertEqual(out["gold"]["grade"], "16peye")
        self.assertEqual(out["gold"]["buy"], 10170000.0)
        self.assertEqual(out["gold"]["sell"], 10270000.0)

    def test_full_payload_no_crash_and_top_keys_ignored(self):
        out = srv.extract_prices(VERIFIED_PAYLOAD)
        self.assertEqual(out["usd_mmk"], 5310.0)
        self.assertEqual(out["gold"]["grade"], "16peye")

    def test_series_code_case_insensitive(self):
        payload = {"data": {"currencies": [
            _usd_entry("USD", "5210", "5310")]}}
        self.assertEqual(srv.extract_prices(payload)["usd_mmk"], 5310.0)

    def test_slug_only_item_matches_by_substring(self):
        # No series.code at all — the slug still identifies the dollar.
        entry = _usd_entry("usd", "5210", "5310")
        del entry["series"]["code"]
        payload = {"data": {"currencies": [entry, _eur_entry()]}}
        self.assertEqual(srv.extract_prices(payload)["usd_mmk"], 5310.0)

    def test_missing_currencies_usd_null_gold_kept(self):
        payload = {"data": {"gold": [_gold_entry("16peye", "10170000",
                                                 "10270000")]}}
        out = srv.extract_prices(payload)
        self.assertIsNone(out["usd_mmk"])
        self.assertEqual(out["gold"]["sell"], 10270000.0)

    def test_usd_entry_without_quote_is_null(self):
        entry = {"series": {"id": 42, "kind": "currency", "code": "usd",
                            "slug": "currency-usd"}}
        payload = {"data": {"currencies": [entry, _eur_entry()],
                            "gold": [_gold_entry("16peye", "10170000",
                                                "10270000")]}}
        out = srv.extract_prices(payload)
        self.assertIsNone(out["usd_mmk"])
        self.assertEqual(out["gold"]["sell"], 10270000.0)

    def test_sell_missing_falls_back_to_buy(self):
        entry = _usd_entry("usd", "5210", None)
        del entry["quote"]["sell"]
        payload = {"data": {"currencies": [entry]}}
        self.assertEqual(srv.extract_prices(payload)["usd_mmk"], 5210.0)

    def test_rate_only_falls_back_to_mid(self):
        entry = {"series": {"id": 42, "kind": "currency", "code": "usd"},
                 "quote": {"rate": "5250"}}
        payload = {"data": {"currencies": [entry]}}
        self.assertEqual(srv.extract_prices(payload)["usd_mmk"], 5250.0)

    def test_comma_string_sell_parses(self):
        entry = _usd_entry("usd", "5,210", "5,310")
        payload = {"data": {"currencies": [entry]}}
        self.assertEqual(srv.extract_prices(payload)["usd_mmk"], 5310.0)

    def test_gold_dict_keyed_by_grade_still_works(self):
        payload = {"data": {
            "gold": {"16peye": {"buy": "10,170,000",
                                "sell": "10,270,000"},
                     "15peye": {"buy": 9500000, "sell": 9600000}},
            "currencies": [_usd_entry("usd", "5210", "5310")]}}
        out = srv.extract_prices(payload)
        self.assertEqual(out["gold"]["grade"], "16peye")
        self.assertEqual(out["gold"]["sell"], 10270000.0)
        self.assertEqual(out["usd_mmk"], 5310.0)

    def test_price_item_code_reads_nested_series(self):
        self.assertEqual(
            srv._price_item_code({"series": {"code": "usd"}}), "usd")
        # A top-level code still wins over the nested series code.
        self.assertEqual(
            srv._price_item_code({"code": "EUR",
                                  "series": {"code": "usd"}}), "eur")
        self.assertEqual(srv._price_item_code({"series": {}}), "")


if __name__ == "__main__":
    unittest.main()
