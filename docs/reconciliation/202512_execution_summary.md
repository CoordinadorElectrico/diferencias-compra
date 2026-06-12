## Observación de configuración

Durante la preparación de `202512` se detectó que parte de la configuración asociada a contratos regulados aparece referenciada desde el archivo mensual y también desde la configuración anual.

Para efectos del backtesting se corrigió la configuración mensual necesaria para ejecutar la inspección de entradas. Se recomienda revisar posteriormente la arquitectura de configuración para asegurar una única fuente de verdad: contratos en `config/annual`, insumos mensuales en `config/periods` e insumos semestrales en `config/semesters`.

# Resumen de ejecución 202512

## Estado general

La ejecución del período `202512` finalizó correctamente de punta a punta:

- Bronze: OK.
- Silver: OK.
- Gold: OK.
- Reportes: OK.

El reporte Excel final fue generado y revisado manualmente contra el cálculo de referencia. Las diferencias observadas son menores y deben ser analizadas como parte de la conciliación detallada.

## Ajuste de insumo contractual

Para diciembre 2025 se utilizó una hoja `Contabilizacion Energia` preparada para reflejar la asignación contractual requerida por el balance de energía.

La hoja original del archivo fue conservada como respaldo bajo el nombre `Contabilizacion Energia - Origi`.

El ajuste fue necesario porque el archivo original de montos contratados y facturados registraba energía cero para algunas distribuidoras deficitarias, mientras que el proceso de balance requiere una asignación contractual para no dejar retiros regulados sin suministrador.

## Validaciones relevantes

Durante la validación se detectó inicialmente cobertura `solo_base_compra` para grupos con base de compra pero sin contratos activos asociados. La causa fue el uso de una hoja contractual no adecuada para el cálculo de diferencias por compra.

Luego de usar la hoja contractual correcta, el flujo completo quedó operativo.

## Resultado preliminar

El resultado generado por el nuevo pipeline es consistente con la revisión manual preliminar. Quedan pendientes:

- cuantificar diferencias menores;
- clasificar diferencias por redondeo, criterio metodológico o fuente;
- mejorar reportes ejecutivos y reportes de conciliación.