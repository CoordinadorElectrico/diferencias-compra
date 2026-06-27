# Diferencias por Compra

Automatización técnica, reproducible y auditable para procesar insumos, construir la base mensual de cálculo de Diferencias por Compra, ejecutar validaciones, generar resultados económicos y producir paquetes mensuales de revisión para retiros regulados en distribución.

El proyecto implementa una arquitectura por capas sobre Python, Parquet y DuckDB. La DuckDB mensual funciona como motor interno de cálculo, trazabilidad y auditoría. El entregable estándar se genera como paquete mensual controlado en `publish/`, compuesto por Excel de revisión, manifest, checksums SHA-256 y README operativo.

---

## Vista rápida

| Elemento | Descripción |
| --- | --- |
| Motor interno | DuckDB mensual en `warehouse/` |
| Formato técnico interno | Parquet |
| Entregable estándar | Paquete mensual de revisión en `publish/` |
| Comando de publicación | `difcompra construir-paquete-revision` |
| Flujo de datos | `raw → bronze → silver → gold → reports → review` |
| Llave temporal operacional | `Cuarto de Hora` / `cuarto_hora` |
| Calendario operacional | `config/calendars/YYYY.yml` |
| Objetivo | Cálculo reproducible, auditable y apto para revisión profesional |

Flujo mensual recomendado:

```cmd
difcompra inspeccionar-entradas --periodo 202601
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-gold-auditoria --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

---

## Tabla de contenidos

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Estado actual del desarrollo](#2-estado-actual-del-desarrollo)
3. [Arquitectura general](#3-arquitectura-general)
4. [Principios de diseño](#4-principios-de-diseño)
5. [Calendario operacional y cambio horario](#5-calendario-operacional-y-cambio-horario)
6. [Stack técnico](#6-stack-técnico)
7. [Estructura del repositorio](#7-estructura-del-repositorio)
8. [Instalación y preparación del entorno](#8-instalación-y-preparación-del-entorno)
9. [Configuración](#9-configuración)
10. [Diccionarios maestros](#10-diccionarios-maestros)
11. [Capas de datos](#11-capas-de-datos)
12. [Modelo conceptual del cálculo](#12-modelo-conceptual-del-cálculo)
13. [Fórmulas vigentes](#13-fórmulas-vigentes)
14. [Capa bronze](#14-capa-bronze)
15. [Capa silver](#15-capa-silver)
16. [Capa gold](#16-capa-gold)
17. [Capa reports](#17-capa-reports)
18. [Capa review](#18-capa-review)
19. [Objetos DuckDB esperados](#19-objetos-duckdb-esperados)
20. [Comandos CLI](#20-comandos-cli)
21. [Flujo mensual recomendado](#21-flujo-mensual-recomendado)
22. [Outputs esperados](#22-outputs-esperados)
23. [Evidencia de ejecución](#23-evidencia-de-ejecución)
24. [Validaciones principales](#24-validaciones-principales)
25. [Calidad de código y tests](#25-calidad-de-código-y-tests)
26. [Política de versionamiento](#26-política-de-versionamiento)
27. [Flujo Git recomendado](#27-flujo-git-recomendado)
28. [Advertencias operativas](#28-advertencias-operativas)
29. [Roadmap técnico](#29-roadmap-técnico)
30. [Glosario](#30-glosario)

---

## 1. Resumen ejecutivo

Este repositorio automatiza el cálculo mensual de Diferencias por Compra para retiros regulados en distribución, con foco en trazabilidad, auditabilidad, reproducibilidad y control técnico.

El flujo permite:

- leer y validar insumos mensuales, semestrales y anuales;
- transformar datos fuente a formatos técnicos eficientes;
- aplicar diccionarios maestros y reglas controladas;
- construir datos `bronze`, `silver` y `gold`;
- calcular valorización de retiro, valorización de compra y diferencia económica;
- generar una DuckDB mensual como motor interno de cálculo;
- auditar energía, valorización, prorratas, cobertura temporal, cobertura contractual y consistencia de resultados;
- generar vistas, reportes y exports controlados;
- construir un paquete mensual de revisión en `publish/`;
- tratar formalmente meses con cambio horario mediante calendario operacional versionado.

La DuckDB mensual no se publica como entregable estándar. Se conserva como respaldo técnico interno. El paquete mensual de revisión contiene archivos livianos, controlados y verificables.

---

## 2. Estado actual del desarrollo

| Capa | Estado | Descripción |
| --- | --- | --- |
| `raw` | Definida | Conserva insumos fuente intactos. |
| `bronze` | Implementada | Convierte insumos a Parquet, valida estructura inicial, calendario operacional y deja evidencia. |
| `silver` | Implementada | Prepara datos de cálculo: contratos, balance mapeado, base de compra, cobertura y cruce CMg por `cuarto_hora`. |
| `gold` | Implementada | Calcula base valorizada, vistas analíticas, auditoría integral y exports controlados. |
| `reports` | Implementada | Genera reporte Excel formal desde resultados auditados. |
| `review` | Implementada | Genera paquete mensual subible: Excel de revisión, manifest, checksums y README. |
| `warehouse` | Implementado | Base DuckDB mensual con esquemas `silver`, `gold`, `audit` y `meta`. |
| `tests` | Implementados | Tests para `gold`, `reports`, configuración de calendario y validaciones bronze de cambio horario. |

### 2.1 Estado funcional v0.3.0

La versión v0.3.0 incorpora soporte formal para calendario operacional de cambio horario en Chile.

| Caso | Período | Resultado esperado | Estado |
| --- | --- | --- | --- |
| Mes normal 2026 | `202605` | `2976` cuartos de hora; `HORA` máxima CMg `24` | Validado |
| Retraso de reloj | `202604` | `2884` cuartos de hora; `HORA = 25` permitida por calendario | Validado |
| Adelanto de reloj | `202509` | `2876` cuartos de hora; hora civil omitida permitida por calendario | Validado |
| Regresión histórica 2025 | `202505` a `202512` | Resultados iguales a respaldo histórico; `202509` detecta cambio horario | Validado |

---

## 3. Arquitectura general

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

Cada salida debe poder explicarse desde sus insumos originales o controlados. La automatización registra período, año, mes, semestre, `run_id`, calendario operacional, rutas de entrada, rutas de salida, validaciones, errores críticos, advertencias, objetos DuckDB, manifests, logs, metadata y artefactos publicados.

### 4.2 Separación de responsabilidades

```text
raw:
    Conserva archivos fuente intactos.

config:
    Conserva parámetros, calendarios, diccionarios y mappings versionados.

bronze:
    Convierte insumos a Parquet, valida estructura inicial, valida calendario
    operacional cuando corresponde y agrega trazabilidad.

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
```

### 4.3 No alteración de fuentes

Los archivos ubicados en `data/raw` no deben modificarse manualmente después de incorporarse al proyecto.

Los diccionarios en `config/mappings` y los calendarios operacionales en `config/calendars` son archivos maestros controlados y versionados en Git.

### 4.4 Reproducibilidad

Cada ejecución debe poder repetirse con los mismos insumos, configuración y versión de código, obteniendo los mismos resultados dentro de las tolerancias definidas.

### 4.5 Validación temprana

El proyecto debe detectar errores de estructura, columnas faltantes, duplicados, valores vacíos, problemas de cobertura, problemas de calendario operacional y problemas de consistencia antes de generar resultados económicos o paquetes de revisión.

### 4.6 No recalcular fuera de la capa validada

Las capas `reports` y `review` no recalculan la lógica económica. Presentan o empaquetan resultados desde `gold`.

```text
gold calcula y audita.
reports presenta.
review empaqueta para revisión.
```

### 4.7 Evitar materializaciones masivas innecesarias

La vista `gold.vw_detalle_contrato_15min` puede representar cientos de millones de filas. No debe contarse ni exportarse globalmente salvo que exista un flujo específico y justificado.

### 4.8 Publicación controlada

El paquete de revisión es el artefacto subible estándar. No debe incluir DuckDB interna, raw completo, bronze completo, silver completo, gold completo, logs, runs, scratch, parquets auxiliares ni archivos temporales.

---

## 5. Calendario operacional y cambio horario

### 5.1 Regla central

La llave temporal operacional del proyecto es:

```text
Cuarto de Hora
```

En las capas técnicas se normaliza como:

```text
cuarto_hora
```

Esta llave es la referencia temporal de cálculo y cruce. En particular, el cruce de CMg de compra se realiza por:

```text
periodo + cuarto_hora + nombre_barra_cmg_key
```

No se usa `FECHA`, `HORA`, `MINUTO` ni `Fecha_Medicion` como llave de cálculo.

### 5.2 Campos civiles y operacionales

| Campo | Origen típico | Uso |
| --- | --- | --- |
| `Cuarto de Hora` / `cuarto_hora` | CMg y balance | Llave operacional de cálculo |
| `FECHA` | CMg | Campo de auditoría |
| `HORA` | CMg | Campo de auditoría y validación de rango según calendario |
| `MINUTO` | CMg | Campo de auditoría y validación de intervalo |
| `INTERVALO` | CMg | Campo de auditoría y validación de intervalo |
| `Fecha_Medicion` | Balance valorizado | Campo de auditoría; no es llave operacional |

### 5.3 Configuración del calendario

El calendario operacional se define por año en:

```text
config/calendars/YYYY.yml
```

Ejemplos:

```text
config/calendars/2025.yml
config/calendars/2026.yml
```

Cada período resuelto por `load_project_config(periodo)` incorpora `calendar` y `calendar_period`.

`calendar_period` contiene:

```text
periodo
anio
mes
zona_horaria
tipo_mes
tipo_evento
cuartos_base_sin_cambio_horario
ajuste_cuartos_hora
cuartos_hora_esperados
llave_temporal_operacional
validacion_cmg
validacion_balance
```

### 5.4 Mes normal

En un mes sin cambio horario:

```text
cuartos_hora_esperados = días_del_mes × 24 × 4
HORA válida CMg = 1..24
HORA = 25 no es válida
Fecha_Medicion duplicada no se espera
hora civil omitida no se espera
```

Ejemplo `202605`:

```text
días del mes: 31
cuartos_base_sin_cambio_horario: 2976
ajuste_cuartos_hora: 0
cuartos_hora_esperados: 2976
tipo_mes: normal
```

### 5.5 Retraso de reloj

En un mes con retraso de reloj, existe una hora operacional adicional.

Ejemplo `202604`:

```text
tipo_mes: mes_con_retraso_reloj_una_hora
tipo_evento: retraso_reloj
cuartos_base_sin_cambio_horario: 2880
ajuste_cuartos_hora: 4
cuartos_hora_esperados: 2884
HORA máxima válida CMg: 25
HORA = 25 válida solo si el calendario del período lo permite
```

En balance valorizado puede observarse repetición de hora civil en `Fecha_Medicion`, asociada a distintos `Cuarto de Hora`. Esta repetición es aceptable solo si el calendario declara retraso de reloj.

### 5.6 Adelanto de reloj

En un mes con adelanto de reloj, existe una hora civil omitida.

Ejemplo `202509`:

```text
tipo_mes: mes_con_adelanto_reloj_una_hora
tipo_evento: adelanto_reloj
cuartos_base_sin_cambio_horario: 2880
ajuste_cuartos_hora: -4
cuartos_hora_esperados: 2876
```

La ausencia de la hora civil saltada es aceptable solo si el calendario del período declara adelanto de reloj.

### 5.7 Regla operativa sobre archivos raw

No se deben corregir manualmente los CSV raw para forzar una grilla civil normal.

```text
No reemplazar HORA = 25 por HORA = 24.
No inventar los cuatro cuartos ausentes en meses con adelanto.
No usar Fecha_Medicion como llave para resolver ambigüedades de cambio horario.
No modificar el CSV raw para satisfacer validaciones rígidas de días × 96.
```

La solución correcta es declarar y versionar el calendario operacional.

### 5.8 Evidencia esperada

Para `202604` debe observarse en logs/manifests:

```text
tipo_mes: mes_con_retraso_reloj_una_hora
ajuste_cuartos_hora: 4
cuartos_hora_esperados: 2884
hora_maxima_valida_cmg: 25
```

Para `202509` debe observarse:

```text
tipo_mes: mes_con_adelanto_reloj_una_hora
ajuste_cuartos_hora: -4
cuartos_hora_esperados: 2876
```

---

## 6. Stack técnico

| Componente | Decisión |
| --- | --- |
| Lenguaje | Python 3.12 |
| CLI | Typer |
| Tablas grandes | Polars |
| Motor analítico | DuckDB |
| Formato técnico interno | Parquet |
| Base analítica mensual | DuckDB |
| Configuración | YAML |
| Calendario operacional | YAML versionado en `config/calendars` |
| Diccionarios maestros | CSV versionados |
| Reportes | Excel `.xlsx` |
| Paquete de revisión | Excel + JSON + TXT + SHA-256 |
| Evidencia | JSON / LOG / CSV |
| Exports | Parquet / CSV / XLSX / JSON |
| Calidad de código | Ruff, pytest, compileall |
| Tipado estático objetivo | mypy |
| Paquete Python | `diferencias_compra` |
| Comando CLI | `difcompra` |

DuckDB se utiliza como motor analítico local para construir una base mensual auditable, consultar Parquet `silver`, persistir resultados `gold`, generar vistas agregadas y almacenar metadata de ejecución.

---

## 7. Estructura del repositorio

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
│  ├─ calendars/
│  │  ├─ 2025.yml
│  │  └─ 2026.yml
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
├─ docs/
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
│     ├─ review/
│     └─ io/
│
└─ tests/
   ├─ bronze/
   ├─ config/
   ├─ gold/
   └─ reports/
```

Los directorios `data/`, `warehouse/`, `runs/`, `reports/` y `publish/` contienen artefactos generados o datos operativos. En general no deben versionarse.

---

## 8. Instalación y preparación del entorno

### 8.1 Crear entorno virtual

```cmd
python -m venv .venv
.venv\Scripts\activate
```

### 8.2 Instalar dependencias

```cmd
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Si el proyecto usa instalación editable:

```cmd
python -m pip install -e .
```

### 8.3 Verificar CLI

```cmd
difcompra --help
```

---

## 9. Configuración

La configuración se divide por alcance temporal.

### 9.1 Configuración base

Archivo:

```text
config/base.yml
```

Contiene parámetros generales del proyecto: proceso, zona horaria, separador CSV, codificación esperada, sistemas válidos, política de signos, tolerancias generales, rutas estándar y parámetros transversales.

### 9.2 Calendario operacional

Archivo ejemplo:

```text
config/calendars/2026.yml
```

Define los períodos normales y períodos con cambio horario: zona horaria, cuartos esperados sin cambio horario, ajuste por cambio horario, cuartos esperados del período, política de validación CMg y política de validación balance.

Esta configuración es obligatoria para tratar correctamente meses con `HORA = 25` o con hora civil omitida.

### 9.3 Configuración mensual

Archivo ejemplo:

```text
config/periods/202601.yml
```

Define los insumos mensuales del período: balance valorizado Norte Distribución, balance valorizado Sur Distribución, costos marginales, factores de pérdida, semestre de factores de referenciación, año de contratos regulados, mappings aplicables y rutas esperadas de salidas.

### 9.4 Configuración semestral

Archivo ejemplo:

```text
config/semesters/2026S1.yml
```

Define insumos asociados al semestre: factores de referenciación, mapping de barra de balance a punto de retiro de armonización, mapping de nudo nacional a barra CMg y salidas bronze semestrales.

### 9.5 Configuración anual

Archivo ejemplo:

```text
config/annual/2026.yml
```

Define archivo anual de contratos regulados, hoja útil, fila de encabezados, fila inicial de datos, diccionarios anuales de contratos y salidas bronze anuales.

---

## 10. Diccionarios maestros

Los diccionarios maestros controlados se almacenan en:

```text
config/mappings/
```

Estos archivos deben versionarse en Git porque representan reglas controladas del proceso.

### 10.1 Diccionario de suministrador actual

```text
config/mappings/annual/2026_suministrador_actual_estandarizado.csv
```

Objetivo: traducir el valor informado por las distribuidoras en el campo `SUMINISTRADOR ACTUAL` hacia un coordinado estandarizado.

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

### 10.2 Diccionario de distribuidora a grupo balance base

```text
config/mappings/annual/2026_distribuidora_grupo_balance_base.csv
```

Objetivo: traducir el campo `DISTRIBUIDORA` del Excel de contratos hacia el código base utilizado para construir el nexo con el campo `Nombre_Corto` del balance valorizado.

### 10.3 Diccionario de override por distribuidora y licitación

```text
config/mappings/annual/2026_distribuidora_licitacion_grupo_balance_override.csv
```

Objetivo: registrar excepciones en las que el grupo de balance no depende solo de la distribuidora, sino también de la licitación.

### 10.4 Mapping barra balance a punto de retiro

```text
config/mappings/2026S1_barra_balance_a_punto_retiro_armo.csv
```

Llave conceptual:

```text
nombre_barra_balance
tension_balance
```

Campo incorporado en `silver`:

```text
punto_retiro_armo
```

### 10.5 Mapping nudo nacional a barra CMg

```text
config/mappings/2026S1_nudo_nacional_a_barra_cmg.csv
```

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

## 11. Capas de datos

### 11.1 `data/raw`

Contiene archivos fuente intactos.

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

### 11.2 `data/bronze`

Primera conversión técnica a Parquet. Valida estructura, columnas, tipos, calendario operacional, cobertura temporal y metadatos de ejecución. No calcula Diferencias por Compra ni publica resultados finales.

### 11.3 `data/silver`

Capa preparada, mapeada, referenciada y validada para cálculo. Aplica diccionarios, construye `nombre_corto_balance`, aplica FR, FP, mapea nudo nacional hacia barra CMg, incorpora CMg de compra y genera controles de cobertura.

### 11.4 `warehouse`

Contiene la base DuckDB mensual usada por `gold`, `reports` y `review`.

```text
warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb
```

La base DuckDB mensual no debe versionarse en Git ni publicarse como entregable estándar.

### 11.5 `data/gold`

Contiene artefactos exportados de la capa `gold`.

```text
data/gold/monthly/2026/202601/exports/
```

### 11.6 `reports`

Contiene el reporte formal interno del período.

```text
reports/monthly/2026/202601/
```

### 11.7 `publish`

Contiene el paquete mensual subible de revisión.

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

## 12. Modelo conceptual del cálculo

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

## 13. Fórmulas vigentes

### 13.1 Silver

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

### 13.2 Gold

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

## 14. Capa bronze

La capa `bronze` incluye builders especializados para diccionarios anuales de contratos, contratos regulados anuales, factores de referenciación semestrales, mappings semestrales, factores de pérdida mensuales, costos marginales mensuales, balance valorizado regulado mensual y orquestador completo de bronze por período.

Comando recomendado:

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

### 14.1 Bronze CMg

Bronze CMg valida:

- encabezado del CSV;
- campos temporales básicos;
- `MINUTO` en `0, 15, 30, 45`;
- `INTERVALO = 15`;
- rango de `HORA` según calendario operacional;
- `HORA = 25` solo si el período declara retraso de reloj;
- correlatividad de `Cuarto de Hora`;
- cantidad esperada de cuartos según calendario;
- duplicados por barra, tensión y `cuarto_hora`;
- cobertura por barra CMg.

### 14.2 Bronze balance valorizado

Bronze balance valida:

- encabezado del CSV;
- parseo de `Cuarto de Hora`;
- parseo de `Fecha_Medicion`;
- correlatividad de `Cuarto de Hora`;
- cantidad esperada de cuartos según calendario;
- repetición de hora civil solo si el calendario declara retraso de reloj;
- ausencia de hora civil solo si el calendario declara adelanto de reloj;
- duplicados por llave técnica operacional.

La llave temporal de balance es `cuarto_hora`. `Fecha_Medicion` se conserva para auditoría, pero no se usa como llave de cálculo.

---

## 15. Capa silver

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

### 15.1 Cruce de CMg de compra

La base de compra cruza CMg usando exclusivamente:

```text
periodo
cuarto_hora
nombre_barra_cmg_key
```

No se usa fecha/hora civil como llave de cálculo. Esta decisión permite que los meses con retraso o adelanto de reloj sean procesados sin ambigüedad temporal.

---

## 16. Capa gold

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

### 16.1 Auditoría gold

La auditoría gold valida existencia de DuckDB mensual, objetos `silver`, `gold`, `audit` y `meta`, columnas obligatorias, consistencia del período, cobertura temporal contra calendario operacional, cobertura contratos-balance, suma de prorratas, ausencia de nulos críticos, fórmulas principales y conservación entre capas.

Comando recomendado:

```cmd
difcompra construir-gold-auditoria --periodo 202601 --overwrite
```

---

## 17. Capa reports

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

## 18. Capa review

La capa `review` construye el paquete mensual subible de revisión.

Módulos:

```text
src/diferencias_compra/review/__init__.py
src/diferencias_compra/review/report.py
src/diferencias_compra/review/package.py
```

### 18.1 Reporte de revisión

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

### 18.2 Paquete mensual de revisión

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

El paquete no incluye la DuckDB interna mensual. La DuckDB interna se mantiene como motor de cálculo, auditoría y respaldo técnico.

---

## 19. Objetos DuckDB esperados

### 19.1 Esquema `silver`

```text
silver.base_compra_grupo_15min
silver.contratos_regulados_prorrata_mensual
silver.cobertura_contratos_balance
```

### 19.2 Esquema `gold`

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

### 19.3 Esquema `audit`

```text
audit.audit_cuadres_gold
audit.audit_resumen_gold
```

### 19.4 Esquema `meta`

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

## 20. Comandos CLI

### 20.1 Ayuda general

```cmd
difcompra --help
```

### 20.2 Inspección de entradas

```cmd
difcompra inspeccionar-entradas --periodo 202601
```

### 20.3 Bronze

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

### 20.4 Silver

```cmd
difcompra construir-silver-periodo --periodo 202601 --overwrite
```

### 20.5 Gold

```cmd
difcompra construir-gold --periodo 202601 --overwrite
```

Opciones útiles:

```cmd
difcompra construir-gold --periodo 202601 --overwrite --sin-exports
difcompra construir-gold --periodo 202601 --overwrite --sin-excel
difcompra construir-gold --periodo 202601 --overwrite --continuar-si-falla
```

### 20.6 Auditoría gold

```cmd
difcompra construir-gold-auditoria --periodo 202601 --overwrite
```

### 20.7 Reports

```cmd
difcompra construir-reportes --periodo 202601 --overwrite
```

### 20.8 Review

```cmd
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

Opciones útiles:

```cmd
difcompra construir-paquete-revision --periodo 202601 --overwrite --quiet
difcompra construir-paquete-revision --periodo 202601 --output-dir publish\monthly\2026\202601 --overwrite
```

---

## 21. Flujo mensual recomendado

### 21.1 Flujo completo desde cero

```cmd
difcompra inspeccionar-entradas --periodo 202601
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-gold-auditoria --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

### 21.2 Flujo desde silver ya disponible

```cmd
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-gold-auditoria --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

### 21.3 Flujo histórico de validación 2025

```cmd
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra inspeccionar-entradas --periodo %p
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-bronze-periodo --periodo %p --overwrite
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-silver-periodo --periodo %p --overwrite
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-gold --periodo %p --overwrite
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-gold-auditoria --periodo %p --overwrite
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-reportes --periodo %p --overwrite
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-paquete-revision --periodo %p --overwrite
```

### 21.4 Flujo de publicación oficial atrasada 2026

La corrida oficial debe ejecutarse desde una versión cerrada, preferentemente desde `main` etiquetado con la versión correspondiente.

```cmd
for %p in (202601 202602 202603 202604 202605) do difcompra inspeccionar-entradas --periodo %p
for %p in (202601 202602 202603 202604 202605) do difcompra construir-bronze-periodo --periodo %p --overwrite
for %p in (202601 202602 202603 202604 202605) do difcompra construir-silver-periodo --periodo %p --overwrite
for %p in (202601 202602 202603 202604 202605) do difcompra construir-gold --periodo %p --overwrite
for %p in (202601 202602 202603 202604 202605) do difcompra construir-gold-auditoria --periodo %p --overwrite
for %p in (202601 202602 202603 202604 202605) do difcompra construir-reportes --periodo %p --overwrite
for %p in (202601 202602 202603 202604 202605) do difcompra construir-paquete-revision --periodo %p --overwrite
```

---

## 22. Outputs esperados

### 22.1 Outputs silver

```text
data/silver/monthly/{anio}/{periodo}/contratos_regulados_prorrata_mensual.parquet
data/silver/monthly/{anio}/{periodo}/balance_regulado_mapeado_15min.parquet
data/silver/monthly/{anio}/{periodo}/base_compra_grupo_15min.parquet
data/silver/monthly/{anio}/{periodo}/cobertura_contratos_balance.parquet
```

### 22.2 DuckDB mensual

```text
warehouse/monthly/{anio}/{periodo}/diferencias_compra_{periodo}.duckdb
```

### 22.3 Exports gold

```text
data/gold/monthly/{anio}/{periodo}/exports/
```

### 22.4 Reports

```text
reports/monthly/{anio}/{periodo}/
```

### 22.5 Review package

```text
publish/monthly/{anio}/{periodo}/reporte_diferencias_compra_{periodo}_revision.xlsx
publish/monthly/{anio}/{periodo}/manifest_revision_{periodo}.json
publish/monthly/{anio}/{periodo}/checksums_sha256_{periodo}.txt
publish/monthly/{anio}/{periodo}/README_revision_{periodo}.txt
```

---

## 23. Evidencia de ejecución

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

Para revisar evidencia de calendario operacional:

```cmd
findstr /S /I /C:"tipo_mes" /C:"ajuste_cuartos_hora" /C:"cuartos_hora_esperados" runs\2026\202604\*.log
findstr /S /I /C:"tipo_mes" /C:"ajuste_cuartos_hora" /C:"cuartos_hora_esperados" runs\2025\202509\*.log
```

---

## 24. Validaciones principales

### 24.1 Bronze

Bronze valida:

- existencia de archivos;
- tamaño de archivos;
- lectura de encabezados;
- columnas obligatorias;
- calendario operacional;
- rangos horarios CMg según período;
- correlatividad de `Cuarto de Hora`;
- cantidad esperada de cuartos de hora;
- duplicados de llave técnica;
- campos obligatorios vacíos;
- valores de año, período o semestre;
- consistencia entre diccionario base y override;
- cantidad de registros procesados.

### 24.2 Silver

Silver valida:

- contratos activos con energía mensual positiva;
- homologación de suministradores;
- cobertura de distribuidoras contra grupo balance base;
- aplicación de overrides;
- construcción de `nombre_corto_balance`;
- suma de prorratas igual a 1 por grupo balance;
- cobertura de barra/tensión contra `punto_retiro_armo`;
- suma de FR igual a 1 por punto de retiro;
- cobertura de factores de pérdida;
- cobertura de nudo nacional contra barra CMg;
- cobertura de CMg de compra;
- cruce CMg por `periodo + cuarto_hora + nombre_barra_cmg_key`;
- cobertura contratos-balance por `nombre_corto_balance`.

### 24.3 Gold

Gold valida:

- existencia de la DuckDB mensual;
- existencia de objetos `silver`, `gold`, `audit` y `meta`;
- columnas obligatorias;
- consistencia del período;
- cobertura temporal contra calendario operacional;
- cobertura contratos-balance;
- suma de prorratas por grupo;
- ausencia de nulos críticos;
- fórmula de `valor_compra_nudo_clp`;
- fórmula de `diferencia_compra_clp`;
- conservación `silver → gold`;
- conservación `gold → contrato`;
- conservación contrato → vistas resumen;
- detección de valores atípicos.

### 24.4 Reports

Reports valida:

- existencia de la DuckDB mensual;
- existencia de objetos requeridos;
- política de no consultar objetos masivos prohibidos;
- existencia del Excel generado;
- existencia del JSON de metadata;
- apertura válida del workbook;
- existencia de hojas esperadas;
- consistencia entre workbook y metadata.

### 24.5 Review

Review valida:

- existencia de DuckDB interna;
- existencia de balance bronze original;
- construcción correcta del Excel de revisión;
- construcción del manifest;
- construcción de checksums SHA-256;
- construcción del README;
- limpieza del paquete;
- ausencia de DuckDB, logs, parquets o basura técnica en `publish`.

---

## 25. Calidad de código y tests

### 25.1 Tests

Ejecutar tests por bloque:

```cmd
python -m pytest tests\config -q
python -m pytest tests\bronze -q
python -m pytest tests\gold -q
python -m pytest tests\reports -q
```

Ejecutar todos los tests:

```cmd
python -m pytest tests -q
```

Resultado de referencia posterior a v0.3.0:

```text
149 passed
```

### 25.2 Compilación

```cmd
python -m compileall src\diferencias_compra
python -m compileall tests
```

### 25.3 Calidad con Ruff

```cmd
ruff check .
ruff format .
```

### 25.4 Validación mínima antes de commit

```cmd
python -m compileall src\diferencias_compra
python -m compileall tests
python -m pytest tests -q
```

### 25.5 Validación funcional de cambio horario

Caso de retraso de reloj:

```cmd
difcompra construir-bronze-periodo --periodo 202604 --overwrite
difcompra construir-silver-periodo --periodo 202604 --overwrite
difcompra construir-gold --periodo 202604 --overwrite
difcompra construir-gold-auditoria --periodo 202604 --overwrite
difcompra construir-reportes --periodo 202604 --overwrite
difcompra construir-paquete-revision --periodo 202604 --overwrite
```

Caso de adelanto de reloj:

```cmd
difcompra construir-bronze-periodo --periodo 202509 --overwrite
difcompra construir-silver-periodo --periodo 202509 --overwrite
difcompra construir-gold --periodo 202509 --overwrite
difcompra construir-gold-auditoria --periodo 202509 --overwrite
difcompra construir-reportes --periodo 202509 --overwrite
difcompra construir-paquete-revision --periodo 202509 --overwrite
```

### 25.6 Validación histórica de review

```cmd
for %p in (202505 202506 202507 202508 202509 202510 202511 202512) do difcompra construir-paquete-revision --periodo %p --overwrite
```

### 25.7 Validación visual del Excel de revisión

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

## 26. Política de versionamiento

### 26.1 No versionar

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

### 26.2 Sí versionar

Sí deben versionarse:

```text
src/
config/
docs/
tests/
README.md
pyproject.toml
requirements.txt
.gitignore
```

Los diccionarios ubicados en `config/mappings/` deben versionarse porque representan reglas controladas del proceso.

Los calendarios ubicados en `config/calendars/` también deben versionarse porque determinan la interpretación operacional de los períodos con cambio horario.

### 26.3 Revisión antes de staging

```cmd
git status --short
```

Detectar archivos generados que no deberían agregarse:

```cmd
git status --short | findstr /I /C:"warehouse" /C:"runs" /C:"reports" /C:"publish" /C:"data\\gold" /C:"data\\silver" /C:"data\\bronze" /C:".duckdb" /C:".parquet" /C:".xlsx" /C:".json" /C:".log"
```

---

## 27. Flujo Git recomendado

### 27.1 Crear rama feature

```cmd
git switch dev
git pull --ff-only origin dev
git switch -c feature/nombre-de-la-fase
```

Para cambio horario:

```cmd
git switch -c feature/dst-calendar-v0.3.0
```

### 27.2 Revisar cambios

```cmd
git status --short
git diff --stat
```

### 27.3 Agregar solo código, documentación y configuración

Ejemplo para v0.3.0:

```cmd
git add config\calendars
git add config\mappings
git add config\periods
git add src\diferencias_compra\config.py
git add src\diferencias_compra\bronze\cmg.py
git add src\diferencias_compra\bronze\balance.py
git add src\diferencias_compra\audit\checks_inputs.py
git add src\diferencias_compra\silver\base_compra.py
git add src\diferencias_compra\gold\auditoria.py
git add tests
git add docs
git add README.md
```

### 27.4 Verificar staging

```cmd
git diff --cached --name-status
```

### 27.5 Commit

Ejemplos:

```cmd
git commit -m "feat: agregar calendario operacional de cambio horario"
git commit -m "feat: validar CMg y balance con calendario operacional"
git commit -m "test: agregar casos de cambio horario"
git commit -m "docs: documentar calendario operacional"
```

### 27.6 Actualizar contra `dev`

```cmd
git fetch origin
git rebase origin/dev
```

Si hubo rebase, volver a validar:

```cmd
python -m compileall src\diferencias_compra
python -m compileall tests
python -m pytest tests -q
```

### 27.7 Push

Si no hubo rebase:

```cmd
git push
```

Si hubo rebase:

```cmd
git push --force-with-lease
```

### 27.8 Pull Request

Crear PR:

```text
base: dev
compare: feature/dst-calendar-v0.3.0
title: feat: soportar calendario operacional de cambio horario
```

Descripción sugerida:

```text
## Resumen

Se agrega soporte formal para calendario operacional de cambio horario en Chile.

Incluye:
- calendario operacional versionado en config/calendars;
- soporte para meses con retraso de reloj (+4 cuartos de hora);
- soporte para meses con adelanto de reloj (-4 cuartos de hora);
- aceptación controlada de HORA = 25 en CMg cuando el período lo permite;
- validación de cobertura mensual por Cuarto de Hora;
- extensión de auditorías bronze, silver y gold;
- tests específicos de calendario operacional.

## Caso que motiva el cambio

Abril 2026 contiene 2884 cuartos de hora por retraso de reloj. El archivo CMg incluye HORA = 25 para el bloque adicional, lo que es correcto para la fuente, pero era rechazado por validaciones rígidas de HORA 1..24.

## Validaciones ejecutadas

- python -m compileall src\diferencias_compra
- python -m compileall tests
- python -m pytest tests -q
- difcompra construir-bronze-periodo --periodo 202604 --overwrite
- difcompra construir-silver-periodo --periodo 202604 --overwrite
- difcompra construir-gold --periodo 202604 --overwrite
- difcompra construir-gold-auditoria --periodo 202604 --overwrite
- difcompra construir-reportes --periodo 202604 --overwrite
- difcompra construir-paquete-revision --periodo 202604 --overwrite
- difcompra construir-bronze-periodo --periodo 202509 --overwrite
- difcompra construir-silver-periodo --periodo 202509 --overwrite
- difcompra construir-gold --periodo 202509 --overwrite
- difcompra construir-gold-auditoria --periodo 202509 --overwrite
- difcompra construir-reportes --periodo 202509 --overwrite
- difcompra construir-paquete-revision --periodo 202509 --overwrite
- regresión histórica 202505-202512 contra Excel respaldado

## Notas

No se versionan artefactos generados de data, warehouse, reports, publish ni runs.
```

### 27.9 Release

Después de mergear a `main`:

```cmd
git switch main
git pull --ff-only origin main
git tag -a v0.3.0 -m "Soporte cambio horario Chile"
git push origin v0.3.0
```

Título de GitHub Release:

```text
v0.3.0 - Soporte cambio horario Chile
```

---

## 28. Advertencias operativas

### 28.1 CMg igual a cero

Indica que existen registros con costo marginal igual a cero. Debe revisarse, pero no necesariamente corresponde a error.

### 28.2 CMg negativo

Indica que existen registros con costo marginal negativo. Debe revisarse técnicamente.

### 28.3 Energía negativa o cero

Puede ocurrir por condiciones operativas reales, microgeneración, PMGD, correcciones o estructuras específicas de balance. Debe revisarse por materialidad, no tratarse automáticamente como error crítico.

### 28.4 Cambio horario

El cambio horario no debe tratarse modificando archivos raw.

Reglas operativas:

```text
Usar config/calendars/YYYY.yml.
Mantener Cuarto de Hora como llave operacional.
Mantener FECHA/HORA/MINUTO y Fecha_Medicion como auditoría.
Aceptar HORA = 25 solo en períodos configurados con retraso de reloj.
Aceptar cuatro cuartos menos solo en períodos configurados con adelanto de reloj.
```

### 28.5 Detalle contractual masivo

La vista `gold.vw_detalle_contrato_15min` puede representar cientos de millones de filas.

Reglas operativas:

```text
No ejecutar SELECT COUNT(*) global sobre gold.vw_detalle_contrato_15min.
No exportar gold.vw_detalle_contrato_15min completa sin flujo específico.
No publicar DuckDB mensual interna como paquete estándar.
Usar vistas agregadas para reportes ordinarios.
Generar extractos específicos bajo demanda si una revisión lo requiere.
```

### 28.6 Review package no reemplaza DuckDB interna

El paquete mensual de revisión no reemplaza la DuckDB interna. La DuckDB interna sigue siendo el respaldo técnico reproducible del proceso.

---

## 29. Roadmap técnico

Mejoras recomendadas:

1. Consolidación histórica en `warehouse`.
2. Generación de extractos controlados bajo demanda.
3. Dashboard ejecutivo HTML o aplicación web interna.
4. Exportación PDF formal si el proceso lo requiere.
5. Automatización CI/CD en GitHub Actions.
6. Tests adicionales para silver, gold y review.
7. Documentación técnica por módulo en `docs/`.
8. Perfiles de ejecución para períodos grandes.
9. Guía de revisión para terceros autorizados.
10. Paquete de instalación reproducible para usuarios internos.
11. Validación automatizada de regresión histórica contra paquetes publicados.
12. Reporte comparativo pre/post versión para períodos sensibles.

---

## 30. Glosario

| Término | Definición |
| --- | --- |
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
| Calendario operacional | Configuración versionada que define la cantidad esperada de cuartos de hora y reglas temporales del período. |
| Cambio horario | Evento operacional que puede agregar o quitar cuatro cuartos de hora en un mes. |
| Retraso de reloj | Evento en que se agrega una hora operacional; puede aparecer `HORA = 25` en CMg. |
| Adelanto de reloj | Evento en que se omite una hora civil; el mes puede tener cuatro cuartos de hora menos. |
| Cuarto de Hora | Llave temporal operacional de cálculo. |
| Fecha_Medicion | Campo civil de auditoría del balance; no es llave de cálculo. |
| raw | Capa de archivos fuente intactos. |
| bronze | Capa técnica inicial en Parquet. |
| silver | Capa preparada, cruzable, mapeada y validada. |
| gold | Capa de resultados económicos, vistas analíticas, auditoría y exports. |
| reports | Capa de presentación formal de resultados auditados. |
| review | Capa de empaquetamiento mensual subible de revisión. |
| publish | Carpeta de paquetes de revisión. |
| warehouse | Base analítica mensual DuckDB. |
| run_id | Identificador único de ejecución. |
| manifest | Archivo JSON con metadata técnica de una ejecución o paquete. |
| audit | Esquema o capa de validación técnica y cuadres. |
| meta | Esquema DuckDB con metadata de ejecución. |

---

## Resumen final

Este repositorio implementa una arquitectura de datos por capas para automatizar el cálculo mensual de Diferencias por Compra.

La capa `bronze` transforma insumos mensuales, semestrales y anuales a Parquet con evidencia de ejecución, validando estructura, campos críticos y calendario operacional.

La capa `silver` prepara la información de cálculo, aplicando diccionarios, mappings, factores de referenciación, factores de pérdida, CMg de compra y controles de cobertura.

La capa `gold` calcula la base valorizada, aplica prorratas contractuales, genera vistas analíticas, ejecuta auditoría integral y exporta resultados controlados.

La capa `reports` genera reportes formales desde los resultados auditados de `gold`.

La capa `review` genera el paquete mensual subible de revisión: Excel, manifest, checksums y README.

La DuckDB mensual queda como motor interno de cálculo y respaldo técnico. El paquete `publish` queda como artefacto estándar de revisión.

El calendario operacional permite tratar formalmente meses con cambio horario sin alterar archivos raw y manteniendo `Cuarto de Hora` como llave temporal del cálculo.

El objetivo final es disponer de una automatización mensual reproducible, auditable, técnicamente defendible y apta para revisión profesional.
