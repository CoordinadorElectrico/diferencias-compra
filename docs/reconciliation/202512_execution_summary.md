## Observación de configuración

Durante la preparación de `202512` se detectó que parte de la configuración asociada a contratos regulados aparece referenciada desde el archivo mensual y también desde la configuración anual.

Para efectos del backtesting se corrigió la configuración mensual necesaria para ejecutar la inspección de entradas. Se recomienda revisar posteriormente la arquitectura de configuración para asegurar una única fuente de verdad: contratos en `config/annual`, insumos mensuales en `config/periods` e insumos semestrales en `config/semesters`.