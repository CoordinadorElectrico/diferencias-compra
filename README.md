<div align="center">

# Diferencias por Compra

### Automatización multi-régimen, reproducible y auditable para el cálculo mensual de Diferencias por Compra

**Python 3.12 · DuckDB · Polars · Parquet · Typer · Excel · GitHub Actions**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](#15-instalación-para-desarrollo)
[![DuckDB](https://img.shields.io/badge/DuckDB-motor%20analítico-FFF000)](#4-arquitectura)
[![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)](#19-calidad)
[![Release](https://img.shields.io/badge/release-v0.3.9-1F6FEB)](#1-estado-de-la-versión)

`raw → bronze → silver → gold → reports → review`

**Estado documentado: v0.3.9 — consolidación multi-régimen previa al cierre v0.4.0**

</div>

---

## Visión general

`diferencias-compra` automatiza el procesamiento, cálculo, auditoría y publicación de **Diferencias por Compra para retiros regulados en distribución**, preservando trazabilidad desde los archivos de entrada hasta los resultados económicos y sus evidencias de ejecución.

El proyecto fue diseñado para resolver dos necesidades simultáneas:

1. **operar el proceso vigente con PLABACOM sin alterar el comportamiento productivo ya validado**;
2. **recalcular períodos históricos anteriores a PLABACOM**, aun cuando cambien el formato de los insumos o la resolución temporal, manteniendo la misma lógica económica canónica.

La arquitectura separa explícitamente:

- selección de régimen;
- adaptación de fuentes;
- normalización temporal;
- cálculo económico;
- reporting;
- auditoría;
- provenance;
- regresión.

Los resultados históricos oficiales pueden utilizarse como **referencia diagnóstica posterior**, pero **nunca como input ni como objetivo de ajuste del algoritmo**.

---

## 1. Estado de la versión

| Capacidad | Estado en v0.3.9 |
| --- | --- |
| Pipeline productivo PLABACOM 15 min | Implementado y protegido por regresión |
| PRE-PLABACOM 15 min | Implementado |
| PRE-PLABACOM horario | Implementado |
| Dispatcher multi-régimen `construir-periodo` | Implementado |
| Selección de régimen por `config/regimes.yml` | Implementada |
| Calendario operacional / DST | Implementado |
| Reporting PLABACOM | Congelado como contrato productivo |
| Reporting histórico por manifest | Implementado |
| Provenance y SHA-256 | Implementados |
| Regresión pública sin datos corporativos | Implementada |
| Regresión privada con corpus congelado | Implementada |
| Paquete mensual de revisión PLABACOM | Implementado |
| CI de calidad y smoke tests | Implementado |

> **v0.3.9 es una versión de consolidación previa al cierre de v0.4.0.**  
> El cálculo multi-régimen ya se encuentra integrado y regresionado; permanecen tareas finales de endurecimiento, distribución y cierre formal de producto antes de declarar v0.4.0.

---

## 2. Regímenes soportados

La selección del régimen se resuelve mediante configuración versionada en:

```text
config/regimes.yml
```

No se decide mediante fechas dispersas dentro de adapters o builders.

Las fronteras operacionales validadas son:

| Período representativo | Régimen | Resolución | Pipeline |
| --- | --- | ---: | --- |
| `202406` | PRE-PLABACOM horario | 60 min | `pre_plabacom_hourly_calculation_v1` |
| `202407` | PRE-PLABACOM 15 min | 15 min | `pre_plabacom_15m_calculation_v1` |
| `202504` | PRE-PLABACOM 15 min | 15 min | `pre_plabacom_15m_calculation_v1` |
| `202505` | PLABACOM | 15 min | `current_plabacom_v1` |

La frontera exacta entre regímenes forma parte del contrato de configuración y de la suite de regresión.

### 2.1 Principio económico común

Los distintos regímenes pueden cambiar en:

- formato físico de los archivos;
- nombres de columnas;
- resolución temporal;
- mecanismo de normalización;
- disponibilidad de metadata;
- forma de representar reportes históricos.

No cambia silenciosamente la lógica económica central de Diferencias por Compra.

```text
fuentes del régimen
        ↓
adapter / normalización
        ↓
modelo canónico
        ↓
referenciación + pérdidas + CMg
        ↓
asignación contractual
        ↓
valorización
        ↓
Diferencias por Compra
        ↓
auditoría + reporting + provenance
```

---

## 3. Regla contractual de retiros regulados

Para retiros regulados ordinarios, los grupos `SUM_*` representan agrupaciones contractuales asociadas a los suministradores y licitaciones de una distribuidora.

La asignación normal utiliza sus bloques contractuales:

```text
A
B
C
```

y la prorrata correspondiente al **mismo período calculado**.

### Casos históricos directos

Existen retiros históricos especiales —principalmente reconversiones— cuya propia fuente identifica directamente al generador/suministrador.

En esos casos:

```text
retiro histórico explícito
        ↓
suministrador identificado en la fuente
        ↓
asignación 1:1
        ↓
contrato/codificación histórica controlada
```

No se inventa una distribución A/B/C cuando la fuente no contiene una dimensión que permita justificarla.

Las excepciones históricas deben ser:

- explícitas;
- exactas;
- auditables;
- confinadas al régimen que las necesita;
- fail-closed para cualquier firma no declarada.

---

## 4. Arquitectura

```text
                        ┌─────────────────────────┐
                        │   config/regimes.yml    │
                        └────────────┬────────────┘
                                     │
                                     ▼
                          ┌────────────────────┐
                          │ construir-periodo │
                          │    dispatcher      │
                          └─────────┬──────────┘
                                    │
             ┌──────────────────────┼──────────────────────┐
             │                      │                      │
             ▼                      ▼                      ▼
   PRE-PLABACOM horario   PRE-PLABACOM 15 min        PLABACOM 15 min
             │                      │                      │
             ▼                      ▼                      ▼
       adapter horario         adapter 15 min       pipeline vigente
             │                      │                      │
             └──────────────┬───────┴──────────────┬──────┘
                            │                      │
                            ▼                      ▼
                    modelo normalizado       provenance
                            │                      │
                            ▼                      │
                 cálculo y auditoría              │
                            │                      │
                            └──────────┬───────────┘
                                       ▼
                                    manifest
                                       │
                              ┌────────┴────────┐
                              ▼                 ▼
                           reports            review
```

Para PLABACOM, el flujo interno mantiene la arquitectura por capas:

```text
raw
 ↓
bronze
 ↓
silver
 ↓
gold
 ↓
reports
 ↓
review
```

La DuckDB mensual funciona como motor analítico interno de cálculo, auditoría y trazabilidad.

---

## 5. Dispatcher multi-régimen

El entrypoint operacional unificado es:

```cmd
difcompra construir-periodo --periodo YYYYMM
```

El dispatcher resuelve:

- régimen;
- adapter;
- pipeline;
- metodología;
- resolución temporal;
- metadata;
- provenance.

La selección no depende de condiciones temporales codificadas dentro de adapters.

### Resolver régimen sin ejecutar

```cmd
difcompra resolver-regimen --periodo 202406
difcompra resolver-regimen --periodo 202504
difcompra resolver-regimen --periodo 202505
```

### Ejecución PLABACOM

```cmd
difcompra construir-periodo --periodo 202505 --overwrite --hash-archivos
```

### Ejecución histórica

Los regímenes históricos requieren sus artefactos normalizados y antecedentes explícitos:

```cmd
difcompra construir-periodo ^
  --periodo 202406 ^
  --normalized-dir RUTA_NORMALIZADA ^
  --factor-perdida RUTA_FACTOR_PERDIDA ^
  --official-result RUTA_RESULTADO_REFERENCIA ^
  --workspace-root RUTA_WORKSPACE ^
  --overwrite ^
  --hash-archivos
```

`--official-result` se utiliza exclusivamente como referencia diagnóstica. Una diferencia contra ese archivo no redefine la metodología.

---

## 6. Reporting por régimen

La capa de reporting se desacopla del origen físico mediante providers:

```text
CurrentResultProvider
Historical15mResultProvider
HistoricalHourlyResultProvider
```

### PLABACOM

El workbook productivo PLABACOM constituye un contrato congelado.

El reporting histórico no puede modificar silenciosamente:

- hojas;
- estructura;
- contenido contractual;
- comportamiento del workbook vigente.

### Histórico

Los providers históricos consumen:

```text
manifest de cálculo
        +
artefactos declarados por el manifest
```

No deben:

```text
abrir Access nuevamente;
reconstruir Hora_Mensual;
leer una ruta Bronze PLABACOM fija;
usar un resultado oficial como input.
```

El workbook histórico estándar contiene:

```text
RESUMEN
RESULTADOS x CONTRATO
INFORME
CONTROLES
METADATA
```

Las diferencias de presentación respecto de PLABACOM son explícitas por régimen y están cubiertas por tests.

---

## 7. Flujo PLABACOM vigente

El pipeline productivo conserva el flujo por capas:

```cmd
difcompra inspeccionar-entradas --periodo 202601
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-gold-auditoria --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

El flujo unificado puede ejecutarse mediante:

```cmd
difcompra construir-periodo --periodo 202601 --overwrite --hash-archivos
```

---

## 8. Capas PLABACOM

### `raw`

Conserva los archivos fuente intactos.

```text
data/raw/
```

Regla:

```text
No modificar manualmente los archivos raw para satisfacer una validación.
```

### `bronze`

Primera transformación técnica:

- lectura y schema;
- normalización controlada;
- Parquet;
- calendario operacional;
- trazabilidad;
- controles tempranos.

### `silver`

Prepara la información para cálculo:

- mappings;
- factores de referenciación;
- factores de pérdida;
- contratos;
- balance regulado;
- CMg;
- cobertura;
- llaves canónicas.

### `gold`

Calcula y audita:

- base valorizada;
- prorratas;
- resultados por contrato;
- resultados agregados;
- auditorías;
- metadata;
- exports.

### `reports`

Presenta resultados auditados sin recalcular la lógica económica.

### `review`

Construye el paquete mensual de revisión controlado.

---

## 9. Modelo conceptual de cálculo

```text
balance valorizado regulado
        ↓
barra balance → punto de retiro
        ↓
factor de referenciación
        ↓
nudo nacional
        ↓
factor de pérdida
        ↓
barra / nudo de compra
        ↓
CMg
        ↓
base de compra
        ↓
asignación contractual
        ↓
resultado por contrato
        ↓
Diferencias por Compra
```

Fórmulas conceptuales principales:

```text
energia_retiro_kwh =
    -1 × medida_raw

valor_retiro_clp =
    -1 × valorizado_raw

energia_retiro_ref_kwh =
    energia_retiro_kwh × factor_referenciacion

valor_retiro_ref_clp =
    valor_retiro_clp × factor_referenciacion

energia_compra_nudo_kwh =
    energia_retiro_ref_kwh × factor_perdida_energia

valor_compra_nudo_clp =
    energia_compra_nudo_kwh × cmg_compra_clp_kwh
```

Para contratos prorrateados:

```text
energia_retiro_contrato_kwh =
    energia_retiro_ref_kwh × prorrata

valor_retiro_contrato_clp =
    valor_retiro_ref_clp × prorrata

energia_compra_contrato_kwh =
    energia_compra_nudo_kwh × prorrata

valor_compra_contrato_clp =
    valor_compra_nudo_clp × prorrata

diferencia_compra_clp =
    valor_retiro_contrato_clp - valor_compra_contrato_clp
```

---

## 10. Calendario operacional y DST

La llave temporal operacional del flujo quinceminutal es:

```text
Cuarto de Hora
```

normalizada técnicamente como:

```text
cuarto_hora
```

El calendario se versiona en:

```text
config/calendars/YYYY.yml
```

y permite representar explícitamente:

- meses normales;
- retraso de reloj;
- adelanto de reloj;
- cantidad esperada de intervalos;
- reglas de validación de CMg;
- reglas de validación de balance.

### Regla operacional

No se corrigen archivos raw para forzar una grilla civil artificial.

```text
No reemplazar HORA = 25.
No inventar cuartos de hora faltantes.
No usar Fecha_Medicion como sustituto de la llave operacional.
```

La interpretación temporal se define por configuración y queda auditada.

---

## 11. Provenance y reproducibilidad

Una ejecución relevante debe poder responder:

```text
¿Qué período se ejecutó?
¿Qué régimen fue seleccionado?
¿Qué adapter se utilizó?
¿Qué metodología se utilizó?
¿Qué commit ejecutó el proceso?
¿El working tree estaba limpio?
¿Qué archivos de entrada participaron?
¿Qué SHA-256 tenían?
¿Qué artefactos fueron generados?
¿Qué controles pasaron?
```

Los manifests preservan hashes SHA-256 de provenance cuando forman parte de la evidencia.

Una normalización de manifests no debe eliminar esos hashes.

---

## 12. Regresión

La estrategia permanente tiene dos niveles.

### Suite pública

No requiere datos corporativos.

Valida, entre otros:

- configuración;
- contratos de CLI;
- dispatcher;
- selección de régimen;
- adapters;
- arquitectura;
- imports;
- reporting;
- aliases de conceptos canónicos;
- calendarios;
- fixtures mínimos;
- comportamiento aislado.

Ejemplo:

```cmd
python -m pytest tests -q ^
  -m "not private_regression and not private_historical_regression and not private_hourly_temporal_regression"
```

### Regresión privada

Utiliza corpus congelado fuera de Git para demostrar reproducibilidad real.

Cubre:

- PRE-PLABACOM horario;
- PRE-PLABACOM 15 min;
- PLABACOM;
- fronteras de régimen;
- períodos interiores;
- períodos DST;
- provenance;
- `missing_required_cmg_keys = 0`;
- resultados y estructura de reportes;
- ejecución mediante `construir-periodo`.

La lógica PLABACOM previamente validada se mantiene como regresión bloqueante.

---

## 13. Validaciones críticas

El proyecto aplica controles sobre:

### Inputs

- existencia;
- schema;
- encoding;
- columnas;
- duplicados;
- vacíos;
- período;
- cobertura temporal;
- calendario operacional.

### Mappings

- barra/tensión;
- punto de retiro;
- nudo nacional;
- barra CMg;
- suministradores;
- distribuidoras;
- grupos contractuales.

### Contratos

- cobertura;
- período;
- energía mensual;
- grupos `SUM_*`;
- bloques A/B/C;
- prorratas;
- asignaciones históricas directas.

### CMg

- aliases físicos;
- resolución;
- cobertura requerida;
- llaves necesarias para el cálculo.

Golden permanente:

```text
missing_required_cmg_keys = 0
```

Esto es distinto de exigir rectangularidad global al archivo CMg.

### Resultados

- conservación entre etapas;
- ausencia de nulos críticos;
- fórmulas;
- agregaciones;
- workbook;
- manifests;
- provenance.

---

## 14. Outputs

### DuckDB mensual PLABACOM

```text
warehouse/monthly/{anio}/{periodo}/diferencias_compra_{periodo}.duckdb
```

Es un artefacto técnico interno. No es el entregable estándar.

### Gold

```text
data/gold/monthly/{anio}/{periodo}/exports/
```

### Reports

```text
reports/monthly/{anio}/{periodo}/
```

### Paquete mensual de revisión

```text
publish/monthly/{anio}/{periodo}/
```

Contenido estándar:

```text
reporte_diferencias_compra_{periodo}_revision.xlsx
manifest_revision_{periodo}.json
checksums_sha256_{periodo}.txt
README_revision_{periodo}.txt
```

### Evidencia histórica

Los workspaces históricos mantienen manifests, auditorías, coberturas y reportes fuera del repositorio cuando contienen corpus o resultados corporativos.

---

## 15. Instalación para desarrollo

### Requisitos

- Windows 11 o entorno compatible;
- Python 3.12;
- Git;
- acceso a los insumos correspondientes al período.

Crear entorno:

```cmd
python -m venv .venv
call .venv\Scripts\activate.bat
```

Actualizar `pip`:

```cmd
python -m pip install --upgrade pip
```

Instalar:

```cmd
python -m pip install -e ".[dev]"
```

Verificar:

```cmd
difcompra --help
```

> La distribución autónoma para usuarios que no disponen de Python forma parte del endurecimiento final previo a v0.4.0 y no debe presumirse disponible en v0.3.9.

---

## 16. Comandos principales

### Ayuda

```cmd
difcompra --help
```

### Resolver régimen

```cmd
difcompra resolver-regimen --periodo 202505
```

### Ejecutar un período

```cmd
difcompra construir-periodo --periodo 202505 --overwrite --hash-archivos
```

### Flujo PLABACOM por capas

```cmd
difcompra inspeccionar-entradas --periodo 202601
difcompra construir-bronze-periodo --periodo 202601 --overwrite
difcompra construir-silver-periodo --periodo 202601 --overwrite
difcompra construir-gold --periodo 202601 --overwrite
difcompra construir-gold-auditoria --periodo 202601 --overwrite
difcompra construir-reportes --periodo 202601 --overwrite
difcompra construir-paquete-revision --periodo 202601 --overwrite
```

### Reporting basado en manifest

```cmd
difcompra reportes generar ^
  --manifest RUTA_MANIFEST.json ^
  --salida reporte.xlsx
```

### Herramientas históricas

```cmd
difcompra historico --help
```

---

## 17. Estructura del repositorio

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
│  ├─ regimes.yml
│  ├─ calendars/
│  ├─ periods/
│  ├─ semesters/
│  ├─ annual/
│  ├─ regression/
│  ├─ historical/
│  └─ mappings/
│
├─ docs/
│
├─ src/
│  └─ diferencias_compra/
│     ├─ cli.py
│     ├─ config.py
│     ├─ execution/
│     ├─ historical/
│     ├─ reporting/
│     ├─ bronze/
│     ├─ silver/
│     ├─ gold/
│     ├─ reports/
│     ├─ review/
│     ├─ audit/
│     └─ io/
│
└─ tests/
   ├─ contracts/
   ├─ execution/
   ├─ historical/
   ├─ regression/
   ├─ bronze/
   ├─ silver/
   ├─ gold/
   └─ reports/
```

Los directorios de datos y artefactos operativos no representan código fuente.

---

## 18. Política de repositorio

### Se versiona

```text
src/
config/
tests/
docs/ operacionales vigentes
README.md
pyproject.toml
requirements.txt
.gitignore
workflows CI
```

### No se versiona

```text
data/raw/
data/bronze/
data/silver/
data/gold/
warehouse/
reports/
publish/
runs/
scratch/
*.duckdb
*.duckdb.wal
*.parquet
*.log
archivos fuente corporativos
workbooks generados
ZIP de evidencia
artefactos temporales de investigación
```

Los archivos históricos utilizados para regresión privada se mantienen fuera de Git.

El repositorio productivo no debe conservar:

- scripts de hotfix temporales;
- diagnósticos de una fase ya cerrada;
- documentación intermedia;
- outputs de pruebas manuales;
- duplicados legacy sin uso;
- artefactos que puedan confundir al operador.

---

## 19. Calidad

Compilación:

```cmd
python -m compileall -q src tests
```

Ruff crítico:

```cmd
python -m ruff check --isolated --select E4,E7,E9,F .
```

Suite pública:

```cmd
python -m pytest tests -q ^
  -m "not private_regression and not private_historical_regression and not private_hourly_temporal_regression"
```

En el cierre de la implementación multi-régimen de v0.3.9, la suite pública alcanzó **468 tests aprobados**, complementados por regresiones privadas específicas para los tres regímenes.

GitHub Actions ejecuta controles de calidad y smoke tests en Pull Requests.

---

## 20. Git y versionamiento

Flujo:

```text
feat/*
   ↓
dev
   ↓
main
   ↓
tag / release
```

Convención de ramas:

```text
feat/...
fix/...
test/...
docs/...
chore/...
```

Antes de integrar una rama:

```cmd
git status --short
python -m compileall -q src tests
python -m ruff check --isolated --select E4,E7,E9,F .
python -m pytest tests -q ^
  -m "not private_regression and not private_historical_regression and not private_hourly_temporal_regression"
```

Los Pull Requests deben pasar CI antes del merge.

---

## 21. Principios que no deben romperse

1. **PLABACOM vigente es una baseline protegida.**
2. **Los regímenes históricos adaptan entradas, no redefinen la economía.**
3. **Los resultados históricos oficiales son diagnóstico, no input.**
4. **La selección de régimen pertenece a `config/regimes.yml`.**
5. **Los adapters no codifican las fronteras temporales.**
6. **El reporting histórico parte del manifest.**
7. **Los archivos históricos no se vuelven a reinterpretar innecesariamente.**
8. **Los SHA-256 de provenance se preservan.**
9. **La regresión pública y privada tienen responsabilidades distintas.**
10. **Un resultado no se declara válido sólo porque “calza” con un workbook histórico.**

---

## 22. Estado de validación v0.3.9

La consolidación multi-régimen fue validada con ejecuciones representativas mediante el dispatcher público:

```text
202406 → PRE-PLABACOM horario
202504 → PRE-PLABACOM 15 min
202505 → PLABACOM
```

También se mantienen casos de frontera, interior y cambio horario dentro de la matriz de regresión.

La aceptación incluye:

```text
suite pública
regresión temporal horaria
regresión PRE-PLABACOM 15 min
regresión PLABACOM
dispatcher real
reporting
workbooks
provenance
SHA-256
cobertura CMg requerida
```

La evidencia corporativa completa no se versiona dentro del repositorio.

---

## 23. Próximo hito

`v0.3.9` consolida la arquitectura multi-régimen y constituye el checkpoint previo al cierre de `v0.4.0`.

Las fases restantes se concentran en:

- endurecimiento final del producto;
- experiencia de distribución/operación;
- limpieza final de legacy y artefactos temporales;
- reproducibilidad del entorno;
- cierre formal de versión.

No se espera que esas tareas redefinan la metodología económica ya validada.

---

## Glosario breve

| Término | Definición |
| --- | --- |
| Diferencias por Compra | Diferencia económica entre valorización de retiro y valorización de compra. |
| PLABACOM | Régimen vigente de entradas utilizado por el proceso productivo actual. |
| PRE-PLABACOM 15 min | Régimen histórico previo con resolución quinceminutal. |
| PRE-PLABACOM horario | Régimen histórico previo con resolución horaria. |
| Dispatcher | Componente que selecciona y ejecuta el pipeline correspondiente al régimen. |
| Adapter | Componente que transforma una fuente física hacia el contrato canónico esperado. |
| Manifest | Evidencia JSON de una ejecución, inputs, metadata y artefactos. |
| Provenance | Trazabilidad de la ejecución, incluyendo configuración, commit e inputs. |
| `SUM_*` | Grupo contractual de retiros regulados ordinarios. |
| Asignación directa | Caso histórico cuyo retiro identifica explícitamente al suministrador y se asigna 1:1. |
| CMg | Costo marginal utilizado en la valorización de compra. |
| FR | Factor de referenciación. |
| FP | Factor de pérdida. |
| DuckDB | Motor analítico local usado para cálculo, consultas y auditoría. |
| Parquet | Formato columnar utilizado por las capas técnicas. |

---

<div align="center">

### Resultado

**Un mismo proceso económico, tres regímenes de entrada, un dispatcher, una trazabilidad común y una regresión que protege el presente mientras permite recalcular el pasado.**

</div>
