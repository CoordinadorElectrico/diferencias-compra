\# Calendario operacional y tratamiento de cambio horario



Documento técnico para el tratamiento de meses con cambio horario en el cálculo de Diferencias por Compra.



Versión documentada: `v0.3.0`

Proceso: Diferencias por Compra

Zona horaria operacional: `America/Santiago`

Llave temporal de cálculo: `Cuarto de Hora`



\---



\## 1. Propósito



Este documento define el criterio técnico, operativo y auditable usado por el proyecto para tratar meses con cambio horario en Chile.



El objetivo principal es evitar que el cálculo mensual de Diferencias por Compra dependa de interpretaciones ambiguas de campos civiles de fecha y hora. Para ello, el proyecto separa formalmente dos conceptos:



```text

Tiempo operacional:

&#x20;   Representado por Cuarto de Hora.

&#x20;   Es la llave usada para cálculo, cruces, cobertura y valorización.



Tiempo civil:

&#x20;   Representado por FECHA, HORA, MINUTO o Fecha\_Medicion.

&#x20;   Se conserva como información fuente y de auditoría, pero no es la llave de cálculo.

```



Esta separación es crítica en meses con cambio horario, porque el tiempo civil puede presentar horas duplicadas, horas omitidas o convenciones fuente como `HORA = 25`. En esos casos, el uso directo de fecha/hora civil como llave puede producir duplicidades falsas, pérdidas de cobertura o rechazos incorrectos de datos válidos.



Desde `v0.3.0`, el proyecto incorpora un calendario operacional versionado en `config/calendars/YYYY.yml`, que permite declarar explícitamente los meses normales, los meses con retraso de reloj y los meses con adelanto de reloj.



\---



\## 2. Regla central



La regla central del proceso es:



```text

Cuarto de Hora es la llave operacional del cálculo.

FECHA, HORA, MINUTO y Fecha\_Medicion son campos de auditoría.

```



Esto significa que:



\* los cruces entre balance, CMg, base de compra, silver y gold se realizan por `Cuarto de Hora`;

\* la cobertura mensual se valida contra la cantidad esperada de cuartos de hora del calendario operacional;

\* los campos civiles se mantienen para trazabilidad, revisión y defensa técnica;

\* no se corrigen manualmente archivos `raw` para forzar una forma civil de hora;

\* una hora civil duplicada no implica necesariamente duplicidad operacional;

\* una hora civil faltante no implica necesariamente falta de cobertura operacional.



\---



\## 3. Ubicación de la configuración



El calendario operacional se configura en:



```text

config/calendars/YYYY.yml

```



Ejemplos:



```text

config/calendars/2025.yml

config/calendars/2026.yml

```



Estos archivos son parte de la configuración controlada del proyecto y deben versionarse en Git.



El calendario operacional no debe quedar embebido en código fuente ni depender de supuestos implícitos como `días del mes × 96` para todos los casos.



\---



\## 4. Conceptos operacionales



\### 4.1 Mes normal



Un mes normal no tiene cambio horario operacional declarado.



La cantidad esperada de cuartos de hora se calcula como:



```text

cuartos\_hora\_esperados = días\_del\_mes × 96

```



Ejemplos:



```text

Mes de 30 días:

&#x20;   30 × 96 = 2880 cuartos de hora.



Mes de 31 días:

&#x20;   31 × 96 = 2976 cuartos de hora.

```



En un mes normal, para CMg:



```text

HORA válida: 1..24

MINUTO válido: 0, 15, 30, 45

INTERVALO esperado: 15

HORA = 25: no permitida

```



\### 4.2 Mes con retraso de reloj



Un mes con retraso de reloj tiene una hora operacional adicional.



La cantidad esperada de cuartos de hora se calcula como:



```text

cuartos\_hora\_esperados = días\_del\_mes × 96 + 4

```



En estos meses, el archivo de CMg puede representar la hora adicional mediante una convención fuente como `HORA = 25`, siempre que el calendario operacional del período lo autorice.



La presencia de `HORA = 25` no debe aceptarse de manera general. Solo es válida cuando el período está explícitamente declarado como mes con retraso de reloj.



\### 4.3 Mes con adelanto de reloj



Un mes con adelanto de reloj tiene una hora operacional omitida.



La cantidad esperada de cuartos de hora se calcula como:



```text

cuartos\_hora\_esperados = días\_del\_mes × 96 - 4

```



En estos meses puede existir una hora civil ausente. Esa ausencia no debe tratarse como error si el calendario operacional declara el adelanto de reloj y la cobertura por `Cuarto de Hora` es completa respecto del total esperado.



\---



\## 5. Casos documentados



\### 5.1 Abril 2026: retraso de reloj



Abril 2026 tiene 30 días.



Base sin cambio horario:



```text

30 × 96 = 2880

```



Como el período tiene retraso de reloj, se agregan cuatro cuartos de hora:



```text

2880 + 4 = 2884

```



Configuración esperada para `202604`:



```text

periodo: 202604

tipo\_mes: mes\_con\_retraso\_reloj\_una\_hora

tipo\_evento: retraso\_reloj

ajuste\_cuartos\_hora: 4

cuartos\_base\_sin\_cambio\_horario: 2880

cuartos\_hora\_esperados: 2884

permite\_hora\_25: true

hora\_maxima\_valida\_cmg: 25

```



En este caso, `HORA = 25` en CMg es válida solo porque el calendario operacional del período lo declara.



No se debe editar el CSV raw para transformar `HORA = 25` en otra representación civil. El archivo fuente debe mantenerse intacto, y la interpretación correcta debe quedar en la configuración y en las validaciones.



\### 5.2 Mayo 2026: mes normal



Mayo 2026 tiene 31 días.



Base sin cambio horario:



```text

31 × 96 = 2976

```



Configuración esperada para `202605`:



```text

periodo: 202605

tipo\_mes: normal

tipo\_evento: null

ajuste\_cuartos\_hora: 0

cuartos\_base\_sin\_cambio\_horario: 2976

cuartos\_hora\_esperados: 2976

permite\_hora\_25: false

hora\_maxima\_valida\_cmg: 24

```



En este caso, `HORA = 25` debe seguir siendo error crítico.



\### 5.3 Septiembre 2025: adelanto de reloj



Septiembre 2025 tiene 30 días.



Base sin cambio horario:



```text

30 × 96 = 2880

```



Como el período tiene adelanto de reloj, se descuentan cuatro cuartos de hora:



```text

2880 - 4 = 2876

```



Configuración esperada para `202509`:



```text

periodo: 202509

tipo\_mes: mes\_con\_adelanto\_reloj\_una\_hora

tipo\_evento: adelanto\_reloj

ajuste\_cuartos\_hora: -4

cuartos\_base\_sin\_cambio\_horario: 2880

cuartos\_hora\_esperados: 2876

```



En este caso, la ausencia de una hora civil no debe tratarse como error si la cobertura operacional por `Cuarto de Hora` es completa contra los `2876` cuartos esperados.



\---



\## 6. Estructura conceptual del calendario



Cada archivo `config/calendars/YYYY.yml` debe definir:



```text

schema\_version

anio

zona\_horaria

cuartos\_por\_hora

minutos\_por\_cuarto

politica\_default

eventos\_cambio\_hora

periodos

```



La política por defecto aplica a meses normales. Los eventos de cambio horario declaran excepciones.



La configuración mensual resuelta debe permitir determinar, para cualquier período:



```text

periodo

anio

mes

tipo\_mes

tipo\_evento

zona\_horaria

cuartos\_base\_sin\_cambio\_horario

ajuste\_cuartos\_hora

cuartos\_hora\_esperados

validacion\_cmg

validacion\_balance

llave\_temporal\_operacional

```



\---



\## 7. Interpretación de campos temporales



\### 7.1 CMg



En el archivo de CMg, los campos temporales fuente relevantes son:



```text

FECHA

HORA

MINUTO

INTERVALO

Cuarto de Hora

```



El proyecto conserva esos campos, pero la llave operacional de cálculo es:



```text

Cuarto de Hora

```



Los campos `FECHA`, `HORA` y `MINUTO` permiten auditar la representación civil del archivo fuente, pero no deben sustituir la llave operacional.



\### 7.2 Balance valorizado



En el balance valorizado, el campo temporal civil relevante es:



```text

Fecha\_Medicion

```



El balance también contiene:



```text

Cuarto de Hora

```



La llave operacional de cálculo y cobertura es:



```text

Cuarto de Hora

```



En meses con retraso de reloj, `Fecha\_Medicion` puede repetirse para una misma hora civil. Esa repetición es aceptable solo si:



```text

1\. el calendario operacional declara retraso de reloj;

2\. los cuartos de hora son distintos;

3\. la cobertura operacional es completa;

4\. no se rompe la llave técnica definida por el proceso.

```



En meses con adelanto de reloj, puede faltar una hora civil. Esa ausencia es aceptable solo si:



```text

1\. el calendario operacional declara adelanto de reloj;

2\. la cobertura por Cuarto de Hora coincide con el total esperado;

3\. no existen brechas operacionales no justificadas.

```



\---



\## 8. Validaciones en bronze CMg



La capa bronze de CMg debe validar:



```text

1\. Existencia del archivo fuente.

2\. Encabezado completo y columnas obligatorias.

3\. Tipos mínimos convertibles.

4\. Cuarto de Hora mínimo igual a 1.

5\. Cuarto de Hora correlativo.

6\. Cuarto de Hora máximo igual al esperado por calendario operacional.

7\. MINUTO en 0, 15, 30, 45.

8\. INTERVALO igual a 15.

9\. HORA dentro del rango válido del período.

10\. HORA = 25 solo si el calendario operacional lo permite.

11\. Ausencia de duplicados por barra, tensión y Cuarto de Hora.

12\. Cobertura completa de cada barra CMg respecto de los cuartos esperados.

13\. Registro de advertencias por CMg cero o negativo cuando corresponda.

```



La validación de rango horario no debe estar fija en `1..24`. Debe resolverse desde el calendario operacional.



Regla:



```text

Mes normal:

&#x20;   HORA válida = 1..24



Mes con retraso:

&#x20;   HORA válida = 1..25, solo si el calendario lo declara



Mes con adelanto:

&#x20;   HORA válida según convención fuente observada y calendario declarado,

&#x20;   sin exigir una hora civil inexistente

```



\---



\## 9. Validaciones en bronze balance



La capa bronze de balance debe validar:



```text

1\. Existencia de archivos fuente.

2\. Encabezados completos y columnas obligatorias.

3\. Cuarto de Hora mínimo igual a 1.

4\. Cuarto de Hora correlativo.

5\. Cuarto de Hora máximo igual al esperado por calendario operacional.

6\. Ausencia de duplicados por llave técnica operacional.

7\. Cobertura de vectores contra la cantidad esperada de cuartos.

8\. Aceptación controlada de Fecha\_Medicion duplicada solo en retraso de reloj.

9\. Aceptación controlada de hora civil omitida solo en adelanto de reloj.

10\. Registro de calendario operacional en logs y manifests.

```



La llave técnica no debe cambiar a `Fecha\_Medicion`.



Regla:



```text

La repetición de Fecha\_Medicion puede ser válida.

La duplicidad de Cuarto de Hora para una misma llave técnica no es válida.

```



\---



\## 10. Validaciones en silver



La capa silver debe respetar la llave operacional definida en bronze.



En particular, la incorporación de CMg de compra debe realizarse por:



```text

periodo

cuarto\_hora

nombre\_barra\_cmg\_key

```



No debe incorporarse `FECHA`, `HORA`, `MINUTO` ni `Fecha\_Medicion` como llave de cálculo.



La cobertura mensual debe evaluarse contra:



```text

cuartos\_hora\_esperados

```



resuelto desde el calendario operacional.



\---



\## 11. Validaciones en gold y auditoría



La capa gold y la auditoría mensual deben validar que los objetos principales mantengan cobertura temporal coherente con el calendario operacional.



Los objetos críticos son:



```text

silver.base\_compra\_grupo\_15min

gold.fact\_base\_compra\_valorizada\_15min

```



Para esos objetos, la auditoría debe verificar:



```text

1\. Cuarto de Hora mínimo esperado.

2\. Cuarto de Hora máximo esperado.

3\. Cantidad de cuartos distintos.

4\. Consistencia del período.

5\. Conservación de energía y valorización entre capas.

6\. Uso de la llave operacional, no de fecha/hora civil.

```



La auditoría no debe asumir rígidamente `días × 96` como regla universal. Esa cantidad es solo la base sin cambio horario.



\---



\## 12. Evidencia en logs y manifests



Cada corrida relevante debe dejar evidencia del calendario operacional aplicado.



En los logs de bronze CMg, bronze balance, silver base compra y auditoría gold debe observarse información equivalente a:



```text

periodo: 202604

zona\_horaria: America/Santiago

tipo\_mes: mes\_con\_retraso\_reloj\_una\_hora

tipo\_evento: retraso\_reloj

cuartos\_base\_sin\_cambio\_horario: 2880

ajuste\_cuartos\_hora: 4

cuartos\_hora\_esperados: 2884

```



Para septiembre con adelanto:



```text

periodo: 202509

zona\_horaria: America/Santiago

tipo\_mes: mes\_con\_adelanto\_reloj\_una\_hora

tipo\_evento: adelanto\_reloj

cuartos\_base\_sin\_cambio\_horario: 2880

ajuste\_cuartos\_hora: -4

cuartos\_hora\_esperados: 2876

```



Los manifests JSON deben conservar la misma idea de trazabilidad: período, calendario resuelto, cantidad esperada de cuartos, validaciones ejecutadas, advertencias y estado final.



\---



\## 13. Criterio de no intervención manual de raw



Los archivos ubicados en `data/raw` no deben modificarse manualmente para corregir la forma civil de la hora.



En particular, no se debe:



```text

reemplazar HORA = 25 por HORA = 24;

duplicar o eliminar filas para forzar días de 96 cuartos;

reordenar manualmente Cuarto de Hora;

rellenar horas civiles omitidas;

eliminar horas civiles duplicadas;

editar Fecha\_Medicion para evitar duplicidad visual.

```



Si un archivo fuente presenta una convención horaria válida, esta debe modelarse en `config/calendars/YYYY.yml` y validarse en código.



La fuente se conserva intacta; la interpretación se formaliza.



\---



\## 14. Matriz de comportamiento esperado



| Tipo de mes       | Ajuste | Cuartos esperados | HORA = 25 en CMg        | Fecha\_Medicion duplicada | Hora civil omitida      |

| ----------------- | ------ | ----------------- | ----------------------- | ------------------------ | ----------------------- |

| Normal            | `0`    | `días × 96`       | No permitida            | No esperada              | No esperada             |

| Retraso de reloj  | `+4`   | `días × 96 + 4`   | Permitida si se declara | Permitida si se declara  | No esperada             |

| Adelanto de reloj | `-4`   | `días × 96 - 4`   | No esperada             | No esperada              | Permitida si se declara |



\---



\## 15. Casos validados en v0.3.0



Durante la validación de `v0.3.0` se verificaron los siguientes casos:



```text

202604:

&#x20;   mes con retraso de reloj;

&#x20;   CMg acepta HORA = 25;

&#x20;   cuartos esperados = 2884;

&#x20;   corrida completa OK.



202605:

&#x20;   mes normal;

&#x20;   HORA máxima CMg = 24;

&#x20;   cuartos esperados = 2976;

&#x20;   corrida completa OK.



202509:

&#x20;   mes con adelanto de reloj;

&#x20;   ajuste = -4;

&#x20;   cuartos esperados = 2876;

&#x20;   corrida completa OK;

&#x20;   resultado final igual al respaldo previo.



Regresión 2025:

&#x20;   202505, 202506, 202507, 202508, 202510, 202511, 202512;

&#x20;   corridas completas OK;

&#x20;   resultados finales iguales a respaldos previos.

```



El resultado de `202509` es especialmente relevante porque confirma que el calendario operacional detecta el cambio horario sin alterar el resultado final histórico validado.



\---



\## 16. Flujo recomendado de validación



Para validar un período con cambio horario:



```cmd

difcompra inspeccionar-entradas --periodo 202604

difcompra construir-bronze-periodo --periodo 202604 --overwrite

difcompra construir-silver-periodo --periodo 202604 --overwrite

difcompra construir-gold --periodo 202604 --overwrite

difcompra construir-gold-auditoria --periodo 202604 --overwrite

difcompra construir-reportes --periodo 202604 --overwrite

difcompra construir-paquete-revision --periodo 202604 --overwrite

```



Para revisar evidencia en logs:



```cmd

findstr /S /I /C:"tipo\_mes" /C:"ajuste\_cuartos\_hora" /C:"cuartos\_hora\_esperados" runs\\2026\\202604\\\*.log

```



Para septiembre 2025:



```cmd

findstr /S /I /C:"tipo\_mes" /C:"ajuste\_cuartos\_hora" /C:"cuartos\_hora\_esperados" runs\\2025\\202509\\\*.log

```



\---



\## 17. Errores que el calendario debe prevenir



El calendario operacional existe para prevenir, al menos, los siguientes errores:



```text

1\. Rechazar incorrectamente HORA = 25 en un mes con retraso de reloj.

2\. Aceptar incorrectamente HORA = 25 en un mes normal.

3\. Exigir 2880 cuartos en un mes que operacionalmente tiene 2884.

4\. Exigir 2880 cuartos en un mes que operacionalmente tiene 2876.

5\. Usar Fecha\_Medicion como llave y generar falsos duplicados.

6\. Usar fecha/hora civil como cruce con CMg.

7\. Corregir manualmente raw y perder trazabilidad.

8\. Generar reportes sin evidencia del calendario aplicado.

9\. Tratar como error una hora civil omitida por adelanto de reloj.

10\. Tratar como error una hora civil duplicada por retraso de reloj.

```



\---



\## 18. Gobierno de configuración



Los archivos `config/calendars/YYYY.yml` deben tratarse como configuración oficial del proceso.



Toda modificación debe cumplir:



```text

1\. Estar versionada en Git.

2\. Tener justificación operacional.

3\. Mantener consistencia con la zona horaria del proceso.

4\. Indicar período afectado.

5\. Indicar tipo de evento.

6\. Indicar ajuste de cuartos de hora.

7\. Indicar validaciones especiales de CMg y balance.

8\. Ser validada con tests o corrida funcional.

9\. No modificar archivos raw.

```



No deben incorporarse cambios de calendario directamente en código fuente salvo que correspondan a mejoras generales del motor de resolución de calendario.



\---



\## 19. Reglas de revisión técnica



Al revisar un mes con cambio horario, verificar:



```text

1\. Que el período esté declarado en config/calendars/YYYY.yml.

2\. Que el tipo de mes sea correcto.

3\. Que el ajuste de cuartos sea correcto.

4\. Que el total esperado de cuartos coincida con la corrida.

5\. Que CMg no tenga rechazo indebido por HORA = 25.

6\. Que balance no use Fecha\_Medicion como llave.

7\. Que silver incorpore CMg por Cuarto de Hora.

8\. Que gold audite cobertura contra calendario operacional.

9\. Que logs y manifests dejen evidencia.

10\. Que el Excel de revisión final no incluya artefactos técnicos innecesarios.

```



\---



\## 20. Glosario específico



| Término                  | Definición                                                                                                                                                |

| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------- |

| Calendario operacional   | Configuración versionada que define la cantidad esperada de cuartos de hora de cada período y las reglas especiales de cambio horario.                    |

| Cuarto de Hora           | Índice operacional correlativo del período mensual. Es la llave temporal de cálculo.                                                                      |

| Tiempo civil             | Representación de fecha y hora en campos como `FECHA`, `HORA`, `MINUTO` o `Fecha\_Medicion`.                                                               |

| Mes normal               | Mes sin cambio horario declarado; su cantidad esperada de cuartos es `días × 96`.                                                                         |

| Retraso de reloj         | Evento en que el período contiene una hora adicional; se modela como `+4` cuartos de hora.                                                                |

| Adelanto de reloj        | Evento en que el período contiene una hora menos; se modela como `-4` cuartos de hora.                                                                    |

| HORA = 25                | Convención fuente válida solo cuando el calendario operacional declara un mes con retraso de reloj y la política de CMg lo permite.                       |

| Fecha\_Medicion duplicada | Repetición de una hora civil en balance. Puede ser válida en un mes con retraso de reloj si los cuartos de hora son distintos.                            |

| Hora civil omitida       | Hora que no aparece por adelanto de reloj. Puede ser válida si el calendario operacional declara el evento y la cobertura por cuarto de hora es completa. |



\---



\## 21. Resumen técnico



El calendario operacional formaliza el tratamiento de tiempo en el proceso de Diferencias por Compra.



La decisión técnica principal es mantener `Cuarto de Hora` como llave operacional y conservar los campos civiles como evidencia de auditoría. Esta separación permite procesar correctamente meses con cambio horario sin alterar archivos fuente, sin parches manuales y sin supuestos rígidos de `96` cuartos por día para todos los períodos.



Con `v0.3.0`, el proyecto soporta explícitamente:



```text

meses normales;

meses con retraso de reloj;

meses con adelanto de reloj;

HORA = 25 en CMg cuando corresponde;

horas civiles duplicadas en balance cuando corresponde;

horas civiles omitidas cuando corresponde;

auditoría de cobertura temporal basada en configuración operacional.

```



La implementación preserva trazabilidad, reproducibilidad y defensa técnica del cálculo mensual.



