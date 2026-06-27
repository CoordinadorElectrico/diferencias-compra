from __future__ import annotations

from diferencias_compra.config import load_project_config


def test_config_calendario_operacional_202604_retraso_reloj() -> None:
    cfg = load_project_config("202604")

    calendar_period = cfg.calendar_period

    assert cfg.periodo == "202604"
    assert cfg.anio == 2026
    assert cfg.mes == 4

    assert calendar_period["periodo"] == "202604"
    assert calendar_period["tipo_mes"] == "mes_con_retraso_reloj_una_hora"
    assert calendar_period["tipo_evento"] == "retraso_reloj"

    assert calendar_period["cuartos_base_sin_cambio_horario"] == 2880
    assert calendar_period["ajuste_cuartos_hora"] == 4
    assert calendar_period["cuartos_hora_esperados"] == 2884

    assert calendar_period["llave_temporal_operacional"] == "cuarto_hora"

    validacion_cmg = calendar_period["validacion_cmg"]
    assert validacion_cmg["permite_hora_25"] is True
    assert validacion_cmg["hora_minima_valida"] == 1
    assert validacion_cmg["hora_maxima_valida"] == 25
    assert validacion_cmg["minutos_validos"] == [0, 15, 30, 45]
    assert validacion_cmg["intervalo_esperado_minutos"] == 15

    validacion_balance = calendar_period["validacion_balance"]
    assert validacion_balance["permite_fecha_medicion_duplicada"] is True


def test_config_calendario_operacional_202605_mes_normal() -> None:
    cfg = load_project_config("202605")

    calendar_period = cfg.calendar_period

    assert cfg.periodo == "202605"
    assert cfg.anio == 2026
    assert cfg.mes == 5

    assert calendar_period["periodo"] == "202605"
    assert calendar_period["tipo_mes"] == "normal"
    assert calendar_period["tipo_evento"] is None

    assert calendar_period["cuartos_base_sin_cambio_horario"] == 2976
    assert calendar_period["ajuste_cuartos_hora"] == 0
    assert calendar_period["cuartos_hora_esperados"] == 2976

    validacion_cmg = calendar_period["validacion_cmg"]
    assert validacion_cmg["permite_hora_25"] is False
    assert validacion_cmg["hora_minima_valida"] == 1
    assert validacion_cmg["hora_maxima_valida"] == 24
    assert validacion_cmg["minutos_validos"] == [0, 15, 30, 45]
    assert validacion_cmg["intervalo_esperado_minutos"] == 15

    validacion_balance = calendar_period["validacion_balance"]
    assert validacion_balance["permite_fecha_medicion_duplicada"] is False
    assert validacion_balance["permite_hora_civil_saltada"] is False