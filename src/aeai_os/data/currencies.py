"""Shared minor-unit rules and currency validation for single-total reports."""

from __future__ import annotations

import re

# ISO 4217 minor units. Deliberately reject unknown codes and non-money units.
_TWO = """
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BMD BND BOB BOV BRL BSD BTN BWP
BYN BZD CAD CDF CHE CHF CHW CNY COP COU CRC CUC CUP CVE CZK DKK DOP DZD EGP ERN ETB EUR
FJD FKP GBP GEL GHS GIP GMD GTQ GYD HKD HNL HTG HUF IDR ILS INR IRR JMD KES KGS KHR KPW
KYD KZT LAK LBP LKR LRD LSL MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN
NAD NGN NIO NOK NPR NZD PAB PEN PGK PHP PKR PLN QAR RON RSD RUB SAR SBD SCR SDG SEK SGD
SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TOP TRY TTD TWD TZS UAH USD USN UYU UZS
VED VES WST XCD XCG YER ZAR ZMW ZWG
"""
PLACES = {
    code: places
    for places, group in (
        (0, "BIF CLP DJF GNF ISK JPY KMF KRW PYG RWF UGX UYI VND VUV XAF XOF XPF"),
        (2, _TWO),
        (3, "BHD IQD JOD KWD LYD OMR TND"),
        (4, "CLF UYW"),
    )
    for code in group.split()
}
SYMBOLS = {
    "€": {"EUR"},
    "£": {"GBP"},
    "₹": {"INR"},
    "¥": {"JPY", "CNY"},
    "$": {"USD", "AUD", "CAD", "NZD", "SGD", "HKD", "MXN", "TWD", "BRL"},
}

_DEFAULTS = {"£": "GBP", "€": "EUR", "₹": "INR", "¥": "JPY", "$": "USD"}
_MIXED = "Mixed currencies. Separate the export by currency or import it in Payment Review."


class SingleCurrency:
    """Validate every declared currency and symbol before publishing a scalar total."""

    def __init__(self, column: str, declared: bool, error: type[ValueError]):
        self.declared = declared
        self.error = error
        self.code = ""
        for marker in re.split("[^A-Z]+", column.upper()):
            if marker in PLACES:
                self._accept(marker)

    def _accept(self, code: str) -> None:
        if code not in PLACES:
            raise self.error("Provide a supported currency code on every row.")
        if self.code and code != self.code:
            raise self.error(_MIXED)
        self.code = code

    def add(self, raw: object, code: object = None) -> None:
        if self.declared:
            self._accept(str(code or "").strip().upper())
        text = str(raw or "")
        if text.isascii() and "$" not in text:
            return
        for symbol, allowed in SYMBOLS.items():
            if symbol in text:
                if self.code and self.code not in allowed:
                    raise self.error(_MIXED)
                if not self.code:
                    self.code = _DEFAULTS[symbol]

    @property
    def currency(self) -> str:
        # Older procurement demos have no currency metadata.
        return self.code or "USD"
