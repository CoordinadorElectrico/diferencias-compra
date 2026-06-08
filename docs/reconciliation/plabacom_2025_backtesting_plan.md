# Plan de backtesting PLABACOM 2025

## Objetivo

Validar la metodología automatizada de Diferencias por Compra contra resultados históricos ya calculados mediante la metodología antigua, usando meses procesados bajo PLABACOM.

## Ventana de análisis

- 202512
- 202511
- 202510
- 202509
- 202508
- 202507
- 202506
- 202505

## Orden de ejecución

El análisis se ejecutará en orden descendente desde diciembre 2025 hasta mayo 2025.

## Niveles de comparación

1. Total mensual.
2. Distribuidora.
3. Suministrador.
4. Grupo balance.
5. Contrato / código CNE.
6. Muestras técnicas por barra, nudo, sistema y hora, si corresponde.

## Hipótesis a revisar

- Signos.
- Unidad kWh/MWh.
- Factor de referenciación.
- Factor de pérdida.
- CMg de compra.
- CMg de retiro.
- Prorratas contractuales.
- Casos CGE / Z2 / Z3.
- Homologación de suministradores.
- Diferencias propias del método antiguo.

## Decisiones metodológicas transversales

### Diccionario anual de overrides por distribuidora y licitación

El diccionario `distribuidora_licitacion_grupo_balance_override` representa excepciones metodológicas por combinación de distribuidora y licitación.

Este diccionario es opcional. Si para un año determinado no existen excepciones, el archivo maestro puede contener solo encabezado y cero registros. En ese caso, la capa silver debe usar `grupo_balance_base` para todos los contratos del año.

Esta regla aplica al backtesting PLABACOM 2025, dado que las excepciones por licitación identificadas para 2026 no aplican necesariamente a 2025 ni a períodos anteriores.

No se deben crear filas ficticias para forzar registros en este diccionario.

### Nombre corto oficial del suministrador

El campo `nombre_corto` del diccionario de suministradores se conserva según la fuente oficial PLABACOM, incluso cuando su valor coincide con una razón social larga.

La columna `nombre_corto_norm` se genera únicamente como normalización técnica para controles internos, validaciones y detección de duplicados lógicos. Esta columna no reemplaza el valor oficial, no debe usarse como corrección manual del maestro y no debe interpretarse como alias de negocio.

Por lo tanto, si PLABACOM informa un valor como `Cox Energy Comercializadora SpA` en `nombre_corto`, el pipeline debe conservar ese valor oficial. La normalización técnica `COX_ENERGY_COMERCIALIZADORA_SPA` solo cumple una función auxiliar.


### Conservación de archivos oficiales y normalización de encabezados

Los archivos oficiales utilizados como insumo histórico no deben modificarse manualmente. Las diferencias de encabezados entre años, tales como `Energía Contratada 2025 [MWh]` versus `Energía Contratada 2026 [MWh]`, deben resolverse mediante normalización controlada en la capa bronze.

La capa bronze debe transformar encabezados anuales variables hacia nombres canónicos internos, por ejemplo `energia_contratada_anual_mwh`.

Cuando existan diferencias como `BLOQUE` versus `BLOQUE2`, la equivalencia solo debe aplicarse si ambos campos representan el mismo concepto metodológico. En caso afirmativo, la equivalencia debe documentarse y resolverse por configuración o por un adaptador de esquema, sin alterar el Excel fuente.

### Normalización de encabezados históricos de contratos

Los archivos oficiales de contratos regulados no deben modificarse manualmente para adaptarse al pipeline.

Cuando existan diferencias de encabezados entre años, la capa bronze debe resolverlas mediante `column_aliases` configurados en `config/annual/{anio}.yml`.

Para el backtesting 2025 se reconoce la equivalencia metodológica entre:

- `Energía Contratada 2025 [MWh]` y `energia_contratada_anual_mwh`.
- `BLOQUE` y `bloque2`, cuando ambos representan el mismo concepto en el archivo histórico.

Esta decisión permite conservar el Excel oficial intacto y mantener nombres canónicos internos estables para silver, gold y reportes.


## Criterio de cierre

Toda diferencia material debe quedar cuadrada, explicada, corregida o documentada como diferencia metodológica consciente.