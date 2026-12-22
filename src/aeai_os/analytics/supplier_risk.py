from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any


@dataclass
class SupplierRiskTotals:
    count: int = 0
    exposure: float = 0.0
    peak: int = 0

    def add(self, anomaly: dict[str, Any]) -> None:
        self.count += 1
        self.exposure += float(anomaly.get("amount") or 0)
        self.peak = max(self.peak, int(anomaly.get("risk_score") or 0))


def build_supplier_risk_profiles(
    spend_by_supplier: list[dict[str, Any]],
    anomalies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    totals: dict[str, SupplierRiskTotals] = defaultdict(SupplierRiskTotals)
    for anomaly in anomalies:
        totals[str(anomaly.get("supplier") or "<missing>")].add(anomaly)
    return profiles_from_totals(spend_by_supplier, totals)


def profiles_from_totals(
    spend_by_supplier: list[dict[str, Any]],
    totals: dict[str, SupplierRiskTotals],
) -> list[dict[str, Any]]:
    profiles = []
    for supplier in spend_by_supplier:
        name = str(supplier.get("supplier") or "<missing>")
        share = float(supplier.get("share") or 0)
        spend = float(supplier.get("spend") or 0)
        stats = totals.get(name, SupplierRiskTotals())
        concentration_component = min(50, round(share * 100 * 0.5))
        anomaly_component = round(stats.peak * 0.5)
        score = min(100, concentration_component + anomaly_component)
        factors = []
        if share >= 0.4:
            factors.append("High supplier concentration")
        if stats.count:
            factors.append(f"{stats.count} flagged transaction(s)")
        if stats.exposure and spend:
            factors.append(f"{stats.exposure / spend:.0%} of supplier spend is flagged")
        profiles.append(
            {
                "supplier": name,
                "risk_score": score,
                "risk_level": "high" if score >= 60 else "medium" if score >= 30 else "low",
                "spend": round(spend, 4),
                "spend_share": round(share, 4),
                "anomaly_count": stats.count,
                "anomaly_exposure": round(stats.exposure, 4),
                "risk_factors": factors or ["No elevated internal risk signals"],
            }
        )
    return sorted(profiles, key=lambda item: (-item["risk_score"], -item["spend"]))
