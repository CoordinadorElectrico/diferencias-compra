# Automatización del Cálculo de Diferencias por Compra

Documentación técnica, metodológica y operativa para la ejecución mensual, trazable, auditable y reproducible del cálculo de **Diferencias por Compra** asociado a retiros regulados en zonas de distribución.

La presente automatización fue diseñada para respaldar un proceso de cálculo mensual de alto estándar, permitiendo que los resultados puedan ser revisados de manera transparente por equipos internos, empresas coordinadas, instituciones revisoras y otros usuarios técnicos autorizados.

El diseño considera insumos oficiales o autorizados, transformación controlada de datos, validaciones de integridad, cálculo reproducible, reportes ejecutivos, reportes de auditoría y consolidación histórica multimensual.

---

## 1. Propósito

El propósito de esta automatización es estructurar, ejecutar y documentar el cálculo mensual de **Diferencias por Compra** de manera eficiente, profesional, trazable y replicable.

La automatización permite pasar desde un conjunto de archivos mensuales, semestrales y anuales hacia resultados finales consolidados, manteniendo evidencia completa de cada etapa del proceso.

La solución permite:

* Ejecutar el cálculo mensual de Diferencias por Compra.
* Procesar períodos individuales en forma controlada.
* Ejecutar períodos sucesivos de manera sistemática.
* Reprocesar meses históricos cuando corresponda.
* Consolidar resultados mensuales para análisis anual y multianual.
* Mantener trazabilidad completa de archivos, parámetros, versiones, validaciones y resultados.
* Generar reportes ejecutivos y técnicos para revisión.
* Exportar resultados en formatos abiertos y auditables.
* Detectar inconsistencias antes de utilizar o publicar resultados.
* Facilitar la revisión por empresas coordinadas, organismos técnicos, equipos internos u otros interesados autorizados.

---

## 2. Contexto del cálculo

El cálculo de Diferencias por Compra requiere valorizar retiros regulados en dos niveles:

1. **Punto de Retiro**, utilizando la valorización proveniente del balance valorizado mensual.
2. **Punto de Compra**, utilizando factores de referenciación, factores de pérdida y costos marginales en nudos nacionales.

La diferencia entre ambas valorizaciones constituye el resultado económico que debe ser determinado, revisado y reportado bajo criterios consistentes y auditables.

El cálculo se realiza a nivel quinceminutal y posteriormente se agrega por distintas dimensiones relevantes, tales como contrato, distribuidora, suministrador, sistema, barra de retiro, nudo nacional y clave.

---

## 3. Objetivos de calidad

La automatización fue diseñada bajo los siguientes objetivos de calidad:

### 3.1 Trazabilidad

Cada resultado debe poder explicarse desde los archivos originales utilizados en la ejecución.

Para cada corrida se registra:

* Período calculado.
* Identificador único de ejecución.
* Fecha y hora de ejecución.
* Archivos fuente utilizados.
* Hash SHA-256 de cada archivo fuente.
* Tamaño de cada archivo fuente.
* Parámetros de cálculo.
* Versión del código.
* Versión de Python.
* Validaciones ejecutadas.
* Errores críticos.
* Advertencias.
* Resultados generados.

### 3.2 Reproducibilidad

Una ejecución debe poder repetirse con los mismos archivos, parámetros y versión de código, obteniendo los mismos resultados dentro de tolerancias numéricas definidas.

### 3.3 Auditabilidad

La automatización debe permitir responder con claridad preguntas como:

* ¿Qué archivos fueron usados?
* ¿Qué versión de cada archivo fue considerada?
* ¿Qué barras fueron utilizadas?
* ¿Qué barras no tuvieron mapeo?
* ¿Qué factores de referenciación fueron aplicados?
* ¿Qué factores de pérdida fueron usados?
* ¿Qué costos marginales fueron utilizados?
* ¿Qué prorratas contractuales fueron aplicadas?
* ¿La energía fue completamente repartida?
* ¿La valorización fue completamente repartida?
* ¿Qué registros explican las mayores diferencias?
* ¿Qué advertencias deben revisarse antes de publicar resultados?

### 3.4 Separación de etapas

Los archivos oficiales, los datos transformados, los datos validados, los resultados finales y la evidencia de ejecución se almacenan en ubicaciones distintas.

Esta separación permite revisar cada etapa sin confundir fuente, transformación, cálculo y publicación.

### 3.5 Replicabilidad externa

La estructura permite que un tercero autorizado pueda revisar la lógica, los insumos, los resultados intermedios, las validaciones y los reportes sin depender de pasos manuales no documentados.

---

## 4. Decisiones técnicas principales

Las siguientes decisiones forman parte del diseño base de la automatización.

| Componente                          | Decisión adoptada    |
| ----------------------------------- | -------------------- |
| Nombre del repositorio/carpeta raíz | `diferencias-compra` |
| Paquete Python                      | `diferencias_compra` |
| Comando de consola                  | `difcompra`          |
| Lenguaje                            | Python 3.12          |
| Ingesta y transformación eficiente  | Polars               |
| Motor analítico local               | DuckDB               |
| Formato técnico interno             | Parquet              |
| Configuración                       | YAML validado        |
| Reportes tabulares                  | Excel `.xlsx`        |
| Dashboard visual                    | HTML                 |
| Exportaciones técnicas              | CSV y Parquet        |
| Evidencia por ejecución             | Carpeta `runs/`      |
| Consolidado histórico               | Carpeta `warehouse/` |
| Calidad de código                   | Ruff, pytest, mypy   |

La combinación **Python + Polars + DuckDB + Parquet** permite procesar archivos grandes, mantener portabilidad, ejecutar consultas analíticas eficientes y generar resultados reproducibles sin depender obligatoriamente de un servidor de base de datos externo.

---

## 5. Arquitectura general

La arquitectura se basa en una separación por capas:

```text
Archivos oficiales o autorizados
        ↓
data/raw
        ↓
data/bronze
        ↓
data/silver
        ↓
data/gold
        ↓
runs
        ↓
warehouse
```

Resumen conceptual:

| Capa        | Propósito                                                    |
| ----------- | ------------------------------------------------------------ |
| `raw`       | Conserva archivos fuente intactos.                           |
| `bronze`    | Convierte archivos fuente a formato técnico eficiente.       |
| `silver`    | Contiene datos limpios, normalizados, cruzables y validados. |
| `gold`      | Contiene resultados finales y tablas de auditoría.           |
| `runs`      | Conserva evidencia completa de cada ejecución.               |
| `warehouse` | Consolida resultados aprobados para análisis histórico.      |

La unidad mínima de cálculo es el período mensual en formato `YYYYMM`.

Ejemplos:

```text
202601
202602
202603
202604
202605
202606
202607
202608
202609
202610
202611
202612
202701
```

---

## 6. Estructura completa de carpetas

```text
diferencias-compra/
│
├─ README.md
├─ pyproject.toml
├─ uv.lock
├─ requirements.txt
├─ .gitignore
├─ .env.example
│
├─ config/
│  ├─ base.yml
│  ├─ periods/
│  │  ├─ 202601.yml
│  │  ├─ 202602.yml
│  │  ├─ 202603.yml
│  │  ├─ 202604.yml
│  │  ├─ 202605.yml
│  │  ├─ 202606.yml
│  │  ├─ 202607.yml
│  │  ├─ 202608.yml
│  │  ├─ 202609.yml
│  │  ├─ 202610.yml
│  │  ├─ 202611.yml
│  │  ├─ 202612.yml
│  │  └─ 202701.yml
│  │
│  ├─ batches/
│  │  ├─ batch_2026_mensual.yml
│  │  ├─ batch_2026_anual.yml
│  │  ├─ batch_2027_mensual.yml
│  │  └─ batch_historico.yml
│  │
│  ├─ schemas/
│  │  ├─ balance_valorizado.yml
│  │  ├─ cmg.yml
│  │  ├─ factores_referenciacion.yml
│  │  ├─ factores_perdida.yml
│  │  ├─ contratos_regulados.yml
│  │  ├─ mapa_barras_retiro.yml
│  │  └─ mapa_nudos_cmg.yml
│  │
│  └─ mappings/
│     ├─ 2026S1_barra_balance_a_punto_retiro_cne.csv
│     ├─ 2026S1_nudo_nacional_a_barra_cmg.csv
│     ├─ 2026S1_sistemas_zonales.csv
│     ├─ 2026S2_barra_balance_a_punto_retiro_cne.csv
│     ├─ 2026S2_nudo_nacional_a_barra_cmg.csv
│     ├─ 2026S2_sistemas_zonales.csv
│     ├─ 2027S1_barra_balance_a_punto_retiro_cne.csv
│     ├─ 2027S1_nudo_nacional_a_barra_cmg.csv
│     └─ 2027S1_sistemas_zonales.csv
│
├─ data/
│  ├─ raw/
│  │  ├─ monthly/
│  │  │  ├─ 2026/
│  │  │  │  ├─ 202601/
│  │  │  │  │  ├─ balance_valorizado/
│  │  │  │  │  ├─ factores_perdida/
│  │  │  │  │  └─ cmg/
│  │  │  │  ├─ 202602/
│  │  │  │  │  ├─ balance_valorizado/
│  │  │  │  │  ├─ factores_perdida/
│  │  │  │  │  └─ cmg/
│  │  │  │  ├─ 202603/
│  │  │  │  ├─ 202604/
│  │  │  │  ├─ 202605/
│  │  │  │  ├─ 202606/
│  │  │  │  ├─ 202607/
│  │  │  │  ├─ 202608/
│  │  │  │  ├─ 202609/
│  │  │  │  ├─ 202610/
│  │  │  │  ├─ 202611/
│  │  │  │  └─ 202612/
│  │  │  │
│  │  │  └─ 2027/
│  │  │     └─ 202701/
│  │  │        ├─ balance_valorizado/
│  │  │        ├─ factores_perdida/
│  │  │        └─ cmg/
│  │  │
│  │  ├─ semestral/
│  │  │  ├─ 2026S1/
│  │  │  │  └─ factores_referenciacion/
│  │  │  ├─ 2026S2/
│  │  │  │  └─ factores_referenciacion/
│  │  │  └─ 2027S1/
│  │  │     └─ factores_referenciacion/
│  │  │
│  │  ├─ annual/
│  │  │  ├─ 2026/
│  │  │  │  └─ contratos_regulados/
│  │  │  └─ 2027/
│  │  │     └─ contratos_regulados/
│  │  │
│  │  └─ reference/
│  │     └─ diccionarios/
│  │
│  ├─ bronze/
│  │  ├─ monthly/
│  │  ├─ semestral/
│  │  └─ annual/
│  │
│  ├─ silver/
│  │  ├─ monthly/
│  │  ├─ semestral/
│  │  └─ annual/
│  │
│  └─ gold/
│     └─ monthly/
│        ├─ 2026/
│        │  ├─ 202601/
│        │  ├─ 202602/
│        │  ├─ 202603/
│        │  ├─ 202604/
│        │  ├─ 202605/
│        │  ├─ 202606/
│        │  ├─ 202607/
│        │  ├─ 202608/
│        │  ├─ 202609/
│        │  ├─ 202610/
│        │  ├─ 202611/
│        │  └─ 202612/
│        └─ 2027/
│           └─ 202701/
│
├─ runs/
│  ├─ 2026/
│  │  ├─ 202601/
│  │  │  └─ run_YYYYMMDD_HHMMSS/
│  │  │     ├─ db/
│  │  │     ├─ logs/
│  │  │     ├─ manifest/
│  │  │     ├─ reports/
│  │  │     └─ exports/
│  │  ├─ 202602/
│  │  │  └─ run_YYYYMMDD_HHMMSS/
│  │  ├─ 202603/
│  │  │  └─ run_YYYYMMDD_HHMMSS/
│  │  ├─ 202604/
│  │  ├─ 202605/
│  │  ├─ 202606/
│  │  ├─ 202607/
│  │  ├─ 202608/
│  │  ├─ 202609/
│  │  ├─ 202610/
│  │  ├─ 202611/
│  │  └─ 202612/
│  │
│  └─ 2027/
│     └─ 202701/
│        └─ run_YYYYMMDD_HHMMSS/
│
├─ warehouse/
│  ├─ diferencias_compra_historico.duckdb
│  ├─ catalogo_ejecuciones.csv
│  └─ resultados_historicos.parquet
│
├─ src/
│  └─ diferencias_compra/
│     ├─ __init__.py
│     ├─ cli.py
│     ├─ config.py
│     ├─ constants.py
│     ├─ exceptions.py
│     │
│     ├─ io/
│     │  ├─ hashing.py
│     │  ├─ paths.py
│     │  ├─ readers.py
│     │  └─ writers.py
│     │
│     ├─ normalize/
│     │  ├─ balance_valorizado.py
│     │  ├─ factores_referenciacion.py
│     │  ├─ factores_perdida.py
│     │  ├─ cmg.py
│     │  ├─ contratos_regulados.py
│     │  └─ mappings.py
│     │
│     ├─ engine/
│     │  ├─ duckdb_connection.py
│     │  ├─ pipeline.py
│     │  └─ sql/
│     │     ├─ 01_crear_esquemas.sql
│     │     ├─ 02_cargar_silver.sql
│     │     ├─ 03_calcular_retiros_base.sql
│     │     ├─ 04_calcular_punto_compra.sql
│     │     ├─ 05_aplicar_prorratas.sql
│     │     ├─ 06_generar_resultados.sql
│     │     └─ 07_generar_auditorias.sql
│     │
│     ├─ audit/
│     │  ├─ checks_balance.py
│     │  ├─ checks_fr.py
│     │  ├─ checks_fp.py
│     │  ├─ checks_cmg.py
│     │  ├─ checks_contratos.py
│     │  ├─ checks_resultados.py
│     │  └─ summary.py
│     │
│     └─ reports/
│        ├─ excel_ejecutivo.py
│        ├─ excel_auditoria.py
│        ├─ dashboard_html.py
│        └─ manifest.py
│
└─ tests/
   ├─ test_balance_valorizado.py
   ├─ test_factores_referenciacion.py
   ├─ test_factores_perdida.py
   ├─ test_cmg.py
   ├─ test_contratos_regulados.py
   ├─ test_signos.py
   ├─ test_prorratas.py
   └─ test_cuadres.py
```

---

## 7. Descripción detallada de carpetas

### 7.1 `config/`

Contiene la configuración declarativa de la automatización.

Esta carpeta permite ejecutar distintos meses sin modificar código fuente. Las rutas, parámetros, tolerancias, esquemas y diccionarios se administran mediante archivos de configuración.

#### `config/base.yml`

Contiene parámetros generales aplicables a todas las ejecuciones.

Ejemplos:

* Directorios base.
* Zona horaria.
* Política de signos.
* Tolerancias por defecto.
* Configuración de logs.
* Configuración de reportes.
* Parámetros generales de validación.

#### `config/periods/`

Contiene un archivo YAML por cada período mensual.

Ejemplos:

```text
202601.yml
202602.yml
202603.yml
202604.yml
202605.yml
202606.yml
202607.yml
202608.yml
202609.yml
202610.yml
202611.yml
202612.yml
202701.yml
```

Cada archivo mensual indica:

* Período.
* Año.
* Mes.
* Semestre aplicable.
* Rutas de balances valorizados.
* Ruta de factores de pérdida.
* Ruta de costos marginales.
* Año contractual aplicable.
* Diccionarios vigentes.
* Tolerancias particulares, si corresponde.

#### `config/batches/`

Contiene configuraciones para ejecución sistemática de períodos.

Ejemplos:

```text
batch_2026_mensual.yml
batch_2026_anual.yml
batch_2027_mensual.yml
batch_historico.yml
```

Estos archivos permiten ejecutar secuencias mensuales, anuales o históricas de manera ordenada.

#### `config/schemas/`

Contiene la definición esperada de columnas y tipos de datos para cada insumo.

Permite detectar tempranamente cambios de estructura en archivos de entrada.

#### `config/mappings/`

Contiene diccionarios y tablas maestras necesarias para los cruces.

Principales diccionarios:

* Barra del balance a punto de retiro CNE.
* Nudo nacional a barra de costo marginal.
* Sistemas zonales.

---

### 7.2 `data/raw/`

Contiene archivos fuente intactos.

Los archivos ubicados en `raw` representan la fuente original utilizada para el cálculo. No deben ser alterados manualmente una vez incorporados a la carpeta.

Cada archivo raw debe quedar registrado en el manifest de ejecución con:

* Ruta.
* Tamaño.
* Hash SHA-256.
* Tipo de insumo.
* Período, semestre o año asociado.

#### `data/raw/monthly/`

Insumos mensuales.

Incluye, por cada período:

* Balance valorizado Norte Distribución.
* Balance valorizado Sur Distribución.
* Factores de pérdida mensuales.
* Costos marginales mensuales.

#### `data/raw/semestral/`

Insumos semestrales.

Incluye factores de referenciación provenientes de la Armonización Tarifaria.

Ejemplos:

```text
2026S1
2026S2
2027S1
```

#### `data/raw/annual/`

Insumos anuales.

Incluye archivos de contratos regulados y Montos Contratados y Facturados.

Ejemplos:

```text
2026
2027
```

#### `data/raw/reference/`

Contiene insumos de referencia o catálogos auxiliares que no necesariamente tienen periodicidad mensual, semestral o anual.

---

### 7.3 `data/bronze/`

Primera capa técnica procesada.

En `bronze`, los archivos fuente ya fueron leídos y convertidos a un formato más eficiente, normalmente Parquet. La capa mantiene una relación estrecha con el archivo original, pero con estructura técnica más consistente.

Operaciones permitidas en esta capa:

* Lectura controlada de CSV o Excel.
* Selección de columnas necesarias.
* Normalización técnica de nombres de columnas.
* Conversión básica de tipos de datos.
* Inclusión de metadatos de origen.
* Escritura en Parquet.

En esta capa no se ejecuta el cálculo principal de Diferencias por Compra.

---

### 7.4 `data/silver/`

Capa de datos limpios, normalizados, validados y cruzables.

En `silver`, los datos ya están preparados para ser utilizados por el motor de cálculo.

Transformaciones relevantes:

* Filtrado de retiros regulados.
* Normalización de balances valorizados.
* Transformación de factores de referenciación a formato largo.
* Validación de suma de factores de referenciación por punto de retiro.
* Normalización de factores de pérdida.
* Filtrado de CMg a nudos nacionales requeridos.
* Normalización de contratos regulados.
* Cálculo de prorratas por `grupbalance`.
* Validación de diccionarios de barras y nudos.

Ejemplos de tablas silver:

```text
balance_regulado_15m.parquet
cmg_nudos_15m.parquet
factores_perdida.parquet
factores_referenciacion_long.parquet
contratos_regulados_long.parquet
prorratas_contratos.parquet
```

---

### 7.5 `data/gold/`

Capa de resultados finales y auditorías.

En `gold` se guardan las tablas calculadas que alimentan reportes, exportaciones y consolidación histórica.

Ejemplos:

```text
resultados_por_contrato.parquet
resultados_por_sistema.parquet
resultados_por_distribuidora.parquet
resultados_por_suministrador.parquet
resultados_por_barra_retiro.parquet
resultados_por_nudo_compra.parquet
resultados_por_clave.parquet
auditoria_retiros.parquet
cuadres_generales.parquet
```

La capa gold representa el resultado técnico calculado del período.

---

### 7.6 `runs/`

Contiene la evidencia de cada ejecución.

Cada ejecución genera un identificador único denominado `run_id`.

Formato:

```text
run_YYYYMMDD_HHMMSS
```

Ejemplo:

```text
runs/2026/202603/run_20260511_124500/
```

Esta estructura permite recalcular un mismo mes varias veces sin sobrescribir evidencia anterior.

Dentro de cada ejecución:

```text
db/
logs/
manifest/
reports/
exports/
```

#### `runs/.../db/`

Contiene la base DuckDB específica de la ejecución.

Ejemplo:

```text
diferencias_compra_202603_run_20260511_124500.duckdb
```

Esta base es una cápsula técnica del cálculo ejecutado.

#### `runs/.../logs/`

Contiene la bitácora detallada de ejecución.

Debe registrar:

* Inicio y término.
* Archivos leídos.
* Cantidad de filas procesadas.
* Validaciones ejecutadas.
* Errores críticos.
* Advertencias.
* Tiempos de procesamiento.

#### `runs/.../manifest/`

Contiene el manifest JSON de la ejecución.

El manifest es la cédula técnica de la corrida.

#### `runs/.../reports/`

Contiene reportes de lectura humana:

* Excel ejecutivo.
* Excel de auditoría.
* Dashboard HTML.

#### `runs/.../exports/`

Contiene exportaciones abiertas:

* CSV.
* Parquet.

Estas exportaciones permiten revisar resultados sin depender del Excel.

---

### 7.7 `warehouse/`

Contiene el consolidado histórico.

El warehouse no reemplaza las ejecuciones mensuales, sino que consolida resultados aprobados para análisis anual, interanual y multianual.

Elementos principales:

```text
diferencias_compra_historico.duckdb
catalogo_ejecuciones.csv
resultados_historicos.parquet
```

El warehouse permite analizar:

* Evolución mensual de Diferencias por Compra.
* Resultados acumulados por sistema.
* Resultados acumulados por distribuidora.
* Resultados acumulados por suministrador.
* Variaciones por barra de retiro.
* Variaciones por nudo nacional.
* Meses con comportamiento atípico.

---

### 7.8 `src/`

Contiene el código fuente.

La lógica se organiza en módulos especializados:

| Módulo       | Descripción                          |
| ------------ | ------------------------------------ |
| `cli.py`     | Comandos de consola.                 |
| `config.py`  | Carga y validación de configuración. |
| `io/`        | Lectura, escritura, rutas y hashes.  |
| `normalize/` | Normalización de insumos.            |
| `engine/`    | Cálculo principal en DuckDB.         |
| `audit/`     | Validaciones y controles.            |
| `reports/`   | Generación de reportes y manifest.   |

---

### 7.9 `tests/`

Contiene pruebas automatizadas.

Las pruebas mínimas deben cubrir:

* Lectura de balances valorizados.
* Filtro de retiros regulados.
* Transformación de factores de referenciación.
* Validación de suma de factores de referenciación.
* Normalización de factores de pérdida.
* Filtrado de costos marginales.
* Normalización de contratos regulados.
* Cálculo de prorratas.
* Política de signos.
* Cuadres de energía.
* Cuadres de valorización.

---

## 8. Insumos utilizados

### 8.1 Balance valorizado de distribución

Archivos mensuales esperados:

```text
Medidas_Valorizadas_15min_Norte Distribución.csv
Medidas_Valorizadas_15min_Sur Distribución.csv
```

Características:

* Separador: `;`.
* Gran tamaño.
* Datos quinceminutales.
* Contiene medidas y valorización en punto de retiro.

Columnas relevantes:

```text
nombre_barra
tension
clave
Cuarto de Hora
Fecha_Medicion
medida_3
Nombre_Corto
tipo
CMg[CLP/KWh]
valorizado_CLP
```

El campo `tipo` se utiliza para filtrar retiros regulados.

Antes de aplicar el filtro, la automatización debe listar todos los valores detectados en `tipo`, con cantidad de registros por valor.

---

### 8.2 Factores de Referenciación

Insumo semestral asociado al proceso de Armonización Tarifaria.

Hojas esperadas:

```text
FR_SistemaA
FR_SistemaB
FR_SistemaC
FR_SistemaD
FR_SistemaE
FR_SistemaF
```

Estructura esperada:

* `Punto de Retiro`: columna B desde fila 3.
* `Nudo Nacional`: fila 2 desde columna C.
* Factor: intersección entre punto de retiro y nudo nacional.

Salida normalizada:

```text
semestre
sistema
punto_retiro_cne
nudo_nacional
factor_referenciacion
archivo_origen
hoja_origen
celda_origen
```

Reglas:

* Excluir factores iguales a cero.
* Validar suma igual a 1 por punto de retiro.
* Conservar hoja y celda de origen.
* Validar sistema A-F.

---

### 8.3 Factores de pérdida

Insumo mensual.

Estructura normalizada:

```text
periodo
sistema
factor_perdida_energia
archivo_origen
```

Debe existir un factor para cada sistema utilizado en el cálculo.

---

### 8.4 Costos marginales

Archivo mensual esperado:

```text
cmgYYMM_15min_formateado.csv
```

Ejemplo:

```text
cmg2603_15min_formateado.csv
```

Columnas relevantes:

```text
nombre_barra
tension
CMg[CLP/KWh]
Cuarto de Hora
nombre_barra_cmg
```

Llave temporal interna:

```text
periodo + cuarto_hora
```

Llave de barra:

```text
nombre_barra + tension
```

El campo `nombre_barra_cmg` se conserva para auditoría, pero no es la llave principal.

---

### 8.5 Contratos regulados

Insumo anual con información mensual de energía contratada/facturada.

Columnas relevantes:

```text
DISTRIBUIDORA
LICITACION
ADJUDICATARIA
SUMINISTRADOR ACTUAL
TIPO BLOQUE
BLOQUE
CODIGO_CNE
VigenciaInicio
VigenciaFin
Energía Contratada 2026 [MWh]
BLOQUE2
Reconversion
ene-26
feb-26
mar-26
abr-26
may-26
jun-26
jul-26
ago-26
sept-26
oct-26
nov-26
dic-26
Suministrador Actual2
GRUPO
grupbalance
```

Salida normalizada:

```text
periodo
distribuidora
licitacion
adjudicataria
suministrador_actual
suministrador_actual2
tipo_bloque
bloque
codigo_cne
vigencia_inicio
vigencia_fin
energia_contratada_anual_mwh
energia_mensual_mwh
grupo
grupbalance
prorrata_grupbalance
```

Regla de prorrata:

```text
prorrata_grupbalance = energia_mensual_mwh del contrato / suma energia_mensual_mwh del grupbalance
```

La suma de prorratas por `periodo + grupbalance` debe ser igual a 1 dentro de tolerancia.

---

## 9. Diccionarios de cruce

### 9.1 Barra balance a punto retiro CNE

Resuelve el cruce entre el balance valorizado y los factores de referenciación.

Estructura esperada:

```text
semestre
nombre_barra_balance
tension_balance
punto_retiro_cne
sistema
vigente_desde
vigente_hasta
observacion
```

Llave principal:

```text
nombre_barra_balance + tension_balance
```

### 9.2 Nudo nacional a barra CMg

Resuelve el cruce entre nudos nacionales y costos marginales.

Estructura esperada:

```text
semestre
nudo_nacional
nombre_barra_cmg
tension_cmg
barra_cmg_formateada
vigente_desde
vigente_hasta
observacion
```

Llave principal para buscar CMg:

```text
nombre_barra_cmg + tension_cmg
```

---

## 10. Política de signos

La política de signos se define explícitamente para evitar ambigüedad en reportes y auditorías.

Los retiros del balance suelen venir con signo negativo. Para efectos de reporte y cálculo interno, se utiliza energía de retiro positiva.

```text
medida_3_raw = medida_3 original del balance
valorizado_clp_raw = valorizado_CLP original del balance

energia_retiro_kwh = -1 * medida_3_raw
valor_retiro_clp = -1 * valorizado_clp_raw
```

Luego:

```text
energia_compra_kwh = energia_retiro_kwh * factor_referenciacion * factor_perdida

valor_compra_clp = energia_compra_kwh * cmg_compra_clp_kwh

diferencia_compra_clp = valor_retiro_clp - valor_compra_clp

diferencia_unitaria_clp_kwh = diferencia_compra_clp / energia_compra_kwh
```

Los campos originales se conservan para auditoría.

---

## 11. Modelo conceptual del cálculo

### 11.1 Energía y valorización en punto de retiro

Desde el balance valorizado:

```text
energia_retiro_kwh = -1 * medida_3
valor_retiro_clp = -1 * valorizado_CLP
```

### 11.2 Referenciación hacia nudos nacionales

Cada punto de retiro se reparte hacia uno o más nudos nacionales:

```text
energia_referenciada_kwh = energia_retiro_kwh * factor_referenciacion
```

### 11.3 Aplicación de pérdidas

```text
energia_compra_kwh = energia_referenciada_kwh * factor_perdida
```

### 11.4 Valorización en punto de compra

```text
valor_compra_clp = energia_compra_kwh * cmg_compra_clp_kwh
```

### 11.5 Diferencia por Compra

```text
diferencia_compra_clp = valor_retiro_clp - valor_compra_clp
```

### 11.6 Aplicación de prorrata contractual

```text
energia_retiro_contrato_kwh = energia_retiro_kwh * prorrata_grupbalance
valor_retiro_contrato_clp = valor_retiro_clp * prorrata_grupbalance
energia_compra_contrato_kwh = energia_compra_kwh * prorrata_grupbalance
valor_compra_contrato_clp = valor_compra_clp * prorrata_grupbalance
diferencia_contrato_clp = diferencia_compra_clp * prorrata_grupbalance
```

---

## 12. Llaves principales

| Entidad                 | Llave                    |
| ----------------------- | ------------------------ |
| Período mensual         | `periodo`                |
| Intervalo quinceminutal | `periodo + cuarto_hora`  |
| Barra de balance        | `nombre_barra + tension` |
| Punto de retiro CNE     | `punto_retiro_cne`       |
| Sistema                 | `sistema`                |
| Nudo nacional           | `nudo_nacional`          |
| Barra CMg               | `nombre_barra + tension` |
| Prorrata contractual    | `periodo + grupbalance`  |
| Ejecución               | `periodo + run_id`       |

---

## 13. Validaciones críticas

Las validaciones críticas detienen la ejecución.

El cálculo no debe continuar si se detecta alguno de los siguientes casos:

* Archivo requerido inexistente.
* Columna obligatoria inexistente.
* Error de lectura de CSV o Excel.
* Ausencia de registros regulados para el filtro configurado.
* Barras reguladas sin mapeo a punto de retiro CNE.
* Puntos de retiro CNE sin factores de referenciación.
* Suma de factores de referenciación distinta de 1 fuera de tolerancia.
* Sistema utilizado sin factor de pérdida mensual.
* Nudo nacional sin mapeo a barra CMg.
* CMg faltante para `nudo_nacional + cuarto_hora`.
* Duplicados en CMg por `nudo_nacional + cuarto_hora`.
* `Nombre_Corto` sin `grupbalance` contractual.
* Prorrata por `grupbalance` distinta de 1 fuera de tolerancia.
* Descuadre de energía posterior a prorrata.
* Descuadre de valorización posterior a prorrata.

---

## 14. Advertencias

Las advertencias no necesariamente detienen la ejecución, pero deben ser revisadas.

Ejemplos:

* CMg negativo.
* CMg igual a cero.
* Factor de pérdida menor a 1.
* Factor de pérdida extremadamente alto.
* Nueva barra respecto de períodos anteriores.
* Nuevo nudo nacional respecto del semestre anterior.
* Contrato con energía mensual cero.
* `grupbalance` con contratos pero sin retiros.
* Retiros con valorización cero.
* Diferencias unitarias extremas.
* Variaciones relevantes respecto de meses anteriores.

---

## 15. Tolerancias

Tolerancias iniciales recomendadas:

| Control                                                | Tolerancia |
| ------------------------------------------------------ | ---------: |
| Suma de factores de referenciación por punto de retiro |     `1e-8` |
| Suma de prorratas por `grupbalance`                    |     `1e-8` |
| Cuadre de energía                                      | `0.01 kWh` |
| Cuadre de valorización                                 |    `1 CLP` |
| Comparación porcentual auxiliar                        | `0.000001` |

Cualquier modificación de tolerancias debe quedar registrada en configuración y manifest.

---

## 16. Flujo mensual recomendado

Para cada período mensual, el flujo completo es:

```text
1. Inspeccionar entradas
2. Normalizar insumos mensuales
3. Normalizar o reutilizar insumos semestrales
4. Normalizar o reutilizar insumos anuales
5. Ejecutar cálculo
6. Ejecutar auditorías
7. Generar reportes
8. Registrar manifest
9. Exportar resultados
10. Consolidar histórico si la ejecución queda aprobada
```

---

## 17. Comandos de ejecución

### 17.1 Inspeccionar entradas

```bash
difcompra inspeccionar-entradas --periodo 202603
```

### 17.2 Normalizar factores de referenciación

```bash
difcompra normalizar-fr --semestre 2026S1
```

### 17.3 Normalizar factores de pérdida

```bash
difcompra normalizar-fp --periodo 202603
```

### 17.4 Normalizar balance valorizado

```bash
difcompra normalizar-balance --periodo 202603
```

### 17.5 Normalizar costos marginales

```bash
difcompra normalizar-cmg --periodo 202603
```

### 17.6 Normalizar contratos regulados

```bash
difcompra normalizar-contratos --anio 2026
```

### 17.7 Ejecutar cálculo

```bash
difcompra ejecutar-calculo --periodo 202603
```

### 17.8 Auditar resultados

```bash
difcompra auditar --periodo 202603
```

### 17.9 Generar reportes

```bash
difcompra generar-reportes --periodo 202603
```

### 17.10 Ejecutar período completo

```bash
difcompra ejecutar-mes --periodo 202603
```

### 17.11 Ejecutar secuencia de períodos

```bash
difcompra ejecutar-lote --desde 202601 --hasta 202612
```

### 17.12 Consolidar histórico

```bash
difcompra consolidar-historico --desde 202601 --hasta 202612 --solo-aprobados
```

---

## 18. Ejemplo de configuración mensual

Archivo:

```text
config/periods/202603.yml
```

Ejemplo:

```yaml
periodo: "202603"
anio: 2026
mes: 3
semestre: "2026S1"
zona_horaria: "America/Santiago"

inputs:
  balance_valorizado:
    norte: "data/raw/monthly/2026/202603/balance_valorizado/Medidas_Valorizadas_15min_Norte Distribución.csv"
    sur: "data/raw/monthly/2026/202603/balance_valorizado/Medidas_Valorizadas_15min_Sur Distribución.csv"

  factores_perdida:
    archivo: "data/raw/monthly/2026/202603/factores_perdida/factores_perdida_202603.xlsx"

  cmg:
    archivo: "data/raw/monthly/2026/202603/cmg/cmg2603_15min_formateado.csv"

  factores_referenciacion:
    semestre: "2026S1"
    archivo: "data/raw/semestral/2026S1/factores_referenciacion/Tablas Informe 1erSem2026 v.01.xlsx"

  contratos_regulados:
    anio: 2026
    archivo: "data/raw/annual/2026/contratos_regulados/montos_contratados_facturados_2026.xlsx"

mappings:
  barra_balance_a_punto_retiro_cne: "config/mappings/2026S1_barra_balance_a_punto_retiro_cne.csv"
  nudo_nacional_a_barra_cmg: "config/mappings/2026S1_nudo_nacional_a_barra_cmg.csv"

calculo:
  filtro_tipo_regulado:
    - "R"
  politica_signo: "retiro_positivo"
  tolerancia_fr: 0.00000001
  tolerancia_prorrata: 0.00000001
  tolerancia_energia_kwh: 0.01
  tolerancia_valorizacion_clp: 1.0
```

---

## 19. Ejemplo de configuración anual

Archivo:

```text
config/batches/batch_2026_anual.yml
```

Ejemplo:

```yaml
batch_id: "batch_2026_anual"
descripcion: "Ejecución mensual sistemática del año 2026 para Diferencias por Compra"

periodos:
  - "202601"
  - "202602"
  - "202603"
  - "202604"
  - "202605"
  - "202606"
  - "202607"
  - "202608"
  - "202609"
  - "202610"
  - "202611"
  - "202612"

modo:
  detener_si_error_critico: true
  continuar_con_siguiente_periodo: false
  generar_reporte_por_periodo: true
  consolidar_historico_al_final: true

salidas:
  generar_excel_ejecutivo: true
  generar_excel_auditoria: true
  generar_dashboard_html: true
  exportar_csv: true
  exportar_parquet: true
```

Archivo para inicio del año siguiente:

```text
config/batches/batch_2027_mensual.yml
```

Ejemplo:

```yaml
batch_id: "batch_2027_mensual"
descripcion: "Ejecución mensual de períodos disponibles del año 2027"

periodos:
  - "202701"

modo:
  detener_si_error_critico: true
  continuar_con_siguiente_periodo: false
  generar_reporte_por_periodo: true
  consolidar_historico_al_final: true
```

---

## 20. Reportes generados

### 20.1 Reporte ejecutivo

Archivo esperado:

```text
DiferenciasCompra_202603_reporte_ejecutivo.xlsx
```

Hojas sugeridas:

```text
Portada
Resumen Ejecutivo
Resultados por Contrato
Resultados por Sistema
Resultados por Distribuidora
Resultados por Suministrador
Gráficos
Conclusiones de Auditoría
```

Este reporte está orientado a revisión general de resultados.

### 20.2 Reporte de auditoría

Archivo esperado:

```text
DiferenciasCompra_202603_reporte_auditoria.xlsx
```

Hojas sugeridas:

```text
Manifest
Parámetros
Archivos Fuente
Balance Regulado
Revisión Tipos
Revisión Barras
Revisión FR
Revisión FP
Revisión CMG
Revisión Contratos
Cuadre Energía
Cuadre Valorización
Cuadre Prorratas
Top Diferencias
Errores Críticos
Advertencias
```

Este reporte está orientado a revisión técnica detallada.

### 20.3 Dashboard HTML

Archivo esperado:

```text
DiferenciasCompra_202603_dashboard.html
```

Uso previsto:

* Exploración visual de resultados.
* Comparaciones por sistema.
* Comparaciones por distribuidora.
* Comparaciones por suministrador.
* Identificación de outliers.
* Revisión de barras y nudos relevantes.

---

## 21. Tablas principales de salida

### 21.1 Resultados por contrato

```text
periodo
distribuidora
licitacion
codigo_cne
suministrador_final
grupbalance
zona_balance
sistema
energia_retiro_kwh
valor_retiro_clp
energia_compra_kwh
valor_compra_clp
diferencia_compra_clp
diferencia_unitaria_clp_kwh
```

### 21.2 Resultados por sistema

```text
periodo
sistema
zona_balance
energia_retiro_kwh
valor_retiro_clp
energia_compra_kwh
valor_compra_clp
diferencia_compra_clp
diferencia_unitaria_clp_kwh
```

### 21.3 Resultados por distribuidora

```text
periodo
distribuidora
energia_retiro_kwh
valor_retiro_clp
energia_compra_kwh
valor_compra_clp
diferencia_compra_clp
diferencia_unitaria_clp_kwh
```

### 21.4 Resultados por suministrador

```text
periodo
suministrador_final
energia_retiro_kwh
valor_retiro_clp
energia_compra_kwh
valor_compra_clp
diferencia_compra_clp
diferencia_unitaria_clp_kwh
```

### 21.5 Resultados por barra de retiro

```text
periodo
nombre_barra_balance
tension_balance
punto_retiro_cne
sistema
energia_retiro_kwh
valor_retiro_clp
energia_compra_kwh
valor_compra_clp
diferencia_compra_clp
diferencia_unitaria_clp_kwh
```

### 21.6 Resultados por nudo nacional

```text
periodo
nudo_nacional
sistema
energia_compra_kwh
valor_compra_clp
diferencia_compra_clp
```

### 21.7 Auditoría de retiros

```text
periodo
clave
nombre_barra_balance
tension_balance
punto_retiro_cne
sistema
nombre_corto
energia_retiro_kwh
energia_compra_kwh
valor_retiro_clp
valor_compra_clp
diferencia_compra_clp
estado_auditoria
observacion
```

---

## 22. Manifest de ejecución

Cada ejecución genera un archivo JSON de trazabilidad.

Ejemplo:

```json
{
  "automatizacion": "diferencias-compra",
  "periodo": "202603",
  "run_id": "run_20260511_124500",
  "fecha_ejecucion": "2026-05-11T12:45:00-04:00",
  "estado": "validado",
  "python_version": "3.12.x",
  "version_codigo": "0.1.0",
  "archivos_fuente": [
    {
      "tipo": "balance_valorizado_norte",
      "ruta": "data/raw/monthly/2026/202603/balance_valorizado/Medidas_Valorizadas_15min_Norte Distribución.csv",
      "sha256": "...",
      "size_bytes": 0
    }
  ],
  "parametros": {
    "politica_signo": "retiro_positivo",
    "tolerancia_fr": 0.00000001,
    "tolerancia_prorrata": 0.00000001
  },
  "validaciones": {
    "errores_criticos": 0,
    "advertencias": 0
  },
  "salidas": {
    "reporte_ejecutivo": "...",
    "reporte_auditoria": "...",
    "dashboard_html": "..."
  }
}
```

---

## 23. Estados de ejecución

| Estado        | Descripción                                        |
| ------------- | -------------------------------------------------- |
| `borrador`    | Ejecución preliminar.                              |
| `validado`    | Ejecución sin errores críticos.                    |
| `aprobado`    | Ejecución autorizada para consolidación histórica. |
| `reemplazado` | Ejecución sustituida por una ejecución posterior.  |
| `anulado`     | Ejecución descartada.                              |

El warehouse histórico debe consolidar únicamente ejecuciones aprobadas, salvo que se requiera análisis exploratorio explícito.

---

## 24. Instalación

### 24.1 Crear entorno virtual

```bash
python -m venv .venv
```

Activación en Windows:

```bash
.venv\Scripts\activate
```

### 24.2 Instalar dependencias con uv

```bash
uv sync
```

### 24.3 Instalación alternativa con pip

```bash
python -m pip install -r requirements.txt
```

### 24.4 Verificar instalación

```bash
difcompra --help
```

---

## 25. Calidad de código

Comandos recomendados:

```bash
ruff check .
ruff format .
mypy src
pytest
```

Antes de considerar una versión estable, deben pasar:

* Revisión de estilo.
* Formato.
* Tipado estático.
* Pruebas unitarias.
* Pruebas de integración.
* Pruebas de reconciliación.

---

## 26. Pruebas mínimas obligatorias

La automatización debe incluir pruebas para:

* Lectura de balance valorizado.
* Filtro de retiros regulados.
* Transformación de factores de referenciación.
* Suma de factores de referenciación igual a 1.
* Normalización de factores de pérdida.
* Normalización de CMg.
* Detección de CMg faltante.
* Normalización de contratos regulados.
* Cálculo de prorratas.
* Suma de prorratas igual a 1.
* Política de signos.
* Cálculo de energía en punto de compra.
* Cálculo de valorización en punto de compra.
* Cálculo de diferencia por compra.
* Cuadre posterior a prorrata.

---

## 27. Convenciones de nombres

### 27.1 Períodos

Formato:

```text
YYYYMM
```

Ejemplos:

```text
202601
202602
202603
202604
202605
202606
202607
202608
202609
202610
202611
202612
202701
```

### 27.2 Semestres

Formato:

```text
YYYYS1
YYYYS2
```

Ejemplos:

```text
2026S1
2026S2
2027S1
```

### 27.3 Run ID

Formato:

```text
run_YYYYMMDD_HHMMSS
```

Ejemplo:

```text
run_20260511_124500
```

### 27.4 Reportes

Formato:

```text
DiferenciasCompra_{periodo}_{tipo}.xlsx
```

Ejemplo:

```text
DiferenciasCompra_202603_reporte_ejecutivo.xlsx
```

---

## 28. Buenas prácticas de operación

Antes de ejecutar un período mensual:

* Confirmar disponibilidad de balances valorizados.
* Confirmar disponibilidad de CMg mensual.
* Confirmar disponibilidad de factores de pérdida.
* Confirmar semestre aplicable de factores de referenciación.
* Confirmar archivo anual de contratos regulados.
* Confirmar vigencia de diccionarios.
* Confirmar archivo YAML del período.
* Ejecutar inspección de entradas.

Después de ejecutar:

* Revisar errores críticos.
* Revisar advertencias.
* Revisar cuadre de energía.
* Revisar cuadre de valorización.
* Revisar suma de prorratas.
* Revisar barras sin mapeo.
* Revisar CMg faltantes.
* Revisar top de diferencias unitarias.
* Revisar top de diferencias monetarias.
* Aprobar o reemplazar la ejecución según corresponda.

---

## 29. Glosario

| Término                  | Definición                                                                                                |
| ------------------------ | --------------------------------------------------------------------------------------------------------- |
| Diferencias por Compra   | Diferencia entre valorización de retiros en punto de retiro y valorización de compras en punto de compra. |
| Punto de Retiro          | Barra donde se registra el retiro regulado.                                                               |
| Nudo Nacional            | Barra utilizada como punto de compra según factores de referenciación.                                    |
| Factor de Referenciación | Factor que reparte un retiro hacia uno o más nudos nacionales.                                            |
| Factor de Pérdida        | Factor mensual por sistema que ajusta energía hacia punto de compra.                                      |
| CMg                      | Costo marginal utilizado para valorizar energía.                                                          |
| `grupbalance`            | Campo contractual utilizado para vincular contratos con `Nombre_Corto` del balance.                       |
| `Nombre_Corto`           | Identificador del suministrador en el balance valorizado.                                                 |
| `cuarto_hora`            | Correlativo quinceminutal mensual.                                                                        |
| `run_id`                 | Identificador único de ejecución.                                                                         |
| `raw`                    | Capa de archivos fuente intactos.                                                                         |
| `bronze`                 | Capa técnica inicial convertida a formato eficiente.                                                      |
| `silver`                 | Capa de datos limpios, normalizados y validados.                                                          |
| `gold`                   | Capa de resultados finales y auditorías.                                                                  |
| `warehouse`              | Consolidado histórico.                                                                                    |

---

## 30. Resumen final

La automatización establece una línea de cálculo mensual de alto estándar para Diferencias por Compra.

Su diseño separa claramente:

```text
configuración
archivos fuente
datos procesados
datos validados
resultados finales
evidencia de ejecución
consolidado histórico
código fuente
pruebas automatizadas
```

La unidad mínima es el período mensual `YYYYMM`, pero la estructura permite procesar meses sucesivos, años completos e históricos multianuales.

Cada ejecución queda encapsulada en:

```text
runs/{anio}/{periodo}/{run_id}/
```

Los resultados aprobados se consolidan en:

```text
warehouse/
```

El estándar esperado es que cada resultado pueda ser explicado, reproducido y auditado con claridad técnica, metodológica y computacional.
