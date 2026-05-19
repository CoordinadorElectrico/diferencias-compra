# Diferencias por Compra

Automatización técnica, trazable y auditable para procesar insumos, preparar datos y ejecutar el cálculo mensual de Diferencias por Compra asociado a retiros regulados en distribución.

El proyecto está diseñado para transformar archivos mensuales, semestrales y anuales en capas de datos controladas, permitiendo construir un flujo reproducible desde insumos originales hasta resultados finales, reportes y evidencia de ejecución.

---

## 1. Propósito

El propósito de este repositorio es desarrollar una automatización profesional para el cálculo mensual de Diferencias por Compra, manteniendo trazabilidad completa entre:

- archivos fuente;
- configuraciones utilizadas;
- diccionarios maestros;
- transformaciones aplicadas;
- validaciones ejecutadas;
- resultados intermedios;
- resultados finales;
- evidencia de ejecución.

El proyecto busca reducir trabajo manual, disminuir riesgo operativo, mejorar auditabilidad y dejar una base técnica sólida para reprocesar períodos históricos o ejecutar nuevos meses de forma sistemática.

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
runs
    ↓
warehouse
````

Actualmente el desarrollo tiene implementada la **capa bronze**, cuyo objetivo es leer insumos controlados, validar estructura mínima, generar Parquet y dejar evidencia técnica de ejecución.

---

## 3. Estado actual del desarrollo

Estado actual:

```text
Capa bronze: implementada y probada.
Capa silver: siguiente etapa de desarrollo.
Capa gold: pendiente.
Reportes finales: pendientes.
Warehouse histórico: pendiente.
```

La capa bronze ya incluye builders especializados para:

* diccionarios anuales de contratos;
* contratos regulados anuales;
* factores de referenciación semestrales;
* mappings semestrales;
* factores de pérdida mensuales;
* costos marginales mensuales;
* balance valorizado regulado mensual;
* orquestador completo de bronze por período.

---

## 4. Principios de diseño

El proyecto sigue los siguientes principios:

### 4.1 Trazabilidad

Cada salida técnica debe poder explicarse a partir de sus insumos originales o controlados.

La automatización registra:

* período;
* año;
* semestre;
* `run_id`;
* rutas de entrada;
* rutas de salida;
* tamaño de archivos;
* validaciones;
* errores críticos;
* advertencias;
* registros procesados;
* manifests JSON;
* logs de ejecución.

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
    aplicará reglas de negocio, cruces, estandarizaciones y llaves de cálculo.

gold:
    contendrá resultados finales, auditorías y agregaciones.

runs:
    conserva evidencia de ejecución.

warehouse:
    consolidará resultados aprobados.
```

### 4.3 No alteración de fuentes

Los archivos ubicados en `data/raw` no deben modificarse manualmente después de incorporarse al proyecto.

Los diccionarios en `config/mappings` sí son archivos maestros controlados y versionados en Git.

### 4.4 Cálculo reproducible

Cada ejecución debe poder repetirse con los mismos insumos, configuración y versión de código.

### 4.5 Validación temprana

El proyecto debe detectar errores de estructura, columnas faltantes, duplicados, valores vacíos y problemas de consistencia antes de ejecutar cálculos económicos.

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
| Logs y manifests        | JSON / LOG           |
| Calidad de código       | Ruff, mypy, pytest   |
| Paquete Python          | `diferencias_compra` |
| Comando CLI             | `difcompra`          |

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
│     ├─ bronze/
│     │  ├─ balance.py
│     │  ├─ builder.py
│     │  ├─ cmg.py
│     │  ├─ contract_mappings.py
│     │  ├─ contratos.py
│     │  ├─ factores_perdida.py
│     │  ├─ factores_referenciacion.py
│     │  └─ mappings.py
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

Contiene parámetros generales del proyecto, tales como:

* proceso;
* zona horaria;
* separador CSV;
* codificación esperada;
* sistemas válidos;
* política de signos;
* tolerancias generales.

### 7.2 Configuración mensual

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
* mappings aplicables.

### 7.3 Configuración semestral

Archivo ejemplo:

```text
config/semesters/2026S1.yml
```

Define insumos y salidas asociadas al semestre:

* archivo de factores de referenciación;
* mapping de barra de balance a punto de retiro;
* mapping de nudo nacional a barra CMg;
* salidas bronze semestrales.

### 7.4 Configuración anual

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

El campo `suministrador_actual_informado` conserva la forma informada en el Excel de contratos.

Los campos `codigo_coordinado`, `razon_social`, `RUT` y `nombre_corto` representan la versión estandarizada definida para efectos del proceso.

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
CGE DISTRIBUCION → CGED
ENEL_DISTRIBUCION → CHILECTRA_R
EMELECTRIC → CGED_EX_EMELECTRIC
EMETAL → CGED_EX_EMETAL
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
EMELECTRIC + 2025/02_Z2 → CGED_EX_EMELECTRIC_Z2
EMELECTRIC + 2025/02_Z3 → CGED_EX_EMELECTRIC_Z3
```

### 8.4 Construcción posterior de `nombre_corto_balance`

La construcción de `nombre_corto_balance` no se realiza en bronze. Corresponde a silver.

Regla conceptual:

```text
grupo_balance_final =
    grupo_balance_override si existe coincidencia por distribuidora + licitación
    grupo_balance_base si no existe override

nombre_corto_balance =
    "SUM_" + grupo_balance_final + "_" + BLOQUE2
```

Ejemplo:

```text
CGE DISTRIBUCION + 2025/02_Z2 + bloque A
→ SUM_CGED_Z2_A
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

* recorte de espacios extremos;
* homologación de espacios internos;
* transformación a mayúsculas;
* reemplazo de espacios por guion bajo en campos tipo código.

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

* leer CSV o Excel;
* validar existencia de archivos;
* validar encabezados;
* seleccionar columnas relevantes;
* convertir tipos básicos;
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
* publicar reportes.

### 10.3 `data/silver`

Será la capa siguiente.

Silver deberá:

* aplicar diccionarios maestros;
* estandarizar contratos;
* construir `grupo_balance_final`;
* construir `nombre_corto_balance`;
* cruzar contratos con balance;
* cruzar barra de balance con punto de retiro;
* cruzar punto de retiro con factores de referenciación;
* cruzar nudo nacional con CMg;
* preparar la base de cálculo.

### 10.4 `data/gold`

Será la capa de resultados finales.

Gold deberá contener:

* resultados por contrato;
* resultados por distribuidora;
* resultados por suministrador;
* resultados por sistema;
* resultados por barra de retiro;
* resultados por nudo nacional;
* auditorías de cálculo;
* cuadres finales.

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

## 12. Comandos disponibles

### 12.1 Ver ayuda general

```cmd
difcompra --help
```

### 12.2 Inspeccionar entradas

```cmd
difcompra inspeccionar-entradas --periodo 202601
```

### 12.3 Construir bronze de diccionarios anuales de contratos

```cmd
difcompra construir-bronze-contract-mappings --anio 2026 --overwrite
```

### 12.4 Construir bronze de contratos regulados

```cmd
difcompra construir-bronze-contratos --anio 2026 --overwrite
```

### 12.5 Construir bronze de factores de referenciación

```cmd
difcompra construir-bronze-fr --semestre 2026S1 --overwrite
```

### 12.6 Construir bronze de mappings semestrales

```cmd
difcompra construir-bronze-mappings --semestre 2026S1 --overwrite
```

### 12.7 Construir bronze de factores de pérdida

```cmd
difcompra construir-bronze-fp --periodo 202601 --overwrite
```

### 12.8 Construir bronze de costos marginales

```cmd
difcompra construir-bronze-cmg --periodo 202601 --overwrite
```

### 12.9 Construir bronze de balance valorizado

```cmd
difcompra construir-bronze-balance --periodo 202601 --overwrite
```

### 12.10 Ejecutar orquestador bronze completo

```cmd
difcompra construir-bronze-periodo --periodo 202601 --overwrite
```

El orquestador ejecuta, en orden:

```text
1. contract_mappings
2. contratos_regulados
3. factores_referenciacion
4. mappings
5. factores_perdida
6. cmg
7. balance_valorizado
```

---

## 13. Hash SHA-256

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

## 14. Outputs bronze esperados para 202601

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

## 15. Evidencia de ejecución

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

El orquestador bronze mensual genera un manifest consolidado:

```text
runs/2026/202601/run_YYYYMMDD_HHMMSS/manifest/bronze_period_builder_202601.json
```

y un log consolidado:

```text
runs/2026/202601/run_YYYYMMDD_HHMMSS/logs/bronze_period_builder_202601.log
```

---

## 16. Archivos que no deben versionarse

No deben subirse a Git:

```text
data/raw/
data/bronze/
data/silver/
data/gold/
runs/
warehouse/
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

## 17. Validaciones bronze

Bronze ejecuta validaciones como:

* existencia de archivos;
* tamaño de archivos;
* lectura de encabezados;
* columnas obligatorias;
* duplicados de llave técnica;
* campos obligatorios vacíos;
* valores de año, período o semestre;
* códigos de grupo balance;
* consistencia entre diccionario base y override;
* cantidad de registros procesados;
* advertencias por valores atípicos.

Errores críticos detienen la ejecución.

Advertencias no detienen la ejecución, pero deben revisarse.

---

## 18. Advertencias frecuentes

### 18.1 CMg igual a cero

Indica que existen registros con costo marginal igual a cero.

Debe revisarse, pero no necesariamente corresponde a error.

### 18.2 CMg negativo

Indica que existen registros con costo marginal negativo.

Debe revisarse técnicamente.

### 18.3 Nombre corto no canónico

Advertencia generada en diccionarios de suministradores cuando el campo `nombre_corto` no viene en formato técnico canónico.

Ejemplo problemático:

```text
Cox Energy Comercializadora SpA
```

Ejemplo recomendado:

```text
COX_ENERGIA
```

Esta advertencia no altera el valor original. Solo informa que la versión técnica `nombre_corto_norm` difiere del campo original.

---

## 19. Política de signos

La política de signos final será aplicada en silver o gold, no en bronze.

Bronze conserva valores originales, por ejemplo:

```text
medida_3_raw
valorizado_clp_raw
```

La regla conceptual para cálculo posterior será:

```text
energia_retiro_kwh = -1 * medida_3_raw
valor_retiro_clp = -1 * valorizado_clp_raw
```

Esto permite mantener trazabilidad entre el dato original y la convención de reporte.

---

## 20. Modelo conceptual futuro del cálculo

El cálculo completo se desarrollará después de silver.

Conceptualmente:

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
valorización en punto de compra
    ↓
diferencia entre valorización de retiro y valorización de compra
    ↓
prorrata contractual por grupo balance
    ↓
resultado por contrato, distribuidora y suministrador
```

---

## 21. Próxima etapa: capa silver

La siguiente etapa del proyecto es construir `silver`.

Objetivos principales de silver:

1. Estandarizar contratos regulados.
2. Aplicar diccionario de suministradores.
3. Aplicar diccionario de distribuidora a grupo balance base.
4. Aplicar override por distribuidora y licitación.
5. Construir `grupo_balance_final`.
6. Construir `nombre_corto_balance`.
7. Cruzar contratos con balance valorizado.
8. Cruzar balance con puntos de retiro de armonización.
9. Cruzar factores de referenciación.
10. Cruzar CMg.
11. Preparar la base auditable del cálculo.

Primer módulo sugerido:

```text
src/diferencias_compra/silver/contratos.py
```

Salida esperada:

```text
data/silver/annual/2026/contratos_regulados_estandarizados.parquet
```

Campos esperados:

```text
suministrador_actual_informado
codigo_coordinado
razon_social
rut
nombre_corto_suministrador
grupo_balance_base
grupo_balance_override
grupo_balance_final
bloque2
nombre_corto_balance
```

---

## 22. Instalación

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

## 23. Calidad de código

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

## 24. Flujo Git recomendado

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

---

## 25. Glosario

| Término                  | Definición                                                                                     |
| ------------------------ | ---------------------------------------------------------------------------------------------- |
| Diferencias por Compra   | Diferencia entre valorización de retiros en punto de retiro y valorización en punto de compra. |
| Balance valorizado       | Archivo mensual con medidas y valorizaciones asociadas a retiros.                              |
| CMg                      | Costo marginal utilizado para valorización.                                                    |
| Factor de Referenciación | Factor que reparte un punto de retiro hacia nudos nacionales.                                  |
| Factor de Pérdida        | Factor mensual por sistema utilizado para ajustar energía hacia punto de compra.               |
| Suministrador actual     | Empresa generadora vigente informada por la distribuidora para contratos regulados.            |
| Coordinado estandarizado | Versión formal del suministrador definida mediante diccionario maestro.                        |
| Grupo balance base       | Código derivado de la distribuidora para construir el nexo con el balance.                     |
| Grupo balance override   | Excepción por distribuidora y licitación.                                                      |
| Grupo balance final      | Resultado entre grupo base y override.                                                         |
| Nombre corto balance     | Llave construida para cruzar contratos con `Nombre_Corto` del balance valorizado.              |
| raw                      | Capa de archivos fuente intactos.                                                              |
| bronze                   | Capa técnica inicial en Parquet.                                                               |
| silver                   | Capa normalizada, cruzable y validada.                                                         |
| gold                     | Capa de resultados finales.                                                                    |
| run_id                   | Identificador único de ejecución.                                                              |

---

## 26. Resumen

Este repositorio implementa una arquitectura de datos por capas para automatizar el cálculo de Diferencias por Compra.

La capa `bronze` ya permite transformar insumos mensuales, semestrales y anuales a Parquet con evidencia de ejecución.

La siguiente etapa es `silver`, donde se aplicarán reglas de negocio, diccionarios maestros, llaves de cruce y validaciones de consistencia necesarias para preparar la base de cálculo.

El objetivo final es disponer de una automatización mensual reproducible, auditable y técnicamente defendible.