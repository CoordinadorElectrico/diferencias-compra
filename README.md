# Diferencias por Compra

Automatización técnica, reproducible y auditable para procesar insumos, construir la base mensual de cálculo de Diferencias por Compra, ejecutar validaciones, generar resultados económicos y producir paquetes mensuales de revisión para retiros regulados en distribución.

El proyecto implementa una arquitectura por capas sobre Python, Parquet y DuckDB. La DuckDB mensual funciona como motor interno de cálculo, trazabilidad y auditoría. El entregable estándar de revisión se genera como un paquete controlado en `publish/`, compuesto por Excel, manifest, checksums SHA-256 y README operativo del paquete.

---

## Vista rápida

| Elemento                     | Descripción                                                      |
| ---------------------------- | ---------------------------------------------------------------- |
| Motor interno                | DuckDB mensual en `warehouse/`                                   |
| Formato técnico interno      | Parquet                                                          |
| Entregable de revisión       | Paquete mensual en `publish/`                                    |
| Comando final de publicación | `difcompra construir-paquete-revision`                           |
| Flujo de datos               | `raw → bronze → silver → gold → review`                          |
| Objetivo                     | Cálculo reproducible, auditable y apto para revisión profesional |

Flujo mensual recomendado:

```cmd
difcompra inspeccionar-entradas --periodo 202601
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

---

## Tabla de contenidos

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Estado actual del desarrollo](#2-estado-actual-del-desarrollo)
3. [Arquitectura general](#3-arquitectura-general)
4. [Principios de diseño](#4-principios-de-diseño)
5. [Stack técnico](#5-stack-técnico)
6. [Estructura del repositorio](#6-estructura-del-repositorio)
7. [Instalación y preparación del entorno](#7-instalación-y-preparación-del-entorno)
8. [Configuración](#8-configuración)
9. [Diccionarios maestros](#9-diccionarios-maestros)
10. [Capas de datos](#10-capas-de-datos)
11. [Modelo conceptual del cálculo](#11-modelo-conceptual-del-cálculo)
12. [Fórmulas vigentes](#12-fórmulas-vigentes)
13. [Capa bronze](#13-capa-bronze)
14. [Capa silver](#14-capa-silver)
15. [Capa gold](#15-capa-gold)
16. [Capa reports](#16-capa-reports)
17. [Capa review](#17-capa-review)
18. [Objetos DuckDB esperados](#18-objetos-duckdb-esperados)
19. [Comandos CLI](#19-comandos-cli)
20. [Flujo mensual recomendado](#20-flujo-mensual-recomendado)
21. [Outputs esperados](#21-outputs-esperados)
22. [Evidencia de ejecución](#22-evidencia-de-ejecución)
23. [Validaciones principales](#23-validaciones-principales)
24. [Calidad de código y tests](#24-calidad-de-código-y-tests)
25. [Política de versionamiento](#25-política-de-versionamiento)
26. [Flujo Git recomendado](#26-flujo-git-recomendado)
27. [Advertencias operativas](#27-advertencias-operativas)
28. [Roadmap técnico](#28-roadmap-técnico)
29. [Glosario](#29-glosario)

---

## 1. Resumen ejecutivo

Este repositorio automatiza el cálculo mensual de Diferencias por Compra para retiros regulados en distribución, con foco en trazabilidad, auditabilidad, reproducibilidad y control técnico.

El flujo permite:

* leer y validar insumos mensuales, semestrales y anuales;
* transformar datos fuente a formatos técnicos eficientes;
* aplicar diccionarios maestros y reglas controladas;
* construir datos `bronze`, `silver` y `gold`;
* calcular valorización de retiro, valorización de compra y diferencia económica;
* generar una DuckDB mensual como motor interno de cálculo;
* auditar energía, valorización, prorratas, cobertura y consistencia de resultados;
* generar vistas, reportes y exports controlados;
* construir un paquete mensual de revisión en `publish/`.

La estrategia del proyecto distingue entre:

```text
DuckDB mensual interna:
    Motor de cálculo, auditoría, consulta técnica y respaldo reproducible.

Paquete de revisión:
    Artefacto subible estándar para revisión externa, publicación operativa
    o control mensual.
```

La DuckDB mensual no se publica como entregable estándar. Se conserva como respaldo técnico interno. El paquete mensual de revisión contiene archivos livianos, controlados y verificables.

El objetivo es reducir trabajo manual, disminuir riesgo operativo, facilitar reprocesos históricos y dejar una base técnica defendible ante revisión interna, auditoría o consultas de terceros autorizados.

---

## 2. Estado actual del desarrollo

| Capa        | Estado                     | Descripción                                                                       |
| ----------- | -------------------------- | --------------------------------------------------------------------------------- |
| `raw`       | Definida                   | Conserva insumos fuente intactos.                                                 |
| `bronze`    | Implementada               | Convierte insumos a Parquet, valida estructura inicial y deja evidencia.          |
| `silver`    | Implementada               | Prepara datos de cálculo: contratos, balance mapeado, base de compra y cobertura. |
| `gold`      | Implementada               | Calcula base valorizada, vistas analíticas, auditoría y exports controlados.      |
| `reports`   | Implementada               | Genera reporte Excel formal y auditoría técnica del reporte.                      |
| `review`    | Implementada               | Genera paquete mensual subible: Excel de revisión, manifest, checksums y README.  |
| `warehouse` | Implementado               | Base DuckDB mensual con esquemas `silver`, `gold`, `audit` y `meta`.              |
| `tests`     | Implementados parcialmente | Tests unitarios y de contrato funcional para `gold` y `reports`.                  |

Estado por artefacto:

```text
data/raw:       insumos fuente intactos.
data/bronze:    Parquet inicial validado.
data/silver:    Parquet preparado para cálculo.
warehouse:      DuckDB mensual interna.
data/gold:      exports controlados de gold.
reports:        reporte formal interno.
publish:        paquete mensual de revisión subible.
runs:           evidencia de ejecución.
```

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
        ├── data/gold/monthly/{anio}/{periodo}/exports
        ├── reports/monthly/{anio}/{periodo}
        └── publish/monthly/{anio}/{periodo}
```

La DuckDB mensual se conserva como base interna de cálculo, trazabilidad y auditoría. No es el entregable estándar de publicación.

El paquete mensual de revisión se ubica en:

```text
publish/monthly/{anio}/{periodo}/
```

y contiene:

```text
reporte_diferencias_compra_{periodo}_revision.xlsx
manifest_revision_{periodo}.json
checksums_sha256_{periodo}.txt
README_revision_{periodo}.txt
```

---

## 4. Principios de diseño

### 4.1 Trazabilidad completa

Cada salida debe poder explicarse desde sus insumos originales o controlados.

La automatización registra:

* período;
* año;
* mes;
* semestre;
* `run_id`;
* rutas de entrada;
* rutas de salida;
* tamaños de archivo;
* validaciones;
* errores críticos;
* advertencias;
* registros procesados;
* objetos DuckDB creados;
* manifests JSON;
* logs de ejecución;
* metadata persistida en DuckDB;
* artefactos exportados;
* artefactos de revisión publicados.

### 4.2 Separación de responsabilidades

Cada capa tiene una responsabilidad específica.

```text
raw:
    Conserva archivos fuente intactos.

config:
    Conserva parámetros, diccionarios y mappings versionados.

bronze:
    Convierte insumos a Parquet, valida estructura inicial y agrega trazabilidad.

silver:
    Prepara datos de cálculo, aplica mappings, referenciación, pérdidas,
    CMg de compra y controles de cobertura.

gold:
    Calcula valorización de compra, aplica prorratas contractuales,
    genera vistas analíticas, auditorías y exports controlados.

reports:
    Presenta resultados auditados de gold sin recalcularlos.

review:
    Arma el paquete mensual subible de revisión.

runs:
    Conserva evidencia de ejecución.

warehouse:
    Conserva la base DuckDB mensual y su metadata técnica.
```

### 4.3 No alteración de fuentes

Los archivos ubicados en `data/raw` no deben modificarse manualmente después de incorporarse al proyecto.

Los diccionarios en `config/mappings` sí son archivos maestros controlados y versionados en Git.

### 4.4 Reproducibilidad

Cada ejecución debe poder repetirse con los mismos insumos, configuración y versión de código, obteniendo los mismos resultados dentro de las tolerancias definidas.

### 4.5 Validación temprana

El proyecto debe detectar errores de estructura, columnas faltantes, duplicados, valores vacíos, problemas de cobertura y problemas de consistencia antes de generar resultados económicos o paquetes de revisión.

### 4.6 No recalcular fuera de la capa validada

Las capas `reports` y `review` no recalculan la lógica económica. Presentan o empaquetan resultados desde `gold`.

Regla de diseño:

```text
gold calcula y audita.
reports presenta.
review empaqueta para revisión.
```

### 4.7 Evitar materializaciones masivas innecesarias

La vista `gold.vw_detalle_contrato_15min` puede representar cientos de millones de filas.

Estrategia adoptada:

```text
materializar la base gold valorizada por grupo balance;
crear vista contractual 15-min no materializada;
crear vistas agregadas para resultados oficiales;
generar reportes desde vistas agregadas o consultas agregadas controladas;
no publicar DuckDB completa como estándar mensual;
generar extractos específicos bajo demanda si se requiere auditoría detallada.
```

### 4.8 Publicación controlada

El paquete de revisión se diseña como artefacto subible, liviano y controlado.

No debe incluir:

```text
DuckDB interna mensual
raw completo
bronze completo
silver completo
gold completo
logs
runs
scratch
parquets auxiliares
archivos temporales
```

---

## 5. Stack técnico

| Componente               | Decisión                     |
| ------------------------ | ---------------------------- |
| Lenguaje                 | Python 3.12                  |
| CLI                      | Typer                        |
| Tablas grandes           | Polars                       |
| Motor analítico          | DuckDB                       |
| Formato técnico interno  | Parquet                      |
| Base analítica mensual   | DuckDB                       |
| Configuración            | YAML                         |
| Diccionarios maestros    | CSV versionados              |
| Reportes                 | Excel `.xlsx`                |
| Paquete de revisión      | Excel + JSON + TXT + SHA-256 |
| Evidencia                | JSON / LOG / CSV             |
| Exports                  | Parquet / CSV / XLSX / JSON  |
| Calidad de código        | Ruff, pytest, compileall     |
| Tipado estático objetivo | mypy                         |
| Paquete Python           | `diferencias_compra`         |
| Comando CLI              | `difcompra`                  |

DuckDB se utiliza como motor analítico local para construir una base mensual auditable, consultar Parquet `silver`, persistir resultados `gold`, generar vistas agregadas y almacenar metadata de ejecución.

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
│  ├─ semesters/
│  ├─ annual/
│  └─ mappings/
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
├─ publish/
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
│     │  ├─ queries.py
│     │  ├─ excel.py
│     │  ├─ auditoria.py
│     │  └─ builder.py
│     ├─ review/
│     │  ├─ __init__.py
│     │  ├─ report.py
│     │  └─ package.py
│     └─ io/
│        ├─ hashing.py
│        └─ paths.py
│
└─ tests/
   ├─ gold/
   └─ reports/
```

Los directorios `data/`, `warehouse/`, `runs/`, `reports/` y `publish/` contienen artefactos generados o datos operativos. En general no deben versionarse.

---

## 7. Instalación y preparación del entorno

### 7.1 Crear entorno virtual

```cmd
python -m venv .venv
.venv\Scripts\activate
```

### 7.2 Instalar dependencias

```cmd
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Si el proyecto usa instalación editable:

```cmd
python -m pip install -e .
```

### 7.3 Verificar CLI

```cmd
difcompra --help
```

### 7.4 Verificar comando de paquete de revisión

```cmd
difcompra construir-paquete-revision --help
```

---

## 8. Configuración

La configuración se divide por alcance temporal.

### 8.1 Configuración base

Archivo:

```text
config/base.yml
```

Contiene parámetros generales del proyecto:

* proceso;
* zona horaria;
* separador CSV;
* codificación esperada;
* sistemas válidos;
* política de signos;
* tolerancias generales;
* rutas estándar;
* parámetros transversales.

### 8.2 Configuración mensual

Archivo ejemplo:

```text
config/periods/202601.yml
```

Define los insumos mensuales del período:

* balance valorizado Norte Distribución;
* balance valorizado Sur Distribución;
* costos marginales;
* factores de pérdida;
* semestre de factores de referenciación;
* año de contratos regulados;
* mappings aplicables;
* rutas esperadas de salidas.

### 8.3 Configuración semestral

Archivo ejemplo:

```text
config/semesters/2026S1.yml
```

Define insumos asociados al semestre:

* archivo de factores de referenciación;
* mapping de barra de balance a punto de retiro de armonización;
* mapping de nudo nacional a barra CMg;
* salidas bronze semestrales.

### 8.4 Configuración anual

Archivo ejemplo:

```text
config/annual/2026.yml
```

Define:

* archivo anual de contratos regulados;
* hoja útil del Excel;
* fila de encabezados;
* fila inicial de datos;
* diccionarios anuales de contratos;
* salidas bronze anuales.

---

## 9. Diccionarios maestros

Los diccionarios maestros controlados se almacenan en:

```text
config/mappings/
```

Estos archivos deben versionarse en Git porque representan reglas controladas del proceso.

### 9.1 Diccionario de suministrador actual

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

### 9.2 Diccionario de distribuidora a grupo balance base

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

### 9.3 Diccionario de override por distribuidora y licitación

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

### 9.4 Mapping barra balance a punto de retiro

Archivo:

```text
config/mappings/2026S1_barra_balance_a_punto_retiro_armo.csv
```

Objetivo:

Relacionar barra/tensión del balance valorizado con el punto de retiro usado en tablas de Armonización Tarifaria.

Llave conceptual:

```text
nombre_barra_balance
tension_balance
```

Campo incorporado en `silver`:

```text
punto_retiro_armo
```

### 9.5 Mapping nudo nacional a barra CMg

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

## 10. Capas de datos

### 10.1 `data/raw`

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

### 10.2 `data/bronze`

Primera conversión técnica a Parquet.

Bronze puede:

* leer CSV o Excel;
* validar existencia de archivos;
* validar encabezados;
* seleccionar columnas relevantes;
* convertir tipos básicos;
* conservar valores originales;
* agregar metadatos;
* generar Parquet;
* generar manifest;
* generar logs.

Bronze no debe:

* calcular Diferencias por Compra;
* aplicar prorratas;
* aplicar factores de referenciación;
* aplicar factores de pérdida;
* cruzar contratos con balance;
* cambiar signos económicos finales;
* construir resultados finales;
* publicar reportes finales.

### 10.3 `data/silver`

Capa preparada, mapeada, referenciada y validada para cálculo.

Silver puede:

* aplicar diccionarios maestros;
* construir `grupo_balance_final`;
* construir `nombre_corto_balance`;
* seleccionar energía mensual contractual;
* calcular prorrata contractual por grupo balance;
* mapear barra/tensión de retiro hacia `punto_retiro_armo`;
* aplicar factores de referenciación;
* aplicar factores de pérdida;
* mapear nudo nacional hacia barra CMg;
* incorporar CMg de compra;
* generar controles de cobertura contratos-balance.

### 10.4 `warehouse`

Contiene la base DuckDB mensual usada por `gold`, `reports` y `review`.

Ejemplo:

```text
warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb
```

La DuckDB mensual contiene:

```text
silver
gold
audit
meta
```

La base DuckDB mensual no debe versionarse en Git ni publicarse como entregable estándar.

### 10.5 `data/gold`

Contiene artefactos exportados de la capa `gold`.

Ejemplo:

```text
data/gold/monthly/2026/202601/exports/
```

Gold exporta resultados agregados y auditorías. No exporta por defecto el detalle contractual 15-min masivo.

### 10.6 `reports`

Contiene el reporte formal interno del período.

Ejemplo:

```text
reports/monthly/2026/202601/
```

### 10.7 `publish`

Contiene el paquete mensual subible de revisión.

Ejemplo:

```text
publish/monthly/2026/202601/
```

Contenido estándar:

```text
reporte_diferencias_compra_202601_revision.xlsx
manifest_revision_202601.json
checksums_sha256_202601.txt
README_revision_202601.txt
```

---

## 11. Modelo conceptual del cálculo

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
paquete mensual de revisión
```

La unidad mínima operativa del proyecto es el período mensual en formato `YYYYMM`.

---

## 12. Fórmulas vigentes

### 12.1 Silver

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

### 12.2 Gold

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

---

## 13. Capa bronze

La capa `bronze` incluye builders especializados para:

* diccionarios anuales de contratos;
* contratos regulados anuales;
* factores de referenciación semestrales;
* mappings semestrales;
* factores de pérdida mensuales;
* costos marginales mensuales;
* balance valorizado regulado mensual;
* orquestador completo de bronze por período.

Comando recomendado:

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

---

## 14. Capa silver

La capa `silver` prepara la información mensual para el cálculo económico.

Outputs principales:

```text
data/silver/monthly/2026/202601/contratos_regulados_prorrata_mensual.parquet
data/silver/monthly/2026/202601/balance_regulado_mapeado_15min.parquet
data/silver/monthly/2026/202601/base_compra_grupo_15min.parquet
data/silver/monthly/2026/202601/cobertura_contratos_balance.parquet
```

Comando recomendado:

```cmd
difcompra construir-silver-periodo --periodo 202601 --overwrite
```

Orden conceptual:

```text
1. contratos_regulados_prorrata_mensual
2. balance_regulado_mapeado
3. base_compra_grupo
4. cobertura_contratos_balance
```

---

## 15. Capa gold

La capa `gold` calcula resultados económicos, construye vistas analíticas, ejecuta auditoría integral y exporta resultados controlados.

Módulos:

```text
src/diferencias_compra/gold/database.py
src/diferencias_compra/gold/detalle_calculo.py
src/diferencias_compra/gold/views.py
src/diferencias_compra/gold/auditoria.py
src/diferencias_compra/gold/exports.py
src/diferencias_compra/gold/builder.py
```

Objetos principales:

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
audit.audit_cuadres_gold
audit.audit_resumen_gold
```

Comando recomendado:

```cmd
difcompra construir-gold --periodo 202601 --overwrite
```

---

## 16. Capa reports

La capa `reports` genera el reporte formal interno desde la DuckDB mensual.

Módulos:

```text
src/diferencias_compra/reports/queries.py
src/diferencias_compra/reports/excel.py
src/diferencias_compra/reports/auditoria.py
src/diferencias_compra/reports/builder.py
```

Comando recomendado:

```cmd
difcompra construir-reportes --periodo 202601 --overwrite
```

Esta capa no recalcula la lógica económica. Consume resultados auditados desde `gold`.

---

## 17. Capa review

La capa `review` construye el paquete mensual subible de revisión.

Módulos:

```text
src/diferencias_compra/review/__init__.py
src/diferencias_compra/review/report.py
src/diferencias_compra/review/package.py
```

### 17.1 Reporte de revisión

El reporte de revisión se genera desde `gold`, `audit`, `silver` y el parquet bronze original de balance.

Hojas esperadas:

```text
01_PORTADA
02_INFORME
03_RESULTADOS x CONTRATO
04_RESULTADOS x SISTEMA
05_REVISA_RETIROS
06_ASOCIACION BARRA
07_PARAMETROS
08_MCYF
09_AUDITORIA
```

Características del Excel:

```text
zoom 80%;
líneas de cuadrícula desactivadas;
hojas numeradas;
tensiones limpias sin decimal artificial;
sin hojas técnicas internas;
sin detalle contractual 15-min masivo sin agregar.
```

### 17.2 Paquete mensual de revisión

El paquete mensual contiene:

```text
reporte_diferencias_compra_{periodo}_revision.xlsx
manifest_revision_{periodo}.json
checksums_sha256_{periodo}.txt
README_revision_{periodo}.txt
```

Comando CLI:

```cmd
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

Opcionalmente, puede ejecutarse como módulo Python:

```cmd
python -m diferencias_compra.review.package --periodo 202601 --overwrite
```

El paquete no incluye la DuckDB interna mensual. La DuckDB interna se mantiene como motor de cálculo, auditoría y respaldo técnico.

---

## 18. Objetos DuckDB esperados

### 18.1 Esquema `silver`

```text
silver.base_compra_grupo_15min
silver.contratos_regulados_prorrata_mensual
silver.cobertura_contratos_balance
```

### 18.2 Esquema `gold`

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

### 18.3 Esquema `audit`

```text
audit.audit_cuadres_gold
audit.audit_resumen_gold
```

### 18.4 Esquema `meta`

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

La vista `gold.vw_detalle_contrato_15min` existe para trazabilidad y consultas filtradas. No debe exportarse completa sin un flujo específico.

---

## 19. Comandos CLI

### 19.1 Ayuda general

```cmd
difcompra --help
```

### 19.2 Inspección de entradas

```cmd
difcompra inspeccionar-entradas --periodo 202601
```

### 19.3 Bronze

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

### 19.4 Silver

```cmd
difcompra construir-silver-periodo --periodo 202601 --overwrite
```

### 19.5 Gold

```cmd
difcompra construir-gold --periodo 202601 --overwrite
```

Opciones útiles:

```cmd
difcompra construir-gold --periodo 202601 --overwrite --sin-exports
difcompra construir-gold --periodo 202601 --overwrite --sin-excel
difcompra construir-gold --periodo 202601 --overwrite --continuar-si-falla
```

### 19.6 Reports

```cmd
difcompra construir-reportes --periodo 202601 --overwrite
```

### 19.7 Review

```cmd
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

Opciones útiles:

```cmd
difcompra construir-paquete-revision --periodo 202601 --overwrite --quiet
difcompra construir-paquete-revision --periodo 202601 --output-dir publish\monthly\2026\202601 --overwrite
```

---

## 20. Flujo mensual recomendado

### 20.1 Flujo completo desde cero

```cmd
difcompra inspeccionar-entradas --periodo 202601
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

### 20.2 Flujo desde silver ya disponible

```cmd
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

### 20.3 Flujo histórico de validación

```cmd
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-paquete-revision --periodo %p --overwrite
```

### 20.4 Flujo de publicación real atrasada

```cmd
for %p in (202601 202602 202603 202604) do difcompra inspeccionar-entradas --periodo %p
for %p in (202601 202602 202603 202604) do difcompra construir-bronze-periodo --periodo %p --overwrite
for %p in (202601 202602 202603 202604) do difcompra construir-silver-periodo --periodo %p --overwrite
for %p in (202601 202602 202603 202604) do difcompra construir-gold --periodo %p --overwrite
for %p in (202601 202602 202603 202604) do difcompra construir-paquete-revision --periodo %p --overwrite
```

---

## 21. Outputs esperados

### 21.1 Outputs silver

```text
data/silver/monthly/{anio}/{periodo}/contratos_regulados_prorrata_mensual.parquet
data/silver/monthly/{anio}/{periodo}/balance_regulado_mapeado_15min.parquet
data/silver/monthly/{anio}/{periodo}/base_compra_grupo_15min.parquet
data/silver/monthly/{anio}/{periodo}/cobertura_contratos_balance.parquet
```

### 21.2 DuckDB mensual

```text
warehouse/monthly/{anio}/{periodo}/diferencias_compra_{periodo}.duckdb
```

### 21.3 Exports gold

```text
data/gold/monthly/{anio}/{periodo}/exports/
```

### 21.4 Reports

```text
reports/monthly/{anio}/{periodo}/
```

### 21.5 Review package

```text
publish/monthly/{anio}/{periodo}/reporte_diferencias_compra_{periodo}_revision.xlsx
publish/monthly/{anio}/{periodo}/manifest_revision_{periodo}.json
publish/monthly/{anio}/{periodo}/checksums_sha256_{periodo}.txt
publish/monthly/{anio}/{periodo}/README_revision_{periodo}.txt
```

---

## 22. Evidencia de ejecución

Cada builder puede generar evidencia en `runs/`.

Ejemplos:

```text
runs/annual/{anio}/run_YYYYMMDD_HHMMSS/
runs/semestral/{semestre}/run_YYYYMMDD_HHMMSS/
runs/{anio}/{periodo}/run_YYYYMMDD_HHMMSS/
```

Cada ejecución puede contener:

```text
manifest/
logs/
reports/
exports/
```

---

## 23. Validaciones principales

### 23.1 Bronze

Bronze valida:

* existencia de archivos;
* tamaño de archivos;
* lectura de encabezados;
* columnas obligatorias;
* duplicados de llave técnica;
* campos obligatorios vacíos;
* valores de año, período o semestre;
* consistencia entre diccionario base y override;
* cantidad de registros procesados.

### 23.2 Silver

Silver valida:

* contratos activos con energía mensual positiva;
* homologación de suministradores;
* cobertura de distribuidoras contra grupo balance base;
* aplicación de overrides;
* construcción de `nombre_corto_balance`;
* suma de prorratas igual a 1 por grupo balance;
* cobertura de barra/tensión contra `punto_retiro_armo`;
* suma de FR igual a 1 por punto de retiro;
* cobertura de factores de pérdida;
* cobertura de nudo nacional contra barra CMg;
* cobertura de CMg de compra;
* cobertura contratos-balance por `nombre_corto_balance`.

### 23.3 Gold

Gold valida:

* existencia de la DuckDB mensual;
* existencia de objetos `silver`, `gold`, `audit` y `meta`;
* columnas obligatorias;
* consistencia del período;
* cobertura contratos-balance;
* suma de prorratas por grupo;
* ausencia de nulos críticos;
* fórmula de `valor_compra_nudo_clp`;
* fórmula de `diferencia_compra_clp`;
* conservación `silver` → `gold`;
* conservación `gold` → contrato;
* conservación contrato → vistas resumen;
* detección de valores atípicos.

### 23.4 Reports

Reports valida:

* existencia de la DuckDB mensual;
* existencia de objetos requeridos;
* política de no consultar objetos masivos prohibidos;
* existencia del Excel generado;
* existencia del JSON de metadata;
* apertura válida del workbook;
* existencia de hojas esperadas;
* consistencia entre workbook y metadata.

### 23.5 Review

Review valida:

* existencia de DuckDB interna;
* existencia de balance bronze original;
* construcción correcta del Excel de revisión;
* construcción del manifest;
* construcción de checksums SHA-256;
* construcción del README;
* limpieza del paquete;
* ausencia de DuckDB, logs, parquets o basura técnica en `publish`.

---

## 24. Calidad de código y tests

### 24.1 Tests

Ejecutar tests por bloque:

```cmd
python -m pytest tests\gold -q
python -m pytest tests\reports -q
```

Ejecutar todos los tests:

```cmd
python -m pytest tests -q
```

### 24.2 Compilación

```cmd
python -m compileall src\diferencias_compra
python -m compileall tests
```

### 24.3 Calidad con Ruff

```cmd
ruff check .
ruff format .
```

### 24.4 Validación mínima antes de commit

```cmd
python -m py_compile src\diferencias_compra\cli.py
python -m py_compile src\diferencias_compra\review\report.py
python -m py_compile src\diferencias_compra\review\package.py
difcompra construir-paquete-revision --periodo 202506 --overwrite
```

### 24.5 Validación histórica de review

```cmd
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-paquete-revision --periodo %p --overwrite
```

### 24.6 Validación visual del Excel de revisión

```cmd
python -c "from openpyxl import load_workbook; p=r'publish\monthly\2025\202506\reporte_diferencias_compra_202506_revision.xlsx'; wb=load_workbook(p, read_only=False); print(wb.sheetnames); print([(ws.title, ws.sheet_view.zoomScale, ws.sheet_view.showGridLines) for ws in wb.worksheets]); wb.close()"
```

Resultado esperado:

```text
01_PORTADA
02_INFORME
03_RESULTADOS x CONTRATO
04_RESULTADOS x SISTEMA
05_REVISA_RETIROS
06_ASOCIACION BARRA
07_PARAMETROS
08_MCYF
09_AUDITORIA
```

Todas las hojas deben quedar con zoom `80` y sin líneas de cuadrícula.

---

## 25. Política de versionamiento

### 25.1 No versionar

No deben subirse a Git:

```text
data/raw/
data/bronze/
data/silver/
data/gold/
reports/
publish/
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
artefactos TXT generados
```

### 25.2 Sí versionar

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

Los diccionarios ubicados en `config/mappings/` deben versionarse porque representan reglas controladas del proceso.

### 25.3 Revisión antes de staging

```cmd
git status --short
```

Detectar archivos generados que no deberían agregarse:

```cmd
git status --short | findstr /I "warehouse runs reports publish data\\gold data\\silver data\\bronze .duckdb .parquet .csv .xlsx .json .log"
```

---

## 26. Flujo Git recomendado

### 26.1 Crear rama feature

```cmd
git switch dev
git pull --ff-only origin dev
git switch -c feature/nombre-de-la-fase
```

### 26.2 Revisar cambios

```cmd
git status --short
git diff -- README.md
```

### 26.3 Agregar solo código, documentación y configuración

```cmd
git add src\diferencias_compra\cli.py
git add src\diferencias_compra\review\__init__.py
git add src\diferencias_compra\review\report.py
git add src\diferencias_compra\review\package.py
git add README.md
```

Si se modificó `.gitignore`:

```cmd
git add .gitignore
```

### 26.4 Verificar staging

```cmd
git diff --cached --name-status
```

### 26.5 Commit

```cmd
git commit -m "feat: construir paquete mensual de revision"
```

### 26.6 Actualizar contra `dev`

```cmd
git fetch origin
git rebase origin/dev
```

Si hubo rebase, volver a validar:

```cmd
python -m py_compile src\diferencias_compra\cli.py
python -m py_compile src\diferencias_compra\review\report.py
python -m py_compile src\diferencias_compra\review\package.py
difcompra construir-paquete-revision --periodo 202506 --overwrite
```

### 26.7 Push

Si no hubo rebase:

```cmd
git push
```

Si hubo rebase:

```cmd
git push --force-with-lease
```

### 26.8 Pull Request

Crear PR:

```text
base: dev
compare: feature/review-database-optimization
title: feat: construir paquete mensual de revisión
```

Descripción sugerida:

```text
## Resumen

Se agrega la capa review para construir el paquete mensual subible de revisión.

Incluye:
- reporte Excel de revisión;
- manifest JSON;
- checksums SHA-256;
- README del paquete;
- validación de limpieza del paquete;
- comando CLI `difcompra construir-paquete-revision`;
- separación entre motor interno DuckDB y artefacto subible.

## Validaciones ejecutadas

- python -m py_compile src\diferencias_compra\cli.py
- python -m py_compile src\diferencias_compra\review\report.py
- python -m py_compile src\diferencias_compra\review\package.py
- difcompra construir-paquete-revision --periodo 202506 --overwrite
- for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-paquete-revision --periodo %p --overwrite

## Notas

No se versionan artefactos generados de data, warehouse, reports, publish ni runs.
```

---

## 27. Advertencias operativas

### 27.1 CMg igual a cero

Indica que existen registros con costo marginal igual a cero.

Debe revisarse, pero no necesariamente corresponde a error.

### 27.2 CMg negativo

Indica que existen registros con costo marginal negativo.

Debe revisarse técnicamente.

### 27.3 Energía negativa o cero

Puede ocurrir por condiciones operativas reales, microgeneración, PMGD, correcciones o estructuras específicas de balance.

Debe revisarse por materialidad, no tratarse automáticamente como error crítico.

### 27.4 Detalle contractual masivo

La vista `gold.vw_detalle_contrato_15min` puede representar cientos de millones de filas.

Reglas operativas:

```text
No ejecutar SELECT COUNT(*) global sobre gold.vw_detalle_contrato_15min.
No exportar gold.vw_detalle_contrato_15min completa sin flujo específico.
No publicar DuckDB mensual interna como paquete estándar.
Usar vistas agregadas para reportes ordinarios.
Generar extractos específicos bajo demanda si una revisión lo requiere.
```

### 27.5 Review package no reemplaza DuckDB interna

El paquete mensual de revisión no reemplaza la DuckDB interna. La DuckDB interna sigue siendo el respaldo técnico reproducible del proceso.

---

## 28. Roadmap técnico

Mejoras recomendadas:

1. Consolidación histórica en `warehouse`.
2. Generación de extractos controlados bajo demanda.
3. Dashboard ejecutivo HTML o aplicación web interna.
4. Exportación PDF formal si el proceso lo requiere.
5. Automatización CI/CD en GitHub Actions.
6. Tests adicionales para bronze, silver y review.
7. Documentación técnica por módulo en `docs/`.
8. Perfiles de ejecución para períodos grandes.
9. Guía de revisión para terceros autorizados.
10. Paquete de instalación reproducible para usuarios internos.

---

## 29. Glosario

| Término                      | Definición                                                                                     |
| ---------------------------- | ---------------------------------------------------------------------------------------------- |
| Diferencias por Compra       | Diferencia entre valorización de retiros en punto de retiro y valorización en punto de compra. |
| Balance valorizado           | Archivo mensual con medidas y valorizaciones asociadas a retiros.                              |
| CMg                          | Costo marginal utilizado para valorización.                                                    |
| Factor de Referenciación     | Factor que reparte un punto de retiro hacia nudos nacionales.                                  |
| Factor de Pérdida            | Factor mensual por sistema utilizado para ajustar energía hacia punto de compra.               |
| Punto de retiro armonización | Punto de retiro utilizado en las tablas de Armonización Tarifaria.                             |
| Nudo nacional                | Nudo resultante de la referenciación para valorización de compra.                              |
| Barra CMg                    | Nomenclatura técnica usada para cruzar con el archivo de costos marginales.                    |
| Suministrador actual         | Empresa generadora vigente informada por la distribuidora para contratos regulados.            |
| Coordinado estandarizado     | Versión formal del suministrador definida mediante diccionario maestro.                        |
| Grupo balance base           | Código derivado de la distribuidora para construir el nexo con el balance.                     |
| Grupo balance override       | Excepción por distribuidora y licitación.                                                      |
| Grupo balance final          | Resultado entre grupo base y override.                                                         |
| Nombre corto balance         | Llave construida para cruzar contratos con `Nombre_Corto` del balance valorizado.              |
| Nombre corto suministrador   | Nombre corto del coordinado suministrador.                                                     |
| raw                          | Capa de archivos fuente intactos.                                                              |
| bronze                       | Capa técnica inicial en Parquet.                                                               |
| silver                       | Capa preparada, cruzable, mapeada y validada.                                                  |
| gold                         | Capa de resultados económicos, vistas analíticas, auditoría y exports.                         |
| reports                      | Capa de presentación formal de resultados auditados.                                           |
| review                       | Capa de empaquetamiento mensual subible de revisión.                                           |
| publish                      | Carpeta de paquetes de revisión.                                                               |
| warehouse                    | Base analítica mensual DuckDB.                                                                 |
| run_id                       | Identificador único de ejecución.                                                              |
| manifest                     | Archivo JSON con metadata técnica de una ejecución o paquete.                                  |
| audit                        | Esquema o capa de validación técnica y cuadres.                                                |
| meta                         | Esquema DuckDB con metadata de ejecución.                                                      |

---

## Resumen final

Este repositorio implementa una arquitectura de datos por capas para automatizar el cálculo mensual de Diferencias por Compra.

La capa `bronze` transforma insumos mensuales, semestrales y anuales a Parquet con evidencia de ejecución.

La capa `silver` prepara la información de cálculo, aplicando diccionarios, mappings, factores de referenciación, factores de pérdida, CMg de compra y controles de cobertura.

La capa `gold` calcula la base valorizada, aplica prorratas contractuales, genera vistas analíticas, ejecuta auditoría integral y exporta resultados controlados.

La capa `reports` genera reportes formales desde los resultados auditados de `gold`.

La capa `review` genera el paquete mensual subible de revisión: Excel, manifest, checksums y README.

La DuckDB mensual queda como motor interno de cálculo y respaldo técnico. El paquete `publish` queda como artefacto estándar de revisión.

El objetivo final es disponer de una automatización mensual reproducible, auditable, técnicamente defendible y apta para revisión profesional.
