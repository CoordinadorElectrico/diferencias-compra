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