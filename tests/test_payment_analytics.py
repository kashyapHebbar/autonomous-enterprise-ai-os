"""Legacy one-currency reports must agree and keep their row signals separate from AP cases."""

import pytest

from aeai_os.analytics.kpis import AnalyticsError, analyze_procurement_dataset
from aeai_os.data.duckdb_engine import DuckDBDatasetAdapter, analyze_procurement_out_of_core
from aeai_os.scaling.risk import latest_scan, process_next, start_scan
from aeai_os.scaling.summary import ScalingError, stream_financial_summary


@pytest.mark.parametrize(
    ("column", "first", "second"),
    [
        ("amount,currency", "1000,USD", "1000,EUR"),
        ("amount", "$200", "€25"),
        ("amount_eur", "1000", "£1"),
        ("amount,currency_code", "1000,INR", "120,"),
        ("amount,invoice_currency", "1000,ZZZ", "120,ZZZ"),
    ],
)
def test_every_single_currency_path_stops_before_publishing_misleading_totals(
    tmp_path, column, first, second
):
    path = tmp_path / "data.csv"
    path.write_text(
        f"supplier,category,{column}\n"
        + "Acme,Supplies,"
        + first
        + "\n"
        + "Fern,Services,"
        + second
        + "\n"
    )
    with pytest.raises(AnalyticsError, match="currenc"):
        analyze_procurement_dataset(DuckDBDatasetAdapter.from_path(path))
    with pytest.raises(AnalyticsError, match="currenc"):
        analyze_procurement_out_of_core(path)
    with pytest.raises(ScalingError, match="currenc"):
        stream_financial_summary(path)
    db = tmp_path / "risk.db"
    start_scan("r", path, "org", "ws", db_path=db)
    process_next(db_path=db)
    status = latest_scan("r", "org", "ws", db_path=db)
    assert status["status"] == "failed" and not status["result"]
    assert "currenc" in status["error"]


@pytest.mark.parametrize(
    ("rows", "flags"),
    [
        ("Acme,I-223,10,A\nBeta,I-223,10,B\n", 0),
        ("Acme,I-223,10,A\nAcme,I-223,10,A\nAcme,I-223,10,A\n", 0),
        ("Acme,I-223,10,A\nAcme,I223,10,B\n", 2),
    ],
)
def test_procurement_scopes_duplicate_signals_to_supplier_and_distinct_postings(
    tmp_path, rows, flags
):
    path = tmp_path / "invoices.csv"
    path.write_text(
        "supplier,invoice_id,amount,posting_id,category,date,currency\n"
        + "".join(line + ",Office,2026-04-06,CAD\n" for line in rows.splitlines())
    )
    small = analyze_procurement_dataset(DuckDBDatasetAdapter.from_path(path)).to_dict()
    large = analyze_procurement_out_of_core(path)
    assert small["dataset"]["currency"] == large["dataset"]["currency"] == "CAD"
    assert small["dataset"]["currency_symbol"] == "CAD "
    assert small["anomalies"] == large["anomalies"]
    assert len(small["anomalies"]) == flags
    assert stream_financial_summary(path)["currency"] == "CAD"
