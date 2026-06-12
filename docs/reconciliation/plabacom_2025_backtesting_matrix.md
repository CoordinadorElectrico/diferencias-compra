| Período | Estado pipeline | Reporte generado | Revisión manual               | Conciliación           | Observaciones                                                                                     |

| ------- | --------------- | ---------------- | ----------------------------- | ---------------------- | ------------------------------------------------------------------------------------------------- |

| 202512  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Caso piloto validado                                                                              |

| 202511  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Validación preliminar completada                                                                  |

| 202510  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Validación preliminar completada                                                                  |

| 202509  | OK              | OK               | Preliminar OK con observación | Pendiente detalle fino | Diferencias mayores que otros meses; posible efecto de cambio de hora o criterio manual histórico |

| 202508  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Validación preliminar completada                                                                  |

| 202507  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Se ajustó configuración mensual por nombre distinto del archivo CMg                               |

| 202506 | OK | OK | Preliminar OK | Pendiente detalle fino | Se completó mapping 2025S1 para barras faltantes; resultado muy cercano al cálculo de referencia |

| 202505 | OK | OK | Preliminar OK | Pendiente detalle fino | Validación preliminar completada; resultado muy cercano al cálculo de referencia |





\## Nota de validación 202507-202509



Los períodos `202507`, `202508` y `202509` fueron ejecutados correctamente de punta a punta: bronze, silver, gold y reportes.



Durante la validación se ajustó `config/periods/202507.yml`, debido a que el archivo mensual de CMg tenía un nombre distinto al esperado inicialmente.



Los resultados de `202507` y `202508` se observan muy cercanos al cálculo de referencia. Para `202509` se observan diferencias mayores que en los otros meses del segundo semestre; preliminarmente se sospecha que podrían estar asociadas al cambio de hora del período o a diferencias metodológicas del cálculo manual histórico. No se identificó un error crítico del pipeline durante la ejecución.



## Nota general sobre auditoría gold

Durante las validaciones históricas se observa advertencia `gold.base_fact.valores_atipicos` asociada a registros con energía cero o negativa en la base granular.

Esta advertencia no se considera un error crítico del pipeline, dado que en el balance regulado pueden existir retiros negativos por microgeneración, PMGD, cambios de alimentador u otros ajustes propios del balance de distribución. La advertencia se mantiene como control informativo/conservador y no bloquea la validación cuando los cuadres principales, el pipeline gold y los reportes finalizan correctamente.

## Nota general sobre normalización de distribuidoras

Durante la revisión de reportes se observó que algunos nombres de distribuidoras provenientes del archivo anual de contratos presentan variantes de formato, por ejemplo mayúsculas/minúsculas o denominaciones equivalentes. Esta situación no invalida los cálculos totales, pero puede separar indebidamente agregaciones en la hoja `Distribuidoras`.

Se deja identificado como mejora transversal: incorporar una dimensión o diccionario de distribuidoras canónicas, preservando el texto original del contrato y usando el nombre normalizado para agrupaciones gold y reportes.