# Operación multi-régimen

`difcompra construir-periodo` resuelve el régimen exclusivamente mediante
`config/regimes.yml`.

- PLABACOM conserva el flujo productivo validado en v0.3.1.
- PRE-PLABACOM 15 min y horario reutilizan sus cálculos históricos validados.
- Para históricos se informan `--normalized-dir`, `--factor-perdida`,
  `--official-result` y `--workspace-root`.
- El resultado histórico oficial es comparación diagnóstica; nunca input.
- Retiros ordinarios usan grupos `SUM_*` A/B/C; asignaciones directas 1:1
  permanecen explícitas en la metodología histórica.

Reporting histórico:

```cmd
difcompra reportes generar --manifest RUTA_MANIFEST.json --salida reporte.xlsx
```

Los providers históricos leen exclusivamente el manifest y artefactos del
cálculo. No reabren Access, no reconstruyen `Hora_Mensual` y no consultan rutas
Bronze PLABACOM fijas.
