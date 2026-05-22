# Diferencias por Compra

Automatización técnica, trazable y auditable para procesar insumos, preparar datos, ejecutar el cálculo mensual de Diferencias por Compra y generar reportes formales asociados a retiros regulados en distribución.

El proyecto implementa un flujo reproducible por capas, capaz de transformar insumos mensuales, semestrales y anuales en datos controlados, auditables y listos para cálculo económico. La arquitectura permite reconstruir el proceso desde los archivos fuente hasta los resultados finales, conservando evidencia técnica de cada ejecución.

---

## Tabla de contenidos

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Estado actual del desarrollo](#2-estado-actual-del-desarrollo)
3. [Arquitectura general](#3-arquitectura-general)
4. [Principios de diseño](#4-principios-de-diseño)
5. [Stack técnico](#5-stack-técnico)
6. [Estructura del repositorio](#6-estructura-del-repositorio)
7. [Configuración](#7-configuración)
8. [Diccionarios maestros](#8-diccionarios-maestros)
9. [Capas de datos](#9-capas-de-datos)
10. [Modelo conceptual del cálculo](#10-modelo-conceptual-del-cálculo)
11. [Fórmulas vigentes](#11-fórmulas-vigentes)
12. [Capa bronze](#12-capa-bronze)
13. [Capa silver](#13-capa-silver)
14. [Capa gold](#14-capa-gold)
15. [Capa reports](#15-capa-reports)
16. [Objetos DuckDB esperados](#16-objetos-duckdb-esperados)
17. [Comandos CLI](#17-comandos-cli)
18. [Outputs esperados](#18-outputs-esperados)
19. [Evidencia de ejecución](#19-evidencia-de-ejecución)
20. [Validaciones principales](#20-validaciones-principales)
21. [Calidad de código y tests](#21-calidad-de-código-y-tests)
22. [Política de versionamiento](#22-política-de-versionamiento)
23. [Flujo Git recomendado](#23-flujo-git-recomendado)
24. [Advertencias operativas](#24-advertencias-operativas)
25. [Roadmap técnico](#25-roadmap-técnico)
26. [Glosario](#26-glosario)

---

## 1. Resumen ejecutivo

Este repositorio automatiza el cálculo mensual de Diferencias por Compra para retiros regulados en distribución, con foco en trazabilidad, auditabilidad, reproducibilidad y control técnico.

El flujo implementado permite:

- leer y validar insumos oficiales o controlados;
- transformar datos a formatos técnicos eficientes;
- aplicar diccionarios maestros y reglas de negocio;
- construir la base de compra por grupo balance;
- calcular valorización de compra y diferencia económica por contrato;
- generar vistas analíticas agregadas;
- auditar conservación de energía, valorización y prorratas;
- exportar resultados controlados;
- generar un reporte Excel formal desde la base DuckDB mensual;
- conservar manifests, logs y metadata de ejecución.

El diseño está orientado a disminuir trabajo manual, reducir riesgo operativo, facilitar reprocesos históricos y dejar una base técnica defendible ante revisión interna, auditoría o revisión por terceros autorizados.

---

## 2. Estado actual del desarrollo

Estado funcional del repositorio:

```text
raw:        zona definida para archivos fuente intactos.
bronze:    implementada y probada.
silver:    implementada y probada para el flujo mensual base.
gold:      implementada y probada para cálculo, vistas, auditoría y exports.
reports:   implementada y probada para reporte Excel formal y auditoría de reporte.
warehouse: implementado como DuckDB mensual; consolidación histórica pendiente.
tests:     endurecimiento aplicado a gold y reports.
```

Resumen por capa:

| Capa | Estado | Descripción |
| ---- | ------ | ----------- |
| `raw` | Definida | Conserva insumos fuente intactos. |
| `bronze` | Implementada | Convierte insumos a Parquet, valida estructura y deja evidencia. |
| `silver` | Implementada | Prepara datos de cálculo: contratos, balance mapeado, base de compra y cobertura. |
| `gold` | Implementada | Calcula base valorizada, vistas analíticas, auditoría y exports controlados. |
| `reports` | Implementada | Genera Excel formal, metadata JSON y auditoría técnica del reporte. |
| `warehouse` | Implementado | Base DuckDB mensual con esquemas `silver`, `gold`, `audit` y `meta`. |
| `tests` | Implementados | Tests unitarios y de contrato funcional para `gold` y `reports`. |

---

## 3. Arquitectura general

La arquitectura se basa en un flujo medallion adaptado al cálculo mensual de Diferencias por Compra.

```text
Archivos fuente / insumos controlados
        │
        ▼
data/raw
        │
        ▼
data/bronze
        │
        ▼
data/silver
        │
        ▼
warehouse/monthly/{anio}/{periodo}/diferencias_compra_{periodo}.duckdb
        │
        ├── schema silver  → vistas sobre Parquet silver
        ├── schema gold    → base valorizada y vistas analíticas
        ├── schema audit   → cuadres y auditoría gold
        └── schema meta    → metadata de ejecución
        │
        ▼
data/gold/monthly/{anio}/{periodo}/exports
        │
        ▼
reports/monthly/{anio}/{periodo}/reporte_diferencias_compra_{periodo}.xlsx
```

La evidencia de cada ejecución se almacena en:

```text
runs/
```

La base analítica mensual se almacena en:

```text
warehouse/monthly/{anio}/{periodo}/
```

Los resultados exportados de `gold` se almacenan en:

```text
data/gold/monthly/{anio}/{periodo}/exports/
```

Los reportes formales se almacenan en:

```text
reports/monthly/{anio}/{periodo}/
```

---

## 4. Principios de diseño

### 4.1 Trazabilidad completa

Cada salida técnica debe poder explicarse desde sus insumos originales o controlados.

La automatización registra:

- período;
- año;
- mes;
- semestre;
- `run_id`;
- rutas de entrada;
- rutas de salida;
- tamaños de archivo;
- validaciones;
- errores críticos;
- advertencias;
- registros procesados;
- objetos DuckDB creados;
- manifests JSON;
- logs de ejecución;
- metadata persistida en DuckDB;
- artefactos exportados.

### 4.2 Separación de responsabilidades

Cada capa tiene una responsabilidad específica.

```text
raw:
    conserva archivos fuente intactos.

config:
    conserva parámetros, diccionarios y mappings versionados.

bronze:
    convierte insumos a Parquet, valida estructura inicial y agrega trazabilidad.

silver:
    prepara datos de cálculo, aplica mappings, referenciación, pérdidas,
    CMg de compra y controles de cobertura.

gold:
    calcula valorización de compra, aplica prorratas contractuales,
    genera vistas analíticas, auditorías y exports controlados.

reports:
    presenta resultados auditados de gold sin recalcularlos.

runs:
    conserva evidencia de ejecución.

warehouse:
    conserva la base DuckDB mensual y su metadata técnica.
```

### 4.3 No alteración de fuentes

Los archivos ubicados en `data/raw` no deben modificarse manualmente después de incorporarse al proyecto.

Los diccionarios en `config/mappings` sí son archivos maestros controlados y versionados en Git.

### 4.4 Reproducibilidad

Cada ejecución debe poder repetirse con los mismos insumos, configuración y versión de código, obteniendo los mismos resultados dentro de las tolerancias definidas.

### 4.5 Validación temprana

El proyecto debe detectar errores de estructura, columnas faltantes, duplicados, valores vacíos, problemas de cobertura y problemas de consistencia antes de ejecutar o publicar resultados económicos.

### 4.6 No recalcular fuera de la capa validada

La capa `reports` no recalcula la capa `gold`. Presenta resultados auditados desde DuckDB.

La regla es:

```text
gold calcula y audita.
reports presenta y verifica.
```

### 4.7 Evitar materializaciones masivas innecesarias

La capa `gold` evita materializar por defecto el detalle contractual quinceminutal completo, porque puede representar cientos de millones de filas.

Estrategia adoptada:

```text
materializar base gold valorizada por grupo balance
crear vista contractual quinceminutal no materializada
crear vistas agregadas eficientes para resultados oficiales
exportar solo resultados agregados y auditorías
generar reportes desde vistas agregadas y auditoría
```

---

## 5. Stack técnico

| Componente | Decisión |
| ---------- | -------- |
| Lenguaje | Python 3.12 |
| CLI | Typer |
| Tablas grandes | Polars |
| Motor analítico | DuckDB |
| Formato técnico interno | Parquet |
| Base analítica mensual | DuckDB |
| Configuración | YAML |
| Diccionarios maestros | CSV versionados |
| Reportes | Excel `.xlsx` |
| Evidencia | JSON / LOG / CSV |
| Exports | Parquet / CSV / XLSX / JSON |
| Calidad de código | Ruff, pytest, compileall |
| Tipado estático objetivo | mypy |
| Paquete Python | `diferencias_compra` |
| Comando CLI | `difcompra` |

DuckDB se utiliza como motor analítico local para construir una base mensual auditable, consultar Parquet `silver` mediante vistas, persistir resultados `gold`, generar vistas agregadas y almacenar metadata de ejecución.

---

## 6. Estructura del repositorio

```text
diferencias-compra/
│
├─ README.md
├─ pyproject.toml
├─ requirements.txt
├─ .gitignore
│
├─ config/
│  ├─ base.yml
│  ├─ periods/
│  │  └─ 202601.yml
│  ├─ semesters/
│  │  └─ 2026S1.yml
│  ├─ annual/
│  │  └─ 2026.yml
│  └─ mappings/
│     ├─ annual/
│     │  ├─ 2026_suministrador_actual_estandarizado.csv
│     │  ├─ 2026_distribuidora_grupo_balance_base.csv
│     │  └─ 2026_distribuidora_licitacion_grupo_balance_override.csv
│     ├─ 2026S1_barra_balance_a_punto_retiro_armo.csv
│     └─ 2026S1_nudo_nacional_a_barra_cmg.csv
│
├─ data/
│  ├─ raw/
│  ├─ bronze/
│  ├─ silver/
│  └─ gold/
│
├─ reports/
│  └─ monthly/
│
├─ runs/
│
├─ warehouse/
│  └─ monthly/
│
├─ src/
│  └─ diferencias_compra/
│     ├─ cli.py
│     ├─ config.py
│     ├─ audit/
│     │  └─ checks_inputs.py
│     ├─ bronze/
│     ├─ silver/
│     ├─ gold/
│     │  ├─ database.py
│     │  ├─ detalle_calculo.py
│     │  ├─ views.py
│     │  ├─ auditoria.py
│     │  ├─ exports.py
│     │  └─ builder.py
│     ├─ reports/
│     │  ├─ __init__.py
│     │  ├─ queries.py
│     │  ├─ excel.py
│     │  ├─ auditoria.py
│     │  └─ builder.py
│     └─ io/
│        ├─ hashing.py
│        └─ paths.py
│
└─ tests/
   ├─ gold/
   │  ├─ test_gold_database.py
   │  └─ test_gold_views.py
   └─ reports/
      ├─ test_reports_queries.py
      ├─ test_reports_excel.py
      ├─ test_reports_auditoria.py
      └─ test_reports_builder.py
```

Los directorios `data/`, `warehouse/`, `runs/` y `reports/` contienen artefactos generados o datos operativos. En general no deben versionarse, salvo excepciones explícitas y controladas.

---

## 7. Configuración

La configuración se divide por alcance temporal.

### 7.1 Configuración base

Archivo:

```text
config/base.yml
```

Contiene parámetros generales del proyecto:

- proceso;
- zona horaria;
- separador CSV;
- codificación esperada;
- sistemas válidos;
- política de signos;
- tolerancias generales;
- rutas estándar;
- parámetros transversales.

### 7.2 Configuración mensual

Archivo ejemplo:

```text
config/periods/202601.yml
```

Define los insumos mensuales del período:

- balance valorizado Norte Distribución;
- balance valorizado Sur Distribución;
- costos marginales;
- factores de pérdida;
- semestre de factores de referenciación;
- año de contratos regulados;
- mappings aplicables;
- rutas esperadas de salidas.

### 7.3 Configuración semestral

Archivo ejemplo:

```text
config/semesters/2026S1.yml
```

Define insumos y salidas asociadas al semestre:

- archivo de factores de referenciación;
- mapping de barra de balance a punto de retiro de armonización;
- mapping de nudo nacional a barra CMg;
- salidas bronze semestrales.

### 7.4 Configuración anual

Archivo ejemplo:

```text
config/annual/2026.yml
```

Define:

- archivo anual de contratos regulados;
- hoja útil del Excel;
- fila de encabezados;
- fila inicial de datos;
- diccionarios anuales de contratos;
- salidas bronze anuales.

---

## 8. Diccionarios maestros

Los diccionarios maestros controlados se almacenan en:

```text
config/mappings/
```

Estos archivos deben versionarse en Git, porque representan reglas controladas del proceso.

### 8.1 Diccionario de suministrador actual

Archivo:

```text
config/mappings/annual/2026_suministrador_actual_estandarizado.csv
```

Objetivo:

Traducir el valor informado por las distribuidoras en el campo `SUMINISTRADOR ACTUAL` hacia un coordinado estandarizado.

Columnas esperadas:

```text
anio
suministrador_actual_informado
codigo_coordinado
razon_social
RUT
nombre_corto
```

En `silver`, estos campos se renombran para evitar ambigüedad:

```text
codigo_coordinado_suministrador
razon_social_suministrador
rut_suministrador
nombre_corto_suministrador
```

### 8.2 Diccionario de distribuidora a grupo balance base

Archivo:

```text
config/mappings/annual/2026_distribuidora_grupo_balance_base.csv
```

Objetivo:

Traducir el campo `DISTRIBUIDORA` del Excel de contratos hacia el código base utilizado para construir el nexo con el campo `Nombre_Corto` del balance valorizado.

Columnas esperadas:

```text
anio
distribuidora_contrato
grupo_balance_base
observacion
```

Ejemplo conceptual:

```text
CGE DISTRIBUCION    → CGED
ENEL_DISTRIBUCION  → CHILECTRA_R
EMELECTRIC         → CGED_EX_EMELECTRIC
EMETAL             → CGED_EX_EMETAL
```

### 8.3 Diccionario de override por distribuidora y licitación

Archivo:

```text
config/mappings/annual/2026_distribuidora_licitacion_grupo_balance_override.csv
```

Objetivo:

Registrar excepciones en las que el grupo de balance no depende solo de la distribuidora, sino también de la licitación.

Columnas esperadas:

```text
anio
distribuidora_contrato
licitacion
grupo_balance_override
observacion
```

Ejemplo conceptual:

```text
CGE DISTRIBUCION + 2025/02_Z2 → CGED_Z2
CGE DISTRIBUCION + 2025/02_Z3 → CGED_Z3
EMELECTRIC + 2025/02_Z2      → CGED_EX_EMELECTRIC_Z2
EMELECTRIC + 2025/02_Z3      → CGED_EX_EMELECTRIC_Z3
```

### 8.4 Mapping barra balance a punto de retiro de armonización

Archivo:

```text
config/mappings/2026S1_barra_balance_a_punto_retiro_armo.csv
```

Objetivo:

Relacionar la barra/tensión del balance valorizado con el punto de retiro usado en las tablas de Armonización Tarifaria.

Llave conceptual:

```text
nombre_barra_balance
tension_balance
```

Campo incorporado en `silver`:

```text
punto_retiro_armo
```

### 8.5 Mapping nudo nacional a barra CMg

Archivo:

```text
config/mappings/2026S1_nudo_nacional_a_barra_cmg.csv
```

Objetivo:

Relacionar el nudo nacional de las tablas de referenciación con la barra formateada utilizada en el archivo de CMg.

Llave conceptual:

```text
nudo_nacional
```

Campos incorporados en `silver`:

```text
nombre_barra_compra
tension_compra
nombre_barra_cmg
```

---

## 9. Capas de datos

### 9.1 `data/raw`

Contiene archivos fuente intactos.

Ejemplos:

```text
data/raw/monthly/2026/202601/balance_valorizado/
data/raw/monthly/2026/202601/cmg/
data/raw/monthly/2026/202601/factores_perdida/
data/raw/semestral/2026S1/factores_referenciacion/
data/raw/annual/2026/contratos_regulados/
```

Regla:

```text
No modificar manualmente archivos raw después de incorporarlos al proyecto.
```

### 9.2 `data/bronze`

Primera conversión técnica a Parquet.

Bronze puede:

- leer CSV o Excel;
- validar existencia de archivos;
- validar encabezados;
- seleccionar columnas relevantes;
- convertir tipos básicos;
- conservar valores originales;
- agregar metadatos;
- generar Parquet;
- generar manifest;
- generar logs.

Bronze no debe:

- calcular Diferencias por Compra;
- aplicar prorratas;
- aplicar factores de referenciación;
- aplicar factores de pérdida;
- cruzar contratos con balance;
- cambiar signos económicos finales;
- construir resultados finales;
- publicar reportes finales.

### 9.3 `data/silver`

Capa preparada, mapeada, referenciada y validada para cálculo.

Silver puede:

- aplicar diccionarios maestros;
- construir `grupo_balance_final`;
- construir `nombre_corto_balance`;
- seleccionar energía mensual contractual;
- calcular prorrata contractual por grupo balance;
- mapear barra/tensión de retiro hacia `punto_retiro_armo`;
- aplicar factores de referenciación;
- aplicar factores de pérdida;
- mapear nudo nacional a barra CMg;
- incorporar CMg de compra;
- generar controles de cobertura contratos-balance.

Silver no debe:

- calcular la Diferencia por Compra final;
- generar reportes económicos finales;
- reemplazar resultados aprobados;
- consolidar warehouse histórico.

### 9.4 `warehouse`

Contiene la base DuckDB mensual usada por la capa `gold` y por la capa `reports`.

Ejemplo:

```text
warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb
```

DuckDB contiene esquemas diferenciados:

```text
silver
    vistas sobre Parquet silver

gold
    tabla base valorizada y vistas analíticas

audit
    auditorías y cuadres técnicos

meta
    metadata de ejecución de gold y reports
```

La base DuckDB mensual no debe versionarse en Git.

### 9.5 `data/gold`

Contiene artefactos exportados de la capa `gold`.

Ejemplo:

```text
data/gold/monthly/2026/202601/exports/
```

Gold exporta resultados agregados y auditorías. No exporta por defecto el detalle contractual quinceminutal masivo.

### 9.6 `reports`

Contiene el reporte formal del período.

Ejemplo:

```text
reports/monthly/2026/202601/reporte_diferencias_compra_202601.xlsx
reports/monthly/2026/202601/reporte_diferencias_compra_202601.json
```

Estos archivos son artefactos generados. No deben versionarse salvo instrucción explícita.

---

## 10. Modelo conceptual del cálculo

El flujo conceptual es:

```text
balance valorizado regulado
    ↓
mapeo barra balance → punto retiro armonización
    ↓
factor de referenciación punto retiro → nudo nacional
    ↓
factor de pérdida mensual por sistema
    ↓
CMg en barra de compra / nudo nacional
    ↓
base de compra por grupo balance
    ↓
valorización de compra en nudo
    ↓
prorrata contractual por grupo balance
    ↓
energía y valorización por contrato
    ↓
diferencia entre valorización de retiro y valorización de compra
    ↓
resultado por contrato, distribuidora, suministrador y dimensiones técnicas
    ↓
auditoría gold
    ↓
reporte formal
```

La unidad mínima operativa del proyecto es el período mensual en formato `YYYYMM`.

Ejemplo:

```text
202601
```

---

## 11. Fórmulas vigentes

### 11.1 Silver

```text
energia_retiro_kwh =
    -1 * medida_3_raw

valor_retiro_clp =
    -1 * valorizado_clp_raw

energia_retiro_ref_kwh =
    energia_retiro_kwh * factor_referenciacion

valor_retiro_ref_clp =
    valor_retiro_clp * factor_referenciacion

energia_compra_nudo_kwh =
    energia_retiro_ref_kwh * factor_perdida_energia
```

### 11.2 Gold

Primero se valoriza la compra a nivel de base, antes de aplicar prorrata contractual:

```text
valor_compra_nudo_clp =
    energia_compra_nudo_kwh * cmg_compra_clp_kwh
```

Luego se aplica la prorrata contractual:

```text
energia_retiro_contrato_kwh =
    energia_retiro_ref_kwh * prorrata_grupo_balance

valor_retiro_contrato_clp =
    valor_retiro_ref_clp * prorrata_grupo_balance

energia_compra_contrato_kwh =
    energia_compra_nudo_kwh * prorrata_grupo_balance

valor_compra_contrato_clp =
    valor_compra_nudo_clp * prorrata_grupo_balance

diferencia_compra_clp =
    valor_retiro_contrato_clp - valor_compra_contrato_clp
```

Esta formulación evita recalcular innecesariamente la valorización de compra por cada contrato cuando el valor de compra a nivel de nudo no depende del contrato.

---

## 12. Capa bronze

La capa `bronze` incluye builders especializados para:

- diccionarios anuales de contratos;
- contratos regulados anuales;
- factores de referenciación semestrales;
- mappings semestrales;
- factores de pérdida mensuales;
- costos marginales mensuales;
- balance valorizado regulado mensual;
- orquestador completo de bronze por período.

### 12.1 Outputs bronze esperados para 202601

```text
data/bronze/annual/2026/suministrador_actual_estandarizado.parquet
data/bronze/annual/2026/distribuidora_grupo_balance_base.parquet
data/bronze/annual/2026/distribuidora_licitacion_grupo_balance_override.parquet
data/bronze/annual/2026/contratos_regulados_raw.parquet

data/bronze/semestral/2026S1/factores_referenciacion_long.parquet
data/bronze/semestral/2026S1/mapping_barra_balance_a_punto_retiro_armo.parquet
data/bronze/semestral/2026S1/mapping_nudo_nacional_a_barra_cmg.parquet

data/bronze/monthly/2026/202601/factores_perdida_energia.parquet
data/bronze/monthly/2026/202601/cmg_15min.parquet
data/bronze/monthly/2026/202601/balance_valorizado_regulado_15min.parquet
```

### 12.2 Orquestador bronze

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

---

## 13. Capa silver

La capa `silver` prepara la información mensual para el cálculo económico posterior.

### 13.1 `contratos_regulados_prorrata_mensual.parquet`

Builder:

```text
src/diferencias_compra/silver/contratos.py
```

Salida:

```text
data/silver/monthly/2026/202601/contratos_regulados_prorrata_mensual.parquet
```

Responsabilidades:

- leer contratos anuales desde bronze;
- seleccionar dinámicamente la energía mensual del período;
- conservar solo contratos con energía mensual positiva;
- homologar el suministrador actual informado;
- asignar grupo balance base por distribuidora;
- aplicar override por distribuidora y licitación;
- construir `grupo_balance_final`;
- construir `grupo_balance`;
- construir `nombre_corto_balance`;
- calcular `prorrata_grupo_balance`.

Validación central:

```text
sum(prorrata_grupo_balance) por nombre_corto_balance = 1
```

### 13.2 `balance_regulado_mapeado_15min.parquet`

Builder:

```text
src/diferencias_compra/silver/balance_mapeado.py
```

Salida:

```text
data/silver/monthly/2026/202601/balance_regulado_mapeado_15min.parquet
```

Responsabilidades:

- leer el balance valorizado regulado desde bronze;
- mapear `nombre_barra_balance` + `tension_balance` hacia `punto_retiro_armo`;
- renombrar campos para separar barra de retiro y barra de compra;
- normalizar signo de energía y valorización de retiro;
- conservar trazabilidad del balance y del mapping.

Campos derivados:

```text
energia_retiro_kwh = -1 * medida_3_raw
valor_retiro_clp   = -1 * valorizado_clp_raw
```

### 13.3 `base_compra_grupo_15min.parquet`

Builder:

```text
src/diferencias_compra/silver/base_compra.py
```

Salida:

```text
data/silver/monthly/2026/202601/base_compra_grupo_15min.parquet
```

Responsabilidades:

- leer el balance regulado ya mapeado;
- aplicar factores de referenciación;
- expandir registros cuando un punto de retiro se reparte hacia más de un nudo nacional;
- aplicar factores de pérdida por sistema;
- mapear nudo nacional hacia barra CMg;
- incorporar CMg de compra;
- preparar la base de compra por grupo balance.

Llave profesional para CMg de compra:

```text
periodo
cuarto_hora
nombre_barra_cmg
```

Campo incorporado:

```text
cmg_compra_clp_kwh
```

### 13.4 `cobertura_contratos_balance.parquet`

Builder:

```text
src/diferencias_compra/silver/cobertura_contratos_balance.py
```

Salida:

```text
data/silver/monthly/2026/202601/cobertura_contratos_balance.parquet
```

Responsabilidades:

- comparar contratos y base de compra por `nombre_corto_balance`;
- detectar grupos con contratos activos sin base de compra;
- detectar grupos en base de compra sin contrato activo;
- validar suma de prorrata por grupo;
- generar reportes CSV auxiliares en `runs`.

Estados de cobertura:

```text
ok
solo_contratos
solo_base_compra
sin_datos
```

### 13.5 Orquestador silver

```cmd
difcompra construir-silver-periodo --periodo 202601 --overwrite
```

Orden de ejecución:

```text
1. contratos_regulados_prorrata_mensual
2. balance_regulado_mapeado
3. base_compra_grupo
4. cobertura_contratos_balance
```

---

## 14. Capa gold

La capa `gold` calcula resultados económicos, construye vistas analíticas, ejecuta auditoría integral y exporta resultados controlados.

### 14.1 Módulos

```text
src/diferencias_compra/gold/database.py
src/diferencias_compra/gold/detalle_calculo.py
src/diferencias_compra/gold/views.py
src/diferencias_compra/gold/auditoria.py
src/diferencias_compra/gold/exports.py
src/diferencias_compra/gold/builder.py
```

### 14.2 `database.py`

Responsabilidades:

- crear la base DuckDB mensual;
- crear esquemas `silver`, `gold`, `audit` y `meta`;
- registrar vistas `silver.*` sobre los Parquet silver;
- crear metadata de corrida;
- validar existencia y consistencia de insumos silver.

Salida principal:

```text
warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb
```

### 14.3 `detalle_calculo.py`

Responsabilidades:

- materializar `gold.fact_base_compra_valorizada_15min`;
- calcular `valor_compra_nudo_clp` antes de aplicar contratos;
- crear `gold.vw_detalle_contrato_15min` como vista no materializada;
- validar fórmulas, nulos críticos, conservación y expansión contractual estimada.

Objetos creados:

```text
gold.fact_base_compra_valorizada_15min
gold.vw_detalle_contrato_15min
meta.gold_detail_runs
```

### 14.4 `views.py`

Responsabilidades:

- crear vistas de resultados agregados;
- evitar consultas globales sobre el detalle contractual masivo;
- validar compilación, registros y conservación de totales.

Vistas creadas:

```text
gold.vw_resultado_por_contrato
gold.vw_resultado_por_suministrador
gold.vw_resultado_por_distribuidora
gold.vw_resultado_por_grupo_balance
gold.vw_resultado_por_sistema
gold.vw_resultado_por_nudo_nacional
gold.vw_resultado_por_barra_retiro
gold.vw_resultado_por_barra_compra
meta.gold_view_runs
```

### 14.5 `auditoria.py`

Responsabilidades:

- auditar objetos `silver`, `gold`, `audit` y `meta`;
- validar consistencia de período;
- validar cobertura contratos-balance;
- validar suma de prorratas;
- validar fórmulas principales;
- validar conservación `silver` → `gold`;
- validar conservación `gold` → contrato;
- validar conservación contrato → vistas resumen;
- registrar auditoría en DuckDB.

Tablas creadas:

```text
audit.audit_cuadres_gold
audit.audit_resumen_gold
```

### 14.6 `exports.py`

Responsabilidades:

- exportar resultados agregados y auditorías;
- generar Parquet, CSV, JSON y Excel ejecutivo;
- registrar metadata de exportación;
- excluir por política el detalle contractual masivo.

Directorio de salida:

```text
data/gold/monthly/2026/202601/exports/
```

Tabla de metadata:

```text
meta.gold_export_runs
```

### 14.7 `builder.py`

Responsabilidades:

- orquestar la capa `gold` completa;
- ejecutar `database`, `detalle_calculo`, `views`, `auditoria` y `exports`;
- detener el pipeline ante errores críticos, salvo configuración explícita;
- registrar metadata del pipeline en DuckDB.

Tabla de metadata:

```text
meta.gold_pipeline_runs
```

Comando recomendado para cierre real:

```cmd
difcompra construir-gold --periodo 202601 --overwrite
```

---

## 15. Capa reports

La capa `reports` genera el reporte formal de Diferencias por Compra desde la base DuckDB mensual. Esta capa no recalcula resultados económicos. Consume la capa `gold` auditada.

### 15.1 Módulos

```text
src/diferencias_compra/reports/queries.py
src/diferencias_compra/reports/excel.py
src/diferencias_compra/reports/auditoria.py
src/diferencias_compra/reports/builder.py
```

### 15.2 `queries.py`

Responsabilidades:

- centralizar el catálogo de consultas oficiales del reporte;
- declarar objetos requeridos;
- declarar objetos prohibidos para consultas masivas;
- separar consultas de negocio, auditoría, metadata y técnica;
- asegurar que el reporte no consulte ni exporte el detalle contractual quinceminutal masivo.

### 15.3 `excel.py`

Responsabilidades:

- validar la existencia de la base DuckDB mensual;
- validar objetos requeridos;
- ejecutar consultas de reporte;
- generar el Excel formal;
- generar metadata JSON del reporte;
- registrar metadata en DuckDB.

Artefactos principales:

```text
reports/monthly/2026/202601/reporte_diferencias_compra_202601.xlsx
reports/monthly/2026/202601/reporte_diferencias_compra_202601.json
```

Tabla de metadata:

```text
meta.report_excel_runs
```

### 15.4 `auditoria.py`

Responsabilidades:

- validar que el Excel exista;
- validar que el JSON de metadata exista;
- validar que el Excel pueda abrirse;
- validar hojas esperadas;
- validar consistencia entre workbook y metadata;
- validar política de no usar objetos masivos prohibidos;
- registrar auditoría del reporte en DuckDB.

Tabla de metadata:

```text
meta.report_audit_runs
```

### 15.5 `builder.py`

Responsabilidades:

- orquestar la capa `reports`;
- ejecutar generación Excel;
- ejecutar auditoría del reporte;
- detener el pipeline ante errores críticos;
- registrar metadata integral del pipeline reports.

Tabla de metadata:

```text
meta.report_pipeline_runs
```

### 15.6 Hojas esperadas del reporte

El reporte formal puede incluir, según configuración, hojas de negocio, auditoría, metadata y control técnico.

Hojas base:

```text
Portada
Indice
Diccionario
Resumen
```

Hojas de resultado:

```text
Contratos
Suministradores
Distribuidoras
Grupos
Sistemas
Nudos
BarrasRetiro
BarrasCompra
```

Hojas de auditoría y calidad:

```text
CuadreBase
CuadreVistas
Auditoria
Alertas
Prorratas
TopGrupos
```

Hojas de metadata y control técnico:

```text
Pipeline
Exports
Views
Detalle
ObjetosReq
ObjetosDB
ColumnasDB
```

### 15.7 Comando recomendado

```cmd
difcompra construir-reportes --periodo 202601 --overwrite
```

Orden real recomendado para cierre completo:

```cmd
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
```

---

## 16. Objetos DuckDB esperados

La base mensual DuckDB debe contener, como mínimo, los siguientes objetos para construir reportes.

### 16.1 Esquema `silver`

```text
silver.base_compra_grupo_15min
silver.contratos_regulados_prorrata_mensual
silver.cobertura_contratos_balance
```

### 16.2 Esquema `gold`

```text
gold.fact_base_compra_valorizada_15min
gold.vw_detalle_contrato_15min
gold.vw_resultado_por_contrato
gold.vw_resultado_por_suministrador
gold.vw_resultado_por_distribuidora
gold.vw_resultado_por_grupo_balance
gold.vw_resultado_por_sistema
gold.vw_resultado_por_nudo_nacional
gold.vw_resultado_por_barra_retiro
gold.vw_resultado_por_barra_compra
```

### 16.3 Esquema `audit`

```text
audit.audit_cuadres_gold
audit.audit_resumen_gold
```

### 16.4 Esquema `meta`

```text
meta.run_info
meta.input_files
meta.gold_detail_runs
meta.gold_view_runs
meta.gold_export_runs
meta.gold_pipeline_runs
meta.report_excel_runs
meta.report_audit_runs
meta.report_pipeline_runs
```

La vista `gold.vw_detalle_contrato_15min` existe para trazabilidad y consultas filtradas. No debe usarse rutinariamente con `COUNT(*)` global ni exportarse completa sin un flujo específico.

---

## 17. Comandos CLI

### 17.1 Ayuda general

```cmd
difcompra --help
```

### 17.2 Inspección de entradas

```cmd
difcompra inspeccionar-entradas --periodo 202601
```

### 17.3 Bronze

```cmd
difcompra construir-bronze-contract-mappings --anio 2026 --overwrite
difcompra construir-bronze-contratos --anio 2026 --overwrite
difcompra construir-bronze-fr --semestre 2026S1 --overwrite
difcompra construir-bronze-mappings --semestre 2026S1 --overwrite
difcompra construir-bronze-fp --periodo 202601 --overwrite
difcompra construir-bronze-cmg --periodo 202601 --overwrite
difcompra construir-bronze-balance --periodo 202601 --overwrite
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

### 17.4 Silver

```cmd
difcompra construir-silver-contratos --periodo 202601 --overwrite
difcompra construir-silver-balance --periodo 202601 --overwrite
difcompra construir-silver-base-compra --periodo 202601 --overwrite
difcompra construir-silver-cobertura --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
```

### 17.5 Gold

```cmd
difcompra construir-gold-database --periodo 202601 --overwrite
difcompra construir-gold-detalle --periodo 202601 --overwrite
difcompra construir-gold-views --periodo 202601 --overwrite
difcompra construir-gold-auditoria --periodo 202601 --overwrite
difcompra construir-gold-exports --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
```

Opciones útiles:

```cmd
difcompra construir-gold --periodo 202601 --overwrite --sin-exports
difcompra construir-gold --periodo 202601 --overwrite --sin-excel
difcompra construir-gold --periodo 202601 --overwrite --continuar-si-falla
```

### 17.6 Reports

```cmd
difcompra construir-reportes --periodo 202601 --overwrite
```

Opciones útiles:

```cmd
difcompra construir-reportes --periodo 202601 --overwrite --sin-auditoria
difcompra construir-reportes --periodo 202601 --overwrite --sin-hojas-tecnicas
difcompra construir-reportes --periodo 202601 --overwrite --continuar-si-falla
```

### 17.7 Flujo completo recomendado

```cmd
difcompra inspeccionar-entradas --periodo 202601
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
```

Para validar solo el cierre real desde una base `silver` ya disponible:

```cmd
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
```

---

## 18. Outputs esperados

### 18.1 Outputs silver para 202601

```text
data/silver/monthly/2026/202601/contratos_regulados_prorrata_mensual.parquet
data/silver/monthly/2026/202601/balance_regulado_mapeado_15min.parquet
data/silver/monthly/2026/202601/base_compra_grupo_15min.parquet
data/silver/monthly/2026/202601/cobertura_contratos_balance.parquet
```

### 18.2 Base DuckDB mensual

```text
warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb
```

### 18.3 Exports gold

```text
data/gold/monthly/2026/202601/exports/resultado_por_contrato_202601.parquet
data/gold/monthly/2026/202601/exports/resultado_por_contrato_202601.csv
data/gold/monthly/2026/202601/exports/resultado_por_suministrador_202601.parquet
data/gold/monthly/2026/202601/exports/resultado_por_suministrador_202601.csv
data/gold/monthly/2026/202601/exports/resultado_por_distribuidora_202601.parquet
data/gold/monthly/2026/202601/exports/resultado_por_distribuidora_202601.csv
data/gold/monthly/2026/202601/exports/resultado_por_grupo_balance_202601.parquet
data/gold/monthly/2026/202601/exports/resultado_por_grupo_balance_202601.csv
data/gold/monthly/2026/202601/exports/resultado_por_sistema_202601.parquet
data/gold/monthly/2026/202601/exports/resultado_por_sistema_202601.csv
data/gold/monthly/2026/202601/exports/resultado_por_nudo_nacional_202601.parquet
data/gold/monthly/2026/202601/exports/resultado_por_nudo_nacional_202601.csv
data/gold/monthly/2026/202601/exports/resultado_por_barra_retiro_202601.parquet
data/gold/monthly/2026/202601/exports/resultado_por_barra_retiro_202601.csv
data/gold/monthly/2026/202601/exports/resultado_por_barra_compra_202601.parquet
data/gold/monthly/2026/202601/exports/resultado_por_barra_compra_202601.csv
data/gold/monthly/2026/202601/exports/audit_resumen_gold_202601.parquet
data/gold/monthly/2026/202601/exports/audit_resumen_gold_202601.csv
data/gold/monthly/2026/202601/exports/audit_cuadres_gold_202601.parquet
data/gold/monthly/2026/202601/exports/audit_cuadres_gold_202601.csv
data/gold/monthly/2026/202601/exports/resumen_gold_202601.json
data/gold/monthly/2026/202601/exports/resumen_gold_202601.xlsx
```

### 18.4 Outputs reports

```text
reports/monthly/2026/202601/reporte_diferencias_compra_202601.xlsx
reports/monthly/2026/202601/reporte_diferencias_compra_202601.json
```

---

## 19. Evidencia de ejecución

Cada builder genera evidencia en `runs/`.

Ejemplos:

```text
runs/annual/2026/run_YYYYMMDD_HHMMSS/
runs/semestral/2026S1/run_YYYYMMDD_HHMMSS/
runs/2026/202601/run_YYYYMMDD_HHMMSS/
```

Cada ejecución puede contener:

```text
manifest/
logs/
reports/
exports/
```

Ejemplos de manifests:

```text
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/bronze_period_builder_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/silver_periodo_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/gold_database_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/gold_detalle_calculo_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/gold_views_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/gold_auditoria_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/gold_exports_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/gold_builder_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/reports_excel_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/reports_auditoria_202601.json
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/reports_builder_202601.json
```

Ejemplos de logs:

```text
runs/2026/202601/run_YYYYMMDD_HHMMSS/logs/gold_builder_202601.log
runs/2026/202601/run_YYYYMMDD_HHMMSS/logs/reports_builder_202601.log
```

---

## 20. Validaciones principales

### 20.1 Validaciones bronze

Bronze ejecuta validaciones como:

- existencia de archivos;
- tamaño de archivos;
- lectura de encabezados;
- columnas obligatorias;
- duplicados de llave técnica;
- campos obligatorios vacíos;
- valores de año, período o semestre;
- consistencia entre diccionario base y override;
- cantidad de registros procesados;
- advertencias por valores atípicos.

### 20.2 Validaciones silver

Silver ejecuta validaciones como:

- contratos activos con energía mensual positiva;
- homologación de suministradores;
- cobertura de distribuidoras contra grupo balance base;
- aplicación de overrides;
- `bloque2` válido;
- construcción de `nombre_corto_balance`;
- suma de prorratas igual a 1 por grupo balance;
- cobertura de barra/tensión contra `punto_retiro_armo`;
- suma de FR igual a 1 por punto de retiro;
- cobertura de factores de pérdida por sistema;
- cobertura de nudo nacional contra barra CMg;
- cobertura de CMg de compra;
- conservación de energía y valor después de aplicar FR;
- cobertura contratos-balance por `nombre_corto_balance`.

### 20.3 Validaciones gold

Gold ejecuta validaciones como:

- existencia de la base DuckDB mensual;
- existencia de objetos `silver`, `gold`, `audit` y `meta`;
- columnas obligatorias;
- consistencia del período;
- cobertura contratos-balance;
- suma de prorratas por grupo;
- ausencia de nulos críticos;
- fórmula de `valor_compra_nudo_clp`;
- fórmula de `diferencia_compra_clp`;
- conservación `silver` → `gold`;
- conservación `gold` → contrato;
- conservación contrato → vistas resumen;
- detección de valores atípicos;
- registro de auditoría en `audit.audit_cuadres_gold` y `audit.audit_resumen_gold`.

### 20.4 Validaciones reports

Reports ejecuta validaciones como:

- existencia de la base DuckDB mensual;
- existencia de objetos requeridos para generar el Excel;
- política de no consultar objetos masivos prohibidos;
- existencia del Excel generado;
- existencia del JSON de metadata;
- apertura válida del workbook;
- existencia de hojas esperadas;
- consistencia entre hojas y metadata JSON;
- registro de metadata en DuckDB;
- registro de auditoría del reporte.

Errores críticos detienen la ejecución.

Advertencias no detienen necesariamente la ejecución, pero deben revisarse.

---

## 21. Calidad de código y tests

### 21.1 Tests implementados

| Archivo | Propósito |
| ------- | --------- |
| `tests/reports/test_reports_queries.py` | Valida catálogo de consultas, objetos requeridos, política anti-detalle masivo y parámetros SQL. |
| `tests/reports/test_reports_excel.py` | Valida generación Excel, metadata JSON, paths, política de overwrite y workbook abierto con `openpyxl`. |
| `tests/reports/test_reports_auditoria.py` | Valida auditoría del Excel, hojas esperadas, JSON, metadata y fallas controladas. |
| `tests/reports/test_reports_builder.py` | Valida orquestador de reports, etapas, skips, errores, metadata y wrappers. |
| `tests/gold/test_gold_database.py` | Valida creación de base DuckDB mensual, schemas, vistas silver, metadata, manifest y overwrite. |
| `tests/gold/test_gold_views.py` | Valida vistas gold, conservación de totales, metadata y prohibición de materialización masiva. |

### 21.2 Comandos de validación

Ejecutar tests por bloque:

```cmd
python -m pytest tests\gold -q
python -m pytest tests\reports -q
```

Ejecutar todos los tests:

```cmd
python -m pytest tests -q
```

Compilar código y tests:

```cmd
python -m compileall src\diferencias_compra
python -m compileall tests
```

Ejecutar calidad con Ruff:

```cmd
ruff check .
```

Aplicar correcciones automáticas simples:

```cmd
ruff check . --fix
```

Formatear código:

```cmd
ruff format .
```

Validación recomendada antes de commit:

```cmd
python -m pytest tests\gold -q
python -m pytest tests\reports -q
python -m pytest tests -q
python -m compileall src\diferencias_compra
python -m compileall tests
ruff check .
```

Validación real del flujo final:

```cmd
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
```

---

## 22. Política de versionamiento

### 22.1 No versionar

No deben subirse a Git:

```text
data/raw/
data/bronze/
data/silver/
data/gold/
reports/
runs/
warehouse/
scratch/
*.parquet
*.duckdb
*.duckdb.wal
*.log
archivos CSV grandes
archivos Excel fuente
artefactos JSON generados
artefactos XLSX generados
```

### 22.2 Sí versionar

Sí deben versionarse:

```text
src/
config/
tests/
README.md
pyproject.toml
requirements.txt
.gitignore
```

Los diccionarios ubicados en `config/mappings/` deben versionarse, porque representan reglas controladas del proceso.

### 22.3 Revisión antes de staging

```cmd
git status --short
```

Detectar archivos generados que no deberían agregarse:

```cmd
git status --short | findstr /I "warehouse runs reports data\\gold data\\silver data\\bronze .duckdb .parquet .csv .xlsx .json .log"
```

---

## 23. Flujo Git recomendado

Crear rama feature desde `dev`:

```cmd
git switch dev
git pull origin dev
git switch -c feature/nombre-de-la-fase
```

Revisar archivos modificados:

```cmd
git status --short
```

Agregar solo código, tests, configuración y documentación:

```cmd
git add src
git add tests
git add config
git add README.md
git add pyproject.toml
git add requirements.txt
git add .gitignore
```

Verificar staging:

```cmd
git diff --cached --name-status
```

Commit:

```cmd
git commit -m "test: harden gold and reports layers"
```

Push:

```cmd
git push -u origin feature/tests-and-quality-hardening
```

Crear Pull Request hacia:

```text
base: dev
compare: feature/tests-and-quality-hardening
```

Título sugerido:

```text
test: harden gold and reports layers
```

Descripción sugerida:

```text
## Resumen

Se refuerzan las capas gold y reports con tests de contrato funcional, validación de metadata, auditoría de reportes, control de objetos requeridos y política anti-materialización masiva.

## Validaciones ejecutadas

- python -m pytest tests\gold -q
- python -m pytest tests\reports -q
- python -m pytest tests -q
- python -m compileall src\diferencias_compra
- python -m compileall tests
- ruff check .
- difcompra construir-gold --periodo 202601 --overwrite
- difcompra construir-reportes --periodo 202601 --overwrite

## Notas

No se versionan artefactos generados de data, warehouse, reports ni runs.
```

---

## 24. Advertencias operativas

### 24.1 CMg igual a cero

Indica que existen registros con costo marginal igual a cero.

Debe revisarse, pero no necesariamente corresponde a error.

### 24.2 CMg negativo

Indica que existen registros con costo marginal negativo.

Debe revisarse técnicamente.

### 24.3 Nombre corto no canónico

Advertencia generada en diccionarios de suministradores cuando el campo `nombre_corto` no viene en formato técnico canónico.

Esta advertencia no altera el valor original. Solo informa que la versión técnica `nombre_corto_norm` difiere del campo original.

### 24.4 Energía de balance igual a cero

En cobertura silver puede aparecer una advertencia por grupos con base de compra y energía referenciada igual a cero.

Debe revisarse, pero no necesariamente implica error si el grupo tiene estructura de balance sin consumo neto efectivo en el período.

### 24.5 Detalle contractual masivo

La vista `gold.vw_detalle_contrato_15min` puede representar cientos de millones de filas.

Reglas operativas:

```text
No ejecutar SELECT COUNT(*) global sobre gold.vw_detalle_contrato_15min.
No exportar gold.vw_detalle_contrato_15min completa sin flujo específico.
No usar la vista masiva como fuente directa del reporte formal.
Usar vistas agregadas gold para reportes y exports ordinarios.
```

### 24.6 Pipeline reports incompleto si no se ejecuta gold completo

Para construir reportes formales se requiere que exista la capa `gold` completa, incluyendo auditoría, exports y metadata del pipeline.

Comando correcto:

```cmd
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
```

No basta con ejecutar únicamente:

```cmd
difcompra construir-gold-database --periodo 202601 --overwrite
difcompra construir-gold-detalle --periodo 202601 --overwrite
difcompra construir-gold-views --periodo 202601 --overwrite
```

Ese flujo parcial no garantiza la existencia de `audit.audit_resumen_gold`, `audit.audit_cuadres_gold`, `meta.gold_export_runs` ni `meta.gold_pipeline_runs`.

---

## 25. Roadmap técnico

La capa `reports` ya está implementada como reporte Excel formal. Las mejoras posteriores recomendadas son:

1. Consolidación histórica en `warehouse`.
2. Dashboard ejecutivo HTML o aplicación web interna.
3. Exportación PDF formal si el proceso lo requiere.
4. Automatización CI/CD en GitHub Actions.
5. Tests adicionales para bronze y silver.
6. Documentación técnica por módulo en `docs/`.
7. Perfiles de ejecución para períodos grandes.
8. Estrategia de publicación controlada de reportes.
9. Paquete de instalación reproducible para usuarios internos.
10. Guía de revisión para terceros autorizados.

---

## 26. Glosario

| Término | Definición |
| ------- | ---------- |
| Diferencias por Compra | Diferencia entre valorización de retiros en punto de retiro y valorización en punto de compra. |
| Balance valorizado | Archivo mensual con medidas y valorizaciones asociadas a retiros. |
| CMg | Costo marginal utilizado para valorización. |
| Factor de Referenciación | Factor que reparte un punto de retiro hacia nudos nacionales. |
| Factor de Pérdida | Factor mensual por sistema utilizado para ajustar energía hacia punto de compra. |
| Punto de retiro armonización | Punto de retiro utilizado en las tablas de Armonización Tarifaria. |
| Nudo nacional | Nudo resultante de la referenciación para valorización de compra. |
| Barra CMg | Nomenclatura técnica usada para cruzar con el archivo de costos marginales. |
| Suministrador actual | Empresa generadora vigente informada por la distribuidora para contratos regulados. |
| Coordinado estandarizado | Versión formal del suministrador definida mediante diccionario maestro. |
| Grupo balance base | Código derivado de la distribuidora para construir el nexo con el balance. |
| Grupo balance override | Excepción por distribuidora y licitación. |
| Grupo balance final | Resultado entre grupo base y override. |
| Nombre corto balance | Llave construida para cruzar contratos con `Nombre_Corto` del balance valorizado. |
| Nombre corto suministrador | Nombre corto del coordinado suministrador. |
| raw | Capa de archivos fuente intactos. |
| bronze | Capa técnica inicial en Parquet. |
| silver | Capa preparada, cruzable, mapeada y validada. |
| gold | Capa de resultados económicos, vistas analíticas, auditoría y exports. |
| reports | Capa de presentación formal de resultados auditados. |
| warehouse | Base analítica mensual DuckDB y futura zona de consolidación histórica. |
| run_id | Identificador único de ejecución. |
| manifest | Archivo JSON con metadata técnica de una ejecución. |
| audit | Esquema o capa de validación técnica y cuadres. |
| meta | Esquema DuckDB con metadata de ejecución. |

---

## Resumen final

Este repositorio implementa una arquitectura de datos por capas para automatizar el cálculo mensual de Diferencias por Compra.

La capa `bronze` transforma insumos mensuales, semestrales y anuales a Parquet con evidencia de ejecución.

La capa `silver` prepara la información de cálculo, aplicando diccionarios, mappings, factores de referenciación, factores de pérdida, CMg de compra y controles de cobertura.

La capa `gold` calcula la base valorizada, aplica prorratas contractuales, genera vistas analíticas, ejecuta auditoría integral y exporta resultados controlados.

La capa `reports` genera el Excel formal desde los resultados auditados de `gold`, sin recalcular la lógica económica.

El objetivo final es disponer de una automatización mensual reproducible, auditable, técnicamente defendible y apta para revisión profesional.
