# Diferencias por Compra

Automatización técnica, trazable y auditable para procesar insumos, preparar datos y ejecutar el cálculo mensual de Diferencias por Compra asociado a retiros regulados en distribución.

El proyecto está diseñado como un flujo reproducible por capas, capaz de transformar archivos mensuales, semestrales y anuales en datos controlados, auditables y preparados para cálculo. La arquitectura permite reconstruir el proceso desde los insumos originales hasta las futuras salidas finales, conservando evidencia técnica de cada ejecución.

---

## 1. Propósito

El propósito de este repositorio es desarrollar una automatización profesional para el cálculo mensual de Diferencias por Compra, manteniendo trazabilidad completa entre:

- archivos fuente;
- configuraciones utilizadas;
- diccionarios maestros;
- transformaciones aplicadas;
- validaciones ejecutadas;
- resultados intermedios;
- resultados finales futuros;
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
data/gold
    ↓
warehouse
```

La evidencia de ejecución se almacena en:

```text
runs/
```

---

## 3. Estado actual del desarrollo

Estado actual:

```text
Capa raw:     definida como zona de archivos fuente intactos.
Capa bronze: implementada y probada.
Capa silver: implementada y probada para el flujo mensual base.
Capa gold:   pendiente.
Reportes:    pendientes.
Warehouse:   pendiente.
```

La capa `bronze` ya transforma los insumos originales o controlados a Parquet con validaciones, trazabilidad y evidencia.

La capa `silver` ya prepara la base mensual necesaria para pasar a cálculo económico, incluyendo contratos prorrateados, balance mapeado a punto de retiro de armonización, base de compra por grupo balance y control de cobertura contratos-balance.

La siguiente etapa técnica es la capa `gold`, donde se aplicará la prorrata contractual sobre la base de compra, se valorizará la compra y se calculará la Diferencia por Compra final.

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
    calculará resultados finales, auditorías económicas y agregaciones.

runs:
    conserva evidencia de ejecución.

warehouse:
    consolidará resultados aprobados o históricos.
```

### 4.3 No alteración de fuentes

Los archivos ubicados en `data/raw` no deben modificarse manualmente después de incorporarse al proyecto.

Los diccionarios en `config/mappings` sí son archivos maestros controlados y versionados en Git.

### 4.4 Cálculo reproducible

Cada ejecución debe poder repetirse con los mismos insumos, configuración y versión de código.

### 4.5 Validación temprana

El proyecto debe detectar errores de estructura, columnas faltantes, duplicados, valores vacíos, problemas de cobertura y problemas de consistencia antes de ejecutar cálculos económicos finales.

---

## 5. Stack técnico

| Componente              | Decisión             |
| ----------------------- | -------------------- |
| Lenguaje                | Python 3.12          |
| CLI                     | Typer                |
| Tablas grandes          | Polars               |
| Formato técnico interno | Parquet              |
| Configuración           | YAML                 |
| Diccionarios maestros   | CSV versionados      |
| Evidencia               | JSON / LOG / CSV     |
| Calidad de código       | Ruff, mypy, pytest   |
| Paquete Python          | `diferencias_compra` |
| Comando CLI             | `difcompra`          |

Para la futura capa `gold`, se considera profesionalmente conveniente evaluar DuckDB como motor analítico para agregaciones grandes sobre Parquet, sin necesidad de materializar tablas intermedias excesivamente pesadas.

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
│  │  ├─ monthly/
│  │  ├─ semestral/
│  │  └─ annual/
│  ├─ bronze/
│  ├─ silver/
│  └─ gold/
│
├─ runs/
│
├─ warehouse/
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

### 10.4 `data/gold`

Será la capa de resultados finales.

Gold deberá contener:

- detalle de cálculo, si se decide materializar;
- resultados por contrato;
- resultados por distribuidora;
- resultados por suministrador;
- resultados por sistema;
- resultados por barra de retiro;
- resultados por nudo nacional;
- auditorías de cálculo;
- cuadres finales;
- insumos para reportes.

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

## 14. Comandos disponibles

### 14.1 Ver ayuda general

```cmd
difcompra --help
```

### 14.2 Inspeccionar entradas

```cmd
difcompra inspeccionar-entradas --periodo 202601
```

### 14.3 Construir bronze de diccionarios anuales de contratos

```cmd
difcompra construir-bronze-contract-mappings --anio 2026 --overwrite
```

### 14.4 Construir bronze de contratos regulados

```cmd
difcompra construir-bronze-contratos --anio 2026 --overwrite
```

### 14.5 Construir bronze de factores de referenciación

```cmd
difcompra construir-bronze-fr --semestre 2026S1 --overwrite
```

### 14.6 Construir bronze de mappings semestrales

```cmd
difcompra construir-bronze-mappings --semestre 2026S1 --overwrite
```

### 14.7 Construir bronze de factores de pérdida

```cmd
difcompra construir-bronze-fp --periodo 202601 --overwrite
```

### 14.8 Construir bronze de costos marginales

```cmd
difcompra construir-bronze-cmg --periodo 202601 --overwrite
```

### 14.9 Construir bronze de balance valorizado

```cmd
difcompra construir-bronze-balance --periodo 202601 --overwrite
```

### 14.10 Ejecutar orquestador bronze completo

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

### 14.11 Construir silver de contratos

```cmd
difcompra construir-silver-contratos --periodo 202601 --overwrite
```

### 14.12 Construir silver de balance mapeado

```cmd
difcompra construir-silver-balance --periodo 202601 --overwrite
```

### 14.13 Construir silver de base de compra

```cmd
difcompra construir-silver-base-compra --periodo 202601 --overwrite
```

### 14.14 Construir silver de cobertura contratos-balance

```cmd
difcompra construir-silver-cobertura --periodo 202601 --overwrite
```

### 14.15 Ejecutar orquestador silver completo

```cmd
difcompra construir-silver-periodo --periodo 202601 --overwrite
```

### 14.16 Ejecutar flujo completo disponible hasta silver

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
```

---

## 15. Outputs silver esperados para 202601

```text
data/silver/monthly/2026/202601/contratos_regulados_prorrata_mensual.parquet
data/silver/monthly/2026/202601/balance_regulado_mapeado_15min.parquet
data/silver/monthly/2026/202601/base_compra_grupo_15min.parquet
data/silver/monthly/2026/202601/cobertura_contratos_balance.parquet
```

---

## 16. Evidencia de ejecución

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

Ejemplo de manifest bronze mensual:

```text
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/bronze_period_builder_202601.json
```

Ejemplo de manifest silver mensual:

```text
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/silver_periodo_202601.json
```

Ejemplo de reportes auxiliares de cobertura:

```text
runs/2026/202601/run_YYYYMMDD_HHMMSS/reports/cobertura_contratos_balance_202601.csv
runs/2026/202601/run_YYYYMMDD_HHMMSS/reports/cobertura_solo_contratos_202601.csv
runs/2026/202601/run_YYYYMMDD_HHMMSS/reports/cobertura_solo_base_compra_202601.csv
```

---

## 17. Hash SHA-256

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

## 18. Política de signos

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

## 19. Modelo conceptual del cálculo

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
prorrata contractual por grupo balance
    ↓
valorización de compra por contrato
    ↓
diferencia entre valorización de retiro y valorización de compra
    ↓
resultado por contrato, distribuidora y suministrador
```

Hasta silver, el flujo queda preparado hasta:

```text
base de compra por grupo balance
```

La aplicación de prorrata sobre el detalle y el cálculo económico final corresponden a gold.

---

## 20. Fórmulas vigentes por capa

### 20.1 Silver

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

### 20.2 Gold futura

```text
energia_retiro_contrato_kwh =
    energia_retiro_ref_kwh * prorrata_grupo_balance

valor_retiro_contrato_clp =
    valor_retiro_ref_clp * prorrata_grupo_balance

energia_compra_contrato_kwh =
    energia_compra_nudo_kwh * prorrata_grupo_balance

valor_compra_contrato_clp =
    energia_compra_contrato_kwh * cmg_compra_clp_kwh

diferencia_compra_clp =
    valor_retiro_contrato_clp - valor_compra_contrato_clp
```

---

## 21. Validaciones principales

### 21.1 Validaciones bronze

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

### 21.2 Validaciones silver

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

Errores críticos detienen la ejecución.

Advertencias no detienen la ejecución, pero deben revisarse.

---

## 22. Advertencias frecuentes

### 22.1 CMg igual a cero

Indica que existen registros con costo marginal igual a cero.

Debe revisarse, pero no necesariamente corresponde a error.

### 22.2 CMg negativo

Indica que existen registros con costo marginal negativo.

Debe revisarse técnicamente.

### 22.3 Nombre corto no canónico

Advertencia generada en diccionarios de suministradores cuando el campo `nombre_corto` no viene en formato técnico canónico.

Esta advertencia no altera el valor original. Solo informa que la versión técnica `nombre_corto_norm` difiere del campo original.

### 22.4 Energía de balance igual a cero

En cobertura silver puede aparecer una advertencia por grupos con base de compra y energía referenciada igual a cero.

Debe revisarse, pero no necesariamente implica error si el grupo tiene estructura de balance sin consumo neto efectivo en el período.

---

## 23. Archivos que no deben versionarse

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

## 24. Instalación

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

## 25. Validación rápida de outputs

### 25.1 Verificar salidas silver

```cmd
python -c "from pathlib import Path; files=[r'data\silver\monthly\2026\202601\contratos_regulados_prorrata_mensual.parquet', r'data\silver\monthly\2026\202601\balance_regulado_mapeado_15min.parquet', r'data\silver\monthly\2026\202601\base_compra_grupo_15min.parquet', r'data\silver\monthly\2026\202601\cobertura_contratos_balance.parquet']; [print(('OK' if Path(f).exists() else 'MISSING'), f) for f in files]"
```

### 25.2 Verificar filas principales

```cmd
python -c "import polars as pl; files=[r'data\silver\monthly\2026\202601\contratos_regulados_prorrata_mensual.parquet', r'data\silver\monthly\2026\202601\balance_regulado_mapeado_15min.parquet', r'data\silver\monthly\2026\202601\base_compra_grupo_15min.parquet', r'data\silver\monthly\2026\202601\cobertura_contratos_balance.parquet']; [print(f, pl.scan_parquet(f).select(pl.len().alias('filas')).collect().item(), 'filas') for f in files]"
```

### 25.3 Verificar cobertura contratos-balance

```cmd
python -c "import polars as pl; p=r'data\silver\monthly\2026\202601\cobertura_contratos_balance.parquet'; df=pl.read_parquet(p); print(df.group_by('estado_cobertura').agg(pl.len().alias('grupos')).sort('estado_cobertura'))"
```

---

## 26. Calidad de código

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

---

## 27. Flujo Git recomendado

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

Agregar solo código y configuración:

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

Para la rama actual de silver:

```text
base: dev
compare: feature/silver-layer
```

Título sugerido:

```text
feat: add silver data preparation layer
```

---

## 28. Próxima etapa: gold

La próxima etapa del proyecto es construir la capa `gold`.

Objetivo:

Calcular los resultados económicos finales de Diferencias por Compra a partir de:

```text
data/silver/monthly/{anio}/{periodo}/base_compra_grupo_15min.parquet
data/silver/monthly/{anio}/{periodo}/contratos_regulados_prorrata_mensual.parquet
```

Gold deberá:

- cruzar base de compra con contratos por `nombre_corto_balance`;
- aplicar `prorrata_grupo_balance`;
- calcular energía de retiro por contrato;
- calcular valorización de retiro por contrato;
- calcular energía de compra por contrato;
- calcular valorización de compra por contrato;
- calcular Diferencia por Compra;
- generar agregaciones;
- generar auditorías de conservación;
- preparar insumos para reportes finales.

Salidas gold esperadas conceptualmente:

```text
data/gold/monthly/{anio}/{periodo}/resultados_por_contrato.parquet
data/gold/monthly/{anio}/{periodo}/resultados_por_distribuidora.parquet
data/gold/monthly/{anio}/{periodo}/resultados_por_suministrador.parquet
data/gold/monthly/{anio}/{periodo}/resultados_por_grupo_balance.parquet
data/gold/monthly/{anio}/{periodo}/auditoria_cuadres.parquet
```

El detalle 15-minuto por contrato podría generarse como salida opcional si el tamaño lo permite o si se requiere evidencia específica.

---

## 29. Glosario

| Término                  | Definición                                                                                     |
| ------------------------ | ---------------------------------------------------------------------------------------------- |
| Diferencias por Compra   | Diferencia entre valorización de retiros en punto de retiro y valorización en punto de compra. |
| Balance valorizado       | Archivo mensual con medidas y valorizaciones asociadas a retiros.                              |
| CMg                      | Costo marginal utilizado para valorización.                                                    |
| Factor de Referenciación | Factor que reparte un punto de retiro hacia nudos nacionales.                                  |
| Factor de Pérdida        | Factor mensual por sistema utilizado para ajustar energía hacia punto de compra.               |
| Punto de retiro armonización | Punto de retiro utilizado en las tablas de Armonización Tarifaria.                         |
| Nudo nacional            | Nudo resultante de la referenciación para valorización de compra.                              |
| Barra CMg                | Nomenclatura técnica usada para cruzar con el archivo de costos marginales.                    |
| Suministrador actual     | Empresa generadora vigente informada por la distribuidora para contratos regulados.            |
| Coordinado estandarizado | Versión formal del suministrador definida mediante diccionario maestro.                        |
| Grupo balance base       | Código derivado de la distribuidora para construir el nexo con el balance.                     |
| Grupo balance override   | Excepción por distribuidora y licitación.                                                      |
| Grupo balance final      | Resultado entre grupo base y override.                                                         |
| Nombre corto balance     | Llave construida para cruzar contratos con `Nombre_Corto` del balance valorizado.              |
| Nombre corto suministrador | Nombre corto del coordinado suministrador.                                                   |
| raw                      | Capa de archivos fuente intactos.                                                              |
| bronze                   | Capa técnica inicial en Parquet.                                                               |
| silver                   | Capa preparada, cruzable, mapeada y validada.                                                   |
| gold                     | Capa de resultados finales.                                                                    |
| run_id                   | Identificador único de ejecución.                                                              |

---

## 30. Resumen

Este repositorio implementa una arquitectura de datos por capas para automatizar el cálculo de Diferencias por Compra.

La capa `bronze` transforma insumos mensuales, semestrales y anuales a Parquet con evidencia de ejecución.

La capa `silver` prepara la información de cálculo, aplicando diccionarios, mappings, factores de referenciación, factores de pérdida, CMg de compra y controles de cobertura.

La próxima etapa es `gold`, donde se calcularán las Diferencias por Compra finales, sus agregaciones, auditorías y reportes.

El objetivo final es disponer de una automatización mensual reproducible, auditable y técnicamente defendible.
