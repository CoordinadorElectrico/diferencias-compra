# 🧮 Proyecto: Diferencias por Compra

Este proyecto implementa una solución profesional, automatizada y trazable para el cálculo de **Diferencias por Compra** en contratos de suministro regulado en el mercado eléctrico chileno, conforme a los lineamientos del Coordinador Eléctrico Nacional.

## 📁 Estructura de carpetas

- `src/` → Código principal modularizado
- `config/` → Archivos de configuración (.env, parámetros, rutas)
- `scripts/` → Scripts auxiliares para tareas repetitivas o ETL
- `dags/` → DAGs de Apache Airflow para orquestación de procesos
- `data/raw/` → Datos fuente crudos (CSV, ZIP, etc.)
- `data/processed/` → Datos ya transformados, validados y listos para uso
- `docs/` → Documentación técnica del proyecto

## ⚙️ Requisitos básicos

```bash
Python >= 3.10
pip
````

## 🚀 Primeros pasos

```bash
git clone git@github.com:CoordinadorElectrico/calc_diferencias_compra.git
cd calc_diferencias_compra
python -m venv .venv
.venv\Scripts\activate      # En Windows
pip install -r requirements.txt
```

## 📌 Estado actual

Versión 1.0 en desarrollo (`feature/01-estructura-base`).
Estructura y dependencias base listas.

---