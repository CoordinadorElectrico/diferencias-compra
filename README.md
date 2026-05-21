# Diferencias por Compra

Automatización técnica, trazable y auditable para procesar insumos, preparar datos, ejecutar el cálculo mensual de Diferencias por Compra y generar resultados controlados asociados a retiros regulados en distribución.

El proyecto está diseñado como un flujo reproducible por capas, capaz de transformar archivos mensuales, semestrales y anuales en datos controlados, auditables y listos para cálculo económico. La arquitectura permite reconstruir el proceso desde los insumos originales hasta los resultados finales, conservando evidencia técnica de cada ejecución.

---

## 1. Propósito

El propósito de este repositorio es desarrollar una automatización profesional para el cálculo mensual de Diferencias por Compra, manteniendo trazabilidad completa entre:

- archivos fuente;
- configuraciones utilizadas;
- diccionarios maestros;
- transformaciones aplicadas;
- validaciones ejecutadas;
- resultados intermedios;
- resultados económicos finales;
- auditorías de cálculo;
- artefactos exportados;
- evidencia de ejecución.

El proyecto busca reducir trabajo manual, disminuir riesgo operativo, mejorar auditabilidad, permitir reprocesos históricos y dejar una base técnica sólida para calcular nuevos períodos de forma sistemática.

---

## 2. Alcance del proyecto

La automatización considera los siguientes grupos de insumos:

- balance valorizado de distribución;
- costos marginales quinceminutales;
- factores de pérdida mensuales;
- factores de referenciación semestrales;
- contratos regulados anuales;
- diccionarios maestros de suministradores, distribuidoras, barras, nudos y grupos de balance.

El flujo de datos está organizado en capas:

```text
data/raw
    ↓
data/bronze
    ↓
data/silver
    ↓
warehouse/monthly/{anio}/{periodo}/diferencias_compra_{periodo}.duckdb
    ↓
data/gold/monthly/{anio}/{periodo}/exports
```

La evidencia de ejecución se almacena en:

```text
runs/
```

La base analítica mensual se almacena en:

```text
warehouse/monthly/{anio}/{periodo}/
```

---

## 3. Estado actual del desarrollo

Estado actual:

```text
Capa raw:        definida como zona de archivos fuente intactos.
Capa bronze:    implementada y probada.
Capa silver:    implementada y probada para el flujo mensual base.
Capa gold:      implementada y probada para cálculo, vistas, auditoría y exports.
Reportes:       pendiente como capa formal de reporting final.
Warehouse:      implementado como DuckDB mensual de cálculo; consolidación histórica pendiente.
```

La capa `bronze` transforma los insumos originales o controlados a Parquet con validaciones, trazabilidad y evidencia.

La capa `silver` prepara la base mensual necesaria para el cálculo económico, incluyendo contratos prorrateados, balance mapeado a punto de retiro de armonización, base de compra por grupo balance y control de cobertura contratos-balance.

La capa `gold` calcula la base valorizada, construye vistas analíticas, audita conservaciones y exporta resultados controlados. El detalle contractual quinceminutal masivo se mantiene como vista DuckDB, no como tabla ni exportación por defecto.

La siguiente etapa técnica es formalizar la capa de reportes, utilizando los resultados auditados de `gold` como fuente oficial.

---

## 4. Principios de diseño

### 4.1 Trazabilidad

Cada salida técnica debe poder explicarse a partir de sus insumos originales o controlados.

La automatización registra:

- período;
- año;
- mes;
- semestre;
- `run_id`;
- rutas de entrada;
- rutas de salida;
- tamaño de archivos;
- validaciones;
- errores críticos;
- advertencias;
- registros procesados;
- objetos DuckDB creados;
- manifests JSON;
- logs de ejecución;
- reportes auxiliares cuando corresponde.

### 4.2 Separación de responsabilidades

Cada capa tiene una responsabilidad específica.

```text
raw:
    conserva archivos fuente intactos.

config:
    conserva parámetros y diccionarios maestros versionados.

bronze:
    convierte insumos a Parquet, valida estructura y agrega trazabilidad.

silver:
    prepara datos de cálculo, aplica mappings, referenciación, pérdidas,
    CMg de compra y controles de cobertura.

gold:
    calcula valorización de compra, aplica prorratas contractuales,
    genera vistas analíticas, auditorías y exports controlados.

runs:
    conserva evidencia de ejecución.

warehouse:
    conserva la base DuckDB mensual de cálculo y metadatos técnicos.
```

### 4.3 No alteración de fuentes

Los archivos ubicados en `data/raw` no deben modificarse manualmente después de incorporarse al proyecto.

Los diccionarios en `config/mappings` sí son archivos maestros controlados y versionados en Git.

### 4.4 Cálculo reproducible

Cada ejecución debe poder repetirse con los mismos insumos, configuración y versión de código.

### 4.5 Validación temprana

El proyecto debe detectar errores de estructura, columnas faltantes, duplicados, valores vacíos, problemas de cobertura y problemas de consistencia antes de ejecutar cálculos económicos finales.

### 4.6 Evitar materializaciones masivas innecesarias

La capa `gold` evita materializar por defecto el detalle contractual quinceminutal completo, porque puede representar cientos de millones de filas. La estrategia adoptada es:

```text
materializar base gold valorizada por grupo balance
crear vista contractual quinceminutal no materializada
crear vistas agregadas eficientes para resultados oficiales
exportar solo resultados agregados y auditorías
```

---

## 5. Stack técnico

| Componente              | Decisión                         |
| ----------------------- | -------------------------------- |
| Lenguaje                | Python 3.12                      |
| CLI                     | Typer                            |
| Tablas grandes          | Polars                           |
| Motor analítico gold    | DuckDB                           |
| Formato técnico interno | Parquet                          |
| Base analítica mensual  | DuckDB                           |
| Configuración           | YAML                             |
| Diccionarios maestros   | CSV versionados                  |
| Evidencia               | JSON / LOG / CSV                 |
| Exports                 | Parquet / CSV / XLSX / JSON      |
| Calidad de código       | Ruff, mypy, pytest               |
| Paquete Python          | `diferencias_compra`             |
| Comando CLI             | `difcompra`                      |

DuckDB se utiliza como motor analítico de la capa `gold` para construir una base mensual auditable, consultar Parquet silver mediante vistas, persistir resultados de cálculo, generar vistas agregadas y almacenar metadata de ejecución.

---

## 6. Estructura principal del repositorio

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
│     └─ monthly/
│        └─ 2026/
│           └─ 202601/
│              └─ exports/
│
├─ runs/
│
├─ warehouse/
│  └─ monthly/
│     └─ 2026/
│        └─ 202601/
│           └─ diferencias_compra_202601.duckdb
│
├─ src/
│  └─ diferencias_compra/
│     ├─ cli.py
│     ├─ config.py
│     ├─ audit/
│     │  └─ checks_inputs.py
│     ├─ bronze/
│     │  ├─ balance.py
│     │  ├─ builder.py
│     │  ├─ cmg.py
│     │  ├─ contract_mappings.py
│     │  ├─ contratos.py
│     │  ├─ factores_perdida.py
│     │  ├─ factores_referenciacion.py
│     │  └─ mappings.py
│     ├─ silver/
│     │  ├─ __init__.py
│     │  ├─ balance_mapeado.py
│     │  ├─ base_compra.py
│     │  ├─ builder.py
│     │  ├─ cobertura_contratos_balance.py
│     │  └─ contratos.py
│     ├─ gold/
│     │  ├─ __init__.py
│     │  ├─ database.py
│     │  ├─ detalle_calculo.py
│     │  ├─ views.py
│     │  ├─ auditoria.py
│     │  ├─ exports.py
│     │  └─ builder.py
│     └─ io/
│        ├─ hashing.py
│        └─ paths.py
│
└─ tests/
```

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
- tolerancias generales.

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
- mappings aplicables.

### 7.3 Configuración semestral

Archivo ejemplo:

```text
config/semesters/2026S1.yml
```

Define insumos y salidas asociadas al semestre:

- archivo de factores de referenciación;
- mapping de barra de balance a punto de retiro;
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

Estos archivos sí deben versionarse en Git, porque representan reglas controladas del proceso.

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

En silver, estos campos se renombran para evitar ambigüedad:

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

Campo incorporado en silver:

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

Campos incorporados en silver:

```text
nombre_barra_compra
tension_compra
nombre_barra_cmg
```

---

## 9. Sobre la normalización técnica

El proyecto distingue entre:

```text
valor original
valor estandarizado
valor normalizado técnico
```

El valor original se conserva para auditoría.

El valor estandarizado corresponde al valor maestro definido por el proceso.

El valor normalizado técnico se usa para validaciones y cruces internos.

Ejemplo:

```text
nombre_corto      = valor controlado escrito en el CSV maestro
nombre_corto_norm = versión técnica auxiliar para validaciones
```

La normalización técnica puede aplicar:

- recorte de espacios extremos;
- homologación de espacios internos;
- transformación a mayúsculas;
- reemplazo de espacios por guion bajo en campos tipo código.

Esta normalización no debe entenderse como reemplazo del valor autorizado. En reportes y salidas de negocio se debe usar el campo definido como estandarizado, no necesariamente el campo técnico `*_norm`.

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

Contiene la primera conversión técnica a Parquet.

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

### 10.3 `data/silver`

Contiene datos preparados, mapeados, referenciados y validados para cálculo.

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

### 10.4 `warehouse`

Contiene la base DuckDB mensual usada por la capa `gold`.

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
    metadata de ejecución
```

La base DuckDB mensual no debe versionarse en Git.

### 10.5 `data/gold`

Contiene artefactos exportados de la capa `gold`.

Ejemplo:

```text
data/gold/monthly/2026/202601/exports/
```

Gold exporta resultados agregados y auditorías. No exporta por defecto el detalle contractual quinceminutal masivo.

---

## 11. Insumos principales

### 11.1 Balance valorizado de distribución

Archivos esperados:

```text
Medidas_Valorizadas_15min_Norte Distribución.csv
Medidas_Valorizadas_15min_Sur Distribución.csv
```

Columnas relevantes:

```text
nombre_barra
tension
clave
Cuarto de Hora
Fecha_Medicion
descripcion
medida_3
Nombre_Corto
tipo
CMg[CLP/KWh]
valorizado_CLP
```

En bronze se filtran retiros regulados usando:

```text
tipo == "R"
```

Salida bronze esperada:

```text
data/bronze/monthly/2026/202601/balance_valorizado_regulado_15min.parquet
```

### 11.2 Costos marginales

Archivo esperado:

```text
cmgYYMM_15min_formateado.csv
```

Ejemplo:

```text
cmg2601_15min_formateado.csv
```

Columnas relevantes:

```text
nombre_barra
tension
Cuarto de Hora
FECHA
HORA
MINUTO
CMg[CLP/KWh]
nombre_barra_cmg
```

Salida bronze esperada:

```text
data/bronze/monthly/2026/202601/cmg_15min.parquet
```

### 11.3 Factores de pérdida

Insumo mensual.

Salida bronze esperada:

```text
data/bronze/monthly/2026/202601/factores_perdida_energia.parquet
```

### 11.4 Factores de referenciación

Insumo semestral proveniente del proceso de Armonización Tarifaria.

Hojas esperadas:

```text
FR_SistemaA
FR_SistemaB
FR_SistemaC
FR_SistemaD
FR_SistemaE
FR_SistemaF
```

Salida bronze esperada:

```text
data/bronze/semestral/2026S1/factores_referenciacion_long.parquet
```

### 11.5 Contratos regulados

Insumo anual:

```text
data/raw/annual/2026/contratos_regulados/Montos-Contratados-y-Facturados-2026.xlsx
```

Hoja útil:

```text
Contabilizacion Energia
```

Salida bronze esperada:

```text
data/bronze/annual/2026/contratos_regulados_raw.parquet
```

---

## 12. Capa bronze implementada

La capa bronze incluye builders especializados para:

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

---

## 13. Capa silver implementada

La capa silver prepara la información mensual para el cálculo económico posterior.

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

Regla conceptual:

```text
grupo_balance_final =
    grupo_balance_override si existe coincidencia por distribuidora + licitación
    grupo_balance_base si no existe override

nombre_corto_balance =
    "SUM_" + grupo_balance_final + "_" + bloque2
```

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
- renombrar campos para separar claramente barra de retiro y barra de compra;
- normalizar signo de energía y valorización de retiro;
- conservar trazabilidad del balance y del mapping.

Campos derivados:

```text
energia_retiro_kwh = -1 * medida_3_raw
valor_retiro_clp   = -1 * valorizado_clp_raw
```

Nomenclatura relevante:

```text
nombre_barra_retiro
tension_retiro
punto_retiro_armo
nombre_corto_balance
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

Fórmulas silver:

```text
energia_retiro_ref_kwh =
    energia_retiro_kwh * factor_referenciacion

valor_retiro_ref_clp =
    valor_retiro_clp * factor_referenciacion

energia_compra_nudo_kwh =
    energia_retiro_ref_kwh * factor_perdida_energia
```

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

Resultado esperado antes de pasar a gold:

```text
todos los grupos relevantes en estado ok
sin errores críticos
```

### 13.5 Orquestador silver

Builder:

```text
src/diferencias_compra/silver/builder.py
```

Comando:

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

## 14. Capa gold implementada

La capa `gold` calcula resultados económicos, construye vistas analíticas, ejecuta auditoría integral y exporta resultados controlados.

### 14.1 Módulos gold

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

- materializar la tabla eficiente `gold.fact_base_compra_valorizada_15min`;
- calcular `valor_compra_nudo_clp` antes de aplicar contratos;
- crear la vista no materializada `gold.vw_detalle_contrato_15min`;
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

- auditar objetos silver, gold, audit y meta;
- validar consistencia de período;
- validar cobertura contratos-balance;
- validar suma de prorratas;
- validar fórmulas principales;
- validar conservación silver → gold;
- validar conservación gold → contrato;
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

---

## 15. Objetos DuckDB esperados en gold

La base mensual DuckDB debe contener, como mínimo:

```text
silver.base_compra_grupo_15min
silver.contratos_regulados_prorrata_mensual
silver.cobertura_contratos_balance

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

meta.run_info
meta.input_files
meta.gold_detail_runs
meta.gold_view_runs
meta.gold_export_runs
meta.gold_pipeline_runs
```

La vista `gold.vw_detalle_contrato_15min` existe para trazabilidad y consultas filtradas. No debe usarse rutinariamente con `COUNT(*)` global ni exportarse completa sin un flujo específico.

---

## 16. Comandos disponibles

### 16.1 Ver ayuda general

```cmd
difcompra --help
```

### 16.2 Inspeccionar entradas

```cmd
difcompra inspeccionar-entradas --periodo 202601
```

### 16.3 Construir bronze de diccionarios anuales de contratos

```cmd
difcompra construir-bronze-contract-mappings --anio 2026 --overwrite
```

### 16.4 Construir bronze de contratos regulados

```cmd
difcompra construir-bronze-contratos --anio 2026 --overwrite
```

### 16.5 Construir bronze de factores de referenciación

```cmd
difcompra construir-bronze-fr --semestre 2026S1 --overwrite
```

### 16.6 Construir bronze de mappings semestrales

```cmd
difcompra construir-bronze-mappings --semestre 2026S1 --overwrite
```

### 16.7 Construir bronze de factores de pérdida

```cmd
difcompra construir-bronze-fp --periodo 202601 --overwrite
```

### 16.8 Construir bronze de costos marginales

```cmd
difcompra construir-bronze-cmg --periodo 202601 --overwrite
```

### 16.9 Construir bronze de balance valorizado

```cmd
difcompra construir-bronze-balance --periodo 202601 --overwrite
```

### 16.10 Ejecutar orquestador bronze completo

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

### 16.11 Construir silver de contratos

```cmd
difcompra construir-silver-contratos --periodo 202601 --overwrite
```

### 16.12 Construir silver de balance mapeado

```cmd
difcompra construir-silver-balance --periodo 202601 --overwrite
```

### 16.13 Construir silver de base de compra

```cmd
difcompra construir-silver-base-compra --periodo 202601 --overwrite
```

### 16.14 Construir silver de cobertura contratos-balance

```cmd
difcompra construir-silver-cobertura --periodo 202601 --overwrite
```

### 16.15 Ejecutar orquestador silver completo

```cmd
difcompra construir-silver-periodo --periodo 202601 --overwrite
```

### 16.16 Construir gold database

```cmd
difcompra construir-gold-database --periodo 202601 --overwrite
```

### 16.17 Construir gold detalle/base valorizada

```cmd
difcompra construir-gold-detalle --periodo 202601 --overwrite
```

### 16.18 Construir gold views

```cmd
difcompra construir-gold-views --periodo 202601 --overwrite
```

### 16.19 Ejecutar auditoría gold

```cmd
difcompra construir-gold-auditoria --periodo 202601 --overwrite
```

### 16.20 Exportar gold

```cmd
difcompra construir-gold-exports --periodo 202601 --overwrite
```

Opciones útiles:

```cmd
difcompra construir-gold-exports --periodo 202601 --overwrite --sin-excel
difcompra construir-gold-exports --periodo 202601 --overwrite --sin-csv
difcompra construir-gold-exports --periodo 202601 --overwrite --sin-parquet
```

### 16.21 Ejecutar orquestador gold completo

```cmd
difcompra construir-gold --periodo 202601 --overwrite
```

Opciones útiles:

```cmd
difcompra construir-gold --periodo 202601 --overwrite --sin-exports
difcompra construir-gold --periodo 202601 --overwrite --sin-excel
difcompra construir-gold --periodo 202601 --overwrite --continuar-si-falla
```

### 16.22 Ejecutar flujo completo disponible hasta gold

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
```

---

## 17. Outputs esperados

### 17.1 Outputs silver esperados para 202601

```text
data/silver/monthly/2026/202601/contratos_regulados_prorrata_mensual.parquet
data/silver/monthly/2026/202601/balance_regulado_mapeado_15min.parquet
data/silver/monthly/2026/202601/base_compra_grupo_15min.parquet
data/silver/monthly/2026/202601/cobertura_contratos_balance.parquet
```

### 17.2 Outputs gold esperados para 202601

Base DuckDB mensual:

```text
warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb
```

Exports controlados:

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

---

## 18. Evidencia de ejecución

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
```

Ejemplos de reportes auxiliares de cobertura:

```text
runs/2026/202601/run_YYYYMMDD_HHMMSS/reports/cobertura_contratos_balance_202601.csv
runs/2026/202601/run_YYYYMMDD_HHMMSS/reports/cobertura_solo_contratos_202601.csv
runs/2026/202601/run_YYYYMMDD_HHMMSS/reports/cobertura_solo_base_compra_202601.csv
```

---

## 19. Hash SHA-256

El hash SHA-256 permite registrar una huella digital de un archivo fuente.

Sirve para demostrar que un archivo utilizado en una ejecución no cambió posteriormente.

Uso recomendado:

```text
Desarrollo normal:
    no usar hash.

Cierre oficial o corrida de evidencia:
    usar hash una vez.
```

Ejemplo:

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite --hash-archivos
```

En archivos de varios GB, calcular hash puede demorar más.

---

## 20. Política de signos

Bronze conserva los valores originales:

```text
medida_3_raw
valorizado_clp_raw
```

Silver construye campos con convención positiva para retiro:

```text
energia_retiro_kwh = -1 * medida_3_raw
valor_retiro_clp   = -1 * valorizado_clp_raw
```

Esta decisión permite conservar trazabilidad del dato original y, al mismo tiempo, trabajar con una convención más clara para cálculo económico posterior.

---

## 21. Modelo conceptual del cálculo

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
```

Gold materializa la base valorizada por grupo balance y construye resultados agregados por contrato y dimensiones relevantes.

---

## 22. Fórmulas vigentes por capa

### 22.1 Silver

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

### 22.2 Gold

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

## 23. Validaciones principales

### 23.1 Validaciones bronze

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

### 23.2 Validaciones silver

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

### 23.3 Validaciones gold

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
- conservación silver → gold base;
- conservación gold base → resultado por contrato;
- conservación resultado por contrato → vistas resumen;
- detección de valores atípicos;
- registro de auditoría en `audit.audit_cuadres_gold` y `audit.audit_resumen_gold`.

Errores críticos detienen la ejecución.

Advertencias no detienen la ejecución, pero deben revisarse.

---

## 24. Advertencias frecuentes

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

Regla operativa:

```text
No ejecutar SELECT COUNT(*) global sobre gold.vw_detalle_contrato_15min.
No exportar la vista completa sin un flujo específico y filtrado.
```

---

## 25. Archivos que no deben versionarse

No deben subirse a Git:

```text
data/raw/
data/bronze/
data/silver/
data/gold/
runs/
warehouse/
scratch/
*.parquet
*.duckdb
*.duckdb.wal
*.log
archivos CSV grandes
archivos Excel fuente
```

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

Los diccionarios ubicados en `config/mappings/` sí deben versionarse.

---

## 26. Instalación

Crear entorno virtual:

```cmd
python -m venv .venv
```

Activar entorno en Windows:

```cmd
.venv\Scripts\activate.bat
```

Instalar dependencias:

```cmd
python -m pip install -r requirements.txt
```

Verificar CLI:

```cmd
difcompra --help
```

---

## 27. Validación rápida de outputs

### 27.1 Verificar salidas silver

```cmd
python -c "from pathlib import Path; files=[r'data\silver\monthly\2026\202601\contratos_regulados_prorrata_mensual.parquet', r'data\silver\monthly\2026\202601\balance_regulado_mapeado_15min.parquet', r'data\silver\monthly\2026\202601\base_compra_grupo_15min.parquet', r'data\silver\monthly\2026\202601\cobertura_contratos_balance.parquet']; [print(('OK' if Path(f).exists() else 'MISSING'), f) for f in files]"
```

### 27.2 Verificar filas principales silver

```cmd
python -c "import polars as pl; files=[r'data\silver\monthly\2026\202601\contratos_regulados_prorrata_mensual.parquet', r'data\silver\monthly\2026\202601\balance_regulado_mapeado_15min.parquet', r'data\silver\monthly\2026\202601\base_compra_grupo_15min.parquet', r'data\silver\monthly\2026\202601\cobertura_contratos_balance.parquet']; [print(f, pl.scan_parquet(f).select(pl.len().alias('filas')).collect().item(), 'filas') for f in files]"
```

### 27.3 Verificar cobertura contratos-balance

```cmd
python -c "import polars as pl; p=r'data\silver\monthly\2026\202601\cobertura_contratos_balance.parquet'; df=pl.read_parquet(p); print(df.group_by('estado_cobertura').agg(pl.len().alias('grupos')).sort('estado_cobertura'))"
```

### 27.4 Verificar objetos DuckDB gold

```cmd
python -c "import duckdb; con=duckdb.connect(r'warehouse\monthly\2026\202601\diferencias_compra_202601.duckdb'); print(con.execute(\"SELECT table_schema, table_name, table_type FROM information_schema.tables WHERE table_schema IN ('silver','gold','audit','meta') ORDER BY table_schema, table_name\").fetchall()); con.close()"
```

### 27.5 Verificar último estado del pipeline gold

```cmd
python -c "import duckdb; con=duckdb.connect(r'warehouse\monthly\2026\202601\diferencias_compra_202601.duckdb'); print(con.execute('SELECT run_id, periodo, status, stages_count, failed_stages, skipped_stages, critical_errors, warnings, elapsed_seconds FROM meta.gold_pipeline_runs ORDER BY created_at DESC LIMIT 1').fetchall()); con.close()"
```

### 27.6 Verificar auditoría gold

```cmd
python -c "import duckdb; con=duckdb.connect(r'warehouse\monthly\2026\202601\diferencias_compra_202601.duckdb'); print(con.execute('SELECT status, critical_errors, warnings, ok_checks, total_checks FROM audit.audit_resumen_gold ORDER BY created_at DESC LIMIT 1').fetchall()); con.close()"
```

### 27.7 Verificar resumen económico gold

```cmd
python -c "import duckdb; con=duckdb.connect(r'warehouse\monthly\2026\202601\diferencias_compra_202601.duckdb'); print(con.execute('SELECT COUNT(*) AS filas, SUM(valor_retiro_contrato_clp) AS retiro, SUM(valor_compra_contrato_clp) AS compra, SUM(diferencia_compra_clp) AS diferencia FROM gold.vw_resultado_por_contrato').fetchall()); con.close()"
```

### 27.8 Verificar exports gold

```cmd
dir data\gold\monthly\2026\202601\exports
```

---

## 28. Calidad de código

Comandos recomendados:

```cmd
ruff check .
ruff format .
mypy src
pytest
```

Antes de cerrar una fase, revisar:

```cmd
git status --short
git diff --cached --name-status
```

Para evitar agregar datos accidentalmente:

```cmd
git status --short | findstr /I "warehouse runs data\\gold data\\silver data\\bronze .duckdb .parquet .csv .xlsx"
```

---

## 29. Flujo Git recomendado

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

Agregar solo código, configuración y documentación:

```cmd
git add src
git add config
git add README.md
```

Verificar staging:

```cmd
git diff --cached --name-status
```

Commit:

```cmd
git commit -m "feat: describe el cambio realizado"
```

Push:

```cmd
git push -u origin feature/nombre-de-la-fase
```

Crear Pull Request hacia:

```text
base: dev
compare: feature/nombre-de-la-fase
```

Para la rama de gold:

```text
base: dev
compare: feature/gold-layer
```

Título sugerido:

```text
feat: add gold calculation pipeline
```

---

## 30. Próxima etapa: reporting layer

La siguiente etapa del proyecto es construir una capa formal de reportes a partir de los resultados auditados de `gold`.

Rama sugerida:

```text
feature/reports-layer
```

Objetivo:

Generar reportes finales profesionales, trazables y auditables para revisión técnica, uso interno y eventual presentación a contrapartes.

La capa de reportes deberá consumir principalmente:

```text
warehouse/monthly/{anio}/{periodo}/diferencias_compra_{periodo}.duckdb
gold.vw_resultado_por_contrato
gold.vw_resultado_por_suministrador
gold.vw_resultado_por_distribuidora
gold.vw_resultado_por_grupo_balance
gold.vw_resultado_por_sistema
gold.vw_resultado_por_nudo_nacional
gold.vw_resultado_por_barra_retiro
gold.vw_resultado_por_barra_compra
audit.audit_resumen_gold
audit.audit_cuadres_gold
```

Salidas esperadas conceptualmente:

```text
reports/monthly/{anio}/{periodo}/reporte_diferencias_compra_{periodo}.xlsx
reports/monthly/{anio}/{periodo}/reporte_diferencias_compra_{periodo}.pdf
reports/monthly/{anio}/{periodo}/anexos_auditoria_{periodo}.xlsx
runs/{anio}/{periodo}/{run_id}/manifest/reports_{periodo}.json
runs/{anio}/{periodo}/{run_id}/logs/reports_{periodo}.log
```

La definición exacta del reporte debe mantener consistencia con la capa `gold` y no recalcular resultados fuera del motor validado. Los reportes deben presentar, no redefinir, el cálculo.

---

## 31. Glosario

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
| warehouse | Base analítica mensual DuckDB y futura zona de consolidación histórica. |
| run_id | Identificador único de ejecución. |

---

## 32. Resumen

Este repositorio implementa una arquitectura de datos por capas para automatizar el cálculo de Diferencias por Compra.

La capa `bronze` transforma insumos mensuales, semestrales y anuales a Parquet con evidencia de ejecución.

La capa `silver` prepara la información de cálculo, aplicando diccionarios, mappings, factores de referenciación, factores de pérdida, CMg de compra y controles de cobertura.

La capa `gold` calcula la base valorizada, aplica prorratas contractuales, genera vistas analíticas, ejecuta auditoría integral y exporta resultados controlados.

La próxima etapa es la capa formal de reportes, cuyo objetivo será presentar los resultados auditados de `gold` en formatos profesionales y revisables.

El objetivo final es disponer de una automatización mensual reproducible, auditable y técnicamente defendible.
