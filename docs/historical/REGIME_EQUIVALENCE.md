# Equivalencia de regímenes históricos

## PRE-PLABACOM 15 min → PLABACOM 15 min

Este documento registra las conclusiones canónicas del discovery realizado
entre abril de 2025 (`pre_plabacom_15m_v1`) y mayo de 2025
(`plabacom_15m_v1`).

El objetivo fue aislar el cambio de fuente manteniendo constante la resolución
temporal de 15 minutos.

## Decisión arquitectónica

El punto de convergencia seleccionado es la frontera bronze:

```text
PRE-PLABACOM raw
        ↓
adapter pre_plabacom_15m_v1
        ↓
contratos canónicos bronze
        ↓
silver actual
        ↓
gold actual
        ↓
reports/review actuales
```

El pipeline PLABACOM vigente no debe modificarse para acomodar particularidades
de las fuentes históricas.

## Balance valorizado

Para retiros regulados se confirmaron las siguientes correspondencias:

| PRE-PLABACOM | Contrato canónico |
|---|---|
| `tipo1 == R` | `tipo == R` |
| `Cuarto de Hora` | `cuarto_hora` |
| `MedidaHoraria` | `medida_3_raw` |
| `CMG_PESO_KWH` | `cmg_retiro_clp_kwh_raw` |
| `VALORIZADO_PESOS` | `valorizado_clp_raw` |
| `propietario` | `nombre_corto` |
| `clave` | `clave` |
| `descripcion` | `descripcion` |

En PRE-PLABACOM, `nombre_barra` contiene también la tensión.

Ejemplo:

```text
A.BLANCAS_____013
```

se normaliza como:

```text
nombre_barra_balance = A.BLANCAS
tension_balance      = 13
```

La valorización histórica debe conservarse como dato fuente y no debe
recalcularse dentro del adapter.

## Costos marginales

`CMg[CLP/KWh]` conserva el mismo concepto económico entre ambos regímenes.

En PRE-PLABACOM, `BARRA` también contiene barra y tensión, por lo que debe
normalizarse técnicamente.

La llave económica canónica utilizada posteriormente continúa siendo:

```text
periodo
cuarto_hora
nombre_barra_cmg
```

## Modelo temporal

La identidad temporal operacional es:

```text
periodo + cuarto_hora
```

La fecha/hora civil es información auxiliar y no debe sustituir esa llave.

Para abril de 2025 se comprobaron:

- 2.884 intervalos consecutivos;
- `Cuarto de Hora` desde 1 hasta 2884;
- ausencia de huecos;
- 2.884 claves temporales en CMg;
- `HORA = 25` durante el retraso de reloj;
- minutos 0, 15, 30 y 45.

Para mayo de 2025 se comprobaron 2.976 intervalos consecutivos.

El futuro adapter no debe:

- imponer rígidamente `días × 96`;
- eliminar `HORA = 25`;
- fabricar intervalos;
- replicar valores;
- convertir primero el eje operacional a timestamp civil.

Antes de promover PRE-PLABACOM 15 min a `supported` deberán existir pruebas
reales de meses:

1. sin cambio de hora;
2. con retraso de reloj;
3. con adelanto de reloj.

También se observó operacionalmente que en septiembre de 2024, durante el
adelanto de reloj, el eje conserva sus intervalos y los cuatro intervalos
afectados presentan CMg y medida en cero. Esta condición deberá incorporarse
al corpus de regresión antes de considerarla regla general implementada.

## Insumos compartidos

En la frontera estudiada:

- MCYF es idéntico byte a byte;
- factores de referenciación son idénticos byte a byte;
- los factores de pérdida preparados poseen el mismo contrato estructural.

La automatización desde el XLSX original de pérdidas hacia el CSV preparado no
forma parte de esta fase.

## Restricciones para la implementación futura

El adapter `pre_plabacom_15m_v1` deberá:

- ser seleccionado mediante el registry de regímenes;
- no contener fechas de frontera hardcodeadas;
- preservar los valores económicos fuente;
- preservar `cuarto_hora` como identidad operacional;
- normalizar únicamente las diferencias propias de la fuente histórica;
- entregar contratos compatibles con la frontera bronze;
- no modificar el comportamiento PLABACOM vigente.

## Estado

Discovery 202504 → 202505: completado.

Adapter PRE-PLABACOM 15 min: no implementado todavía.

`pre_plabacom_15m_v1`: permanece en `discovery`.
