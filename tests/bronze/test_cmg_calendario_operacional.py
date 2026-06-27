from __future__ import annotations

from diferencias_compra.bronze.cmg import BronzeCmgBuilder


def test_bronze_cmg_202604_usa_calendario_con_hora_25() -> None:
    builder = BronzeCmgBuilder(periodo="202604")

    assert builder.periodo == "202604"
    assert builder.base_quarters_without_dst() == 2880
    assert builder.expected_quarters() == 2884

    assert builder.allows_hora_25() is True
    assert builder.hour_min() == 1
    assert builder.hour_max() == 25
    assert builder.allowed_minutes() == [0, 15, 30, 45]
    assert builder.expected_interval() == 15

    classification = builder.classify_quarter_count(actual_quarters=2884)

    assert classification["is_valid"] is True
    assert classification["expected_quarters"] == 2884
    assert classification["actual_quarters"] == 2884
    assert classification["delta_expected_quarters"] == 4
    assert classification["classification"] == "mes_con_retraso_reloj_una_hora"


def test_bronze_cmg_202604_rechaza_cantidad_normal_si_hay_retraso_configurado() -> None:
    builder = BronzeCmgBuilder(periodo="202604")

    classification = builder.classify_quarter_count(actual_quarters=2880)

    assert classification["is_valid"] is False
    assert classification["expected_quarters"] == 2884
    assert classification["actual_quarters"] == 2880
    assert classification["delta_expected_quarters"] == 4


def test_bronze_cmg_202605_mes_normal_no_permite_hora_25() -> None:
    builder = BronzeCmgBuilder(periodo="202605")

    assert builder.periodo == "202605"
    assert builder.base_quarters_without_dst() == 2976
    assert builder.expected_quarters() == 2976

    assert builder.allows_hora_25() is False
    assert builder.hour_min() == 1
    assert builder.hour_max() == 24

    classification = builder.classify_quarter_count(actual_quarters=2976)

    assert classification["is_valid"] is True
    assert classification["expected_quarters"] == 2976
    assert classification["actual_quarters"] == 2976
    assert classification["delta_expected_quarters"] == 0
    assert classification["classification"] == "normal"