# 🧮 Proyecto: Diferencias por Compra

Este proyecto implementa una solución profesional, automatizada y trazable para el cálculo de **Diferencias por Compra** en contratos de suministro regulado en el mercado eléctrico chileno, conforme a los lineamientos del Coordinador Eléctrico Nacional.

---

## 📁 Estructura de carpetas

- `src/` → Código principal modularizado (`descargar_informes.py`, procesamiento, validaciones)
- `config/` → Archivos de configuración (`config.yaml`, `loader.py`)
- `scripts/` → Scripts auxiliares para tareas ETL o transformación puntual
- `dags/` → DAGs de Apache Airflow para orquestación futura de procesos
- `data/raw/` → Datos fuente crudos (CSV, ZIP, XLSX)
- `data/processed/` → Datos ya transformados, validados y listos para uso
- `docs/` → Documentación técnica del proyecto
- `logs/` → Bitácoras de procesos automáticos
- `temp/` → Archivos temporales como ZIP descargados

---

## ⚙️ Requisitos técnicos

```bash
Python >= 3.10
pip >= 22
````

### 📦 Dependencias confirmadas (ejemplos)

* `requests`
* `beautifulsoup4`
* `lxml`
* `pyyaml`
* `sqlalchemy`
* `psycopg2-binary`
* `python-dotenv`

---

## 🚀 Instrucciones de uso

### 1. Clonar y configurar el entorno

```bash
git clone git@github.com:CoordinadorElectrico/calc_diferencias_compra.git
cd calc_diferencias_compra
python -m venv .venv
.venv\Scripts\activate           # En Windows
pip install -r requirements.txt
```

---

### 2. Ejecutar scripts de automatización

**Descargar archivo BADX (03-Bases-de-Datos):**

```bash
python -m src.descargar_informes
```

> ⚠️ Es importante usar `python -m` para garantizar que los imports funcionen correctamente
> dentro del entorno modular del proyecto. No ejecutar el archivo directamente.

El script:

* Detecta la URL real del informe en el sitio del Coordinador
* Descarga automáticamente el archivo ZIP correspondiente al mes/año configurado
* Extrae el CSV desde la carpeta `04 Valorizado` a `data/raw/valorizado/`
* Registra todo en `logs/descarga_informes.log`

---

## 📌 Estado del proyecto

* 🔄 Versión 1.0 en desarrollo (`feature/03-descarga-badx`)
* ✅ Paso 01: estructura base creada
* ✅ Paso 02: configuración YAML + esquema inicial de base de datos (SQLAlchemy)
* ✅ Paso 03: descarga automatizada del informe BADX
* 🔜 Paso 04: extracción, limpieza y validación del CSV valorizado

---

## 👤 Autor principal

**Alvaro Arteaga**
Departamento Balance y Cargos de Distribución
Coordinador Eléctrico Nacional, Chile

---