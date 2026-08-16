# Baseline de regresión PLABACOM

## 1. Propósito

Este documento define el baseline de regresión utilizado para proteger el comportamiento productivo vigente de `diferencias-compra` durante la evolución hacia `v0.4.0`.

El baseline de referencia funcional es `v0.3.1`. La Fase 0 no modifica reglas de negocio ni builders productivos: incorpora contratos de prueba, fingerprints y evidencia reproducible para detectar regresiones posteriores.

## 2. Períodos representativos

El baseline utiliza cinco períodos PLABACOM:

| Período | Cobertura buscada |
| --- | --- |
| `202505` | Primera frontera PLABACOM soportada por el desarrollo actual. |
| `202509` | Mes con adelanto de reloj. |
| `202512` | Cierre anual y escenario contractual representativo. |
| `202604` | Mes con retraso de reloj y soporte controlado de `HORA = 25`. |
| `202606` | Mes normal reciente. |

## 3. Corpus privado

Los bytes de los insumos corporativos no se versionan en Git.

La copia inmutable de referencia se conserva fuera del repositorio en:

```text
C:\Trabajo\diferencias-compra-regression-data\plabacom-v0.3.1
```

El corpus conserva los insumos mensuales de los cinco períodos y los antecedentes anuales y semestrales necesarios para reproducirlos.

Los golden JSON versionados almacenan SHA-256 y tamaño de cada input utilizado. Una regresión privada debe fallar si los inputs locales ya no corresponden al corpus congelado.

## 4. Golden baselines

Los fingerprints versionados se encuentran en:

```text
tests/regression/plabacom/baselines/
```

Cada período registra, entre otros:

- identidad del período;
- calendario operacional;
- fingerprints SHA-256 de inputs y configuración;
- schemas y métricas de bronze;
- schemas y métricas de silver;
- schemas y métricas de objetos gold/audit;
- estructura del workbook de revisión;
- manifest de revisión normalizado;
- tamaños informativos de artefactos.

Los campos de procedencia de la captura, como commit y fecha de captura, se conservan como evidencia pero no constituyen por sí solos el contrato numérico de regresión.

## 5. Regla de actualización

Un golden baseline no debe sobrescribirse para hacer pasar un test.

Actualizar un golden requiere:

1. identificar y documentar la razón del cambio;
2. demostrar que el cambio productivo es intencional;
3. comparar contra el baseline anterior;
4. revisar resultados económicos y outputs;
5. aprobar explícitamente la nueva referencia;
6. regenerar el golden con `--overwrite` únicamente después de esa aprobación.

## 6. Suite pública

La suite pública no requiere datos corporativos:

```cmd
python -m pytest tests -q -m "not private_regression"
```

Incluye los tests unitarios existentes y el contrato del CLI productivo.

## 7. Regresión privada

La regresión privada requiere que los outputs de los períodos de referencia estén disponibles localmente y que los inputs correspondan a los SHA-256 congelados.

En CMD:

```cmd
set DIFCOMPRA_RUN_PRIVATE_REGRESSION=1
python -m pytest tests\regression\plabacom -q -m private_regression
set DIFCOMPRA_RUN_PRIVATE_REGRESSION=
```

## 8. Criterio de no regresión

Para el régimen PLABACOM se exige conservar:

- comandos y opciones CLI vigentes;
- schemas y orden de campos protegidos;
- conteos y cardinalidades;
- cobertura temporal;
- métricas económicas;
- objetos gold/audit;
- estructura del workbook de revisión;
- semántica del manifest de publicación.

Los hashes de inputs se comparan de forma exacta. Los identificadores, schemas y conteos se comparan de forma exacta. Las magnitudes de punto flotante utilizan tolerancias explícitas y acotadas según la naturaleza de la métrica.

## 9. Baseline de rendimiento

Los tamaños de artefactos y los tiempos de ejecución se registran como referencia informativa. No son inicialmente una puerta bloqueante porque pueden variar según carga del equipo y entorno, pero una degradación material debe investigarse antes del release.

## 10. Alcance

La Fase 0 no incorpora:

- resolución de regímenes históricos;
- adapters PRE-PLABACOM;
- schemas históricos;
- soporte horario;
- cambios metodológicos.

Su única función es proteger el activo productivo vigente antes de iniciar esas extensiones.
