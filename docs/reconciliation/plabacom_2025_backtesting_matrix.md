| Período | Estado pipeline | Reporte generado | Revisión manual               | Conciliación           | Observaciones                                                                                     |

| ------- | --------------- | ---------------- | ----------------------------- | ---------------------- | ------------------------------------------------------------------------------------------------- |

| 202512  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Caso piloto validado                                                                              |

| 202511  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Validación preliminar completada                                                                  |

| 202510  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Validación preliminar completada                                                                  |

| 202509  | OK              | OK               | Preliminar OK con observación | Pendiente detalle fino | Diferencias mayores que otros meses; posible efecto de cambio de hora o criterio manual histórico |

| 202508  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Validación preliminar completada                                                                  |

| 202507  | OK              | OK               | Preliminar OK                 | Pendiente detalle fino | Se ajustó configuración mensual por nombre distinto del archivo CMg                               |

| 202506  | Pendiente       | Pendiente        | Pendiente                     | Pendiente              |                                                                                                   |

| 202505  | Pendiente       | Pendiente        | Pendiente                     | Pendiente              |                                                                                                   |





\## Nota de validación 202507-202509



Los períodos `202507`, `202508` y `202509` fueron ejecutados correctamente de punta a punta: bronze, silver, gold y reportes.



Durante la validación se ajustó `config/periods/202507.yml`, debido a que el archivo mensual de CMg tenía un nombre distinto al esperado inicialmente.



Los resultados de `202507` y `202508` se observan muy cercanos al cálculo de referencia. Para `202509` se observan diferencias mayores que en los otros meses del segundo semestre; preliminarmente se sospecha que podrían estar asociadas al cambio de hora del período o a diferencias metodológicas del cálculo manual histórico. No se identificó un error crítico del pipeline durante la ejecución.



