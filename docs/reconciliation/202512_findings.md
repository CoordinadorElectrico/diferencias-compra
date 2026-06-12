# Hallazgos de validación 202512

## Estado

El período `202512` fue ejecutado correctamente de punta a punta en el nuevo pipeline.

## Hallazgos relevantes

1. El archivo contractual original presentaba energía mensual igual a cero para ciertas distribuidoras deficitarias de fin de año.
2. Para el cálculo de diferencias por compra se requiere usar la asignación contractual utilizada operacionalmente en el balance de energía, no necesariamente la energía real contratada/facturada con déficit en cero.
3. Se preparó una hoja `Contabilizacion Energia` ajustada para representar la asignación contractual requerida para el cálculo.
4. La hoja original fue conservada como respaldo bajo el nombre `Contabilizacion Energia - Origi`.
5. El flujo `bronze → silver → gold → reportes` finalizó correctamente.
6. La revisión manual preliminar muestra resultados consistentes, con diferencias menores pendientes de análisis fino.

## Riesgos o pendientes

- Cuantificar diferencias menores contra el cálculo de referencia.
- Definir un reporte de conciliación más cómodo para revisiones futuras.
- Repetir la validación con otro período histórico.

## Hallazgo posterior: mappings semestrales 2025S2

Durante la conciliación residual del período `202512` se revisaron las diferencias menores observadas en `Valorizado_Pto_Compra [$]`.

La revisión permitió descartar diferencias relevantes en:

* energía física en punto de retiro;
* valorización en punto de retiro;
* energía física en punto de compra;
* factores de referenciación;
* factores de pérdida de energía.

El análisis por sistema, nudo nacional y barra CMg permitió identificar diferencias asociadas a mappings semestrales 2025S2. Se corrigieron registros en los diccionarios:

* `config/mappings/2025S2_barra_balance_a_punto_retiro_armo.csv`;
* `config/mappings/2025S2_nudo_nacional_a_barra_cmg.csv`.

En particular, se ajustó el mapeo de Melipilla para utilizar la barra CMg correspondiente a `A.MELIP_______220`, conforme al criterio revisado.

Luego de la corrección, se reejecutaron los períodos `202512`, `202511` y `202510` de punta a punta. Los reportes resultantes muestran mayor coincidencia con el cálculo de referencia, quedando solo diferencias residuales menores.
