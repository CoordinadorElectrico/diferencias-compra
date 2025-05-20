import os
import logging
import zipfile
from pathlib import Path
from datetime import datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
import urllib3
from config.loader import cargar_config

# ────────────────────────────────────────────
# Seguridad corporativa: desactivar warnings SSL
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ────────────────────────────────────────────
# Tabla meses en español
MESES_ES = {
    1: "enero",  2: "febrero", 3: "marzo",    4: "abril",
    5: "mayo",   6: "junio",   7: "julio",    8: "agosto",
    9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre"
}

# ────────────────────────────────────────────
def url_pagina_mes(cfg: dict) -> str:
    """Devuelve la URL HTML que contiene los botones de descarga."""
    a = cfg["descarga"]["anio_objetivo"]
    m = cfg["descarga"]["mes_objetivo"]
    t = cfg["descarga"]["tipo_informe"]      # “definitivo” o “preliminar”
    mes_es = MESES_ES[m]
    base = ("https://www.coordinador.cl/mercados/documentos/transferencias-economicas/"
            "antecedentes-de-calculo-para-las-transferencias-economicas/")
    return (f"{base}{a}-antecedentes-de-calculo-para-las-transferencias-economicas/"
            f"{mes_es}-{t}-{a}-antecedentes-de-calculo-para-las-transferencias-economicas/")

def obtener_url_zip(cfg: dict) -> str:
    """Rastrea la página y localiza el <a> cuyo href contiene 03-Bases-de-Datos*.zip"""
    pagina = url_pagina_mes(cfg)
    logging.info(f"🌐 Analizando página HTML: {pagina}")

    resp = requests.get(pagina, timeout=30, verify=False)
    resp.raise_for_status()

    soup   = BeautifulSoup(resp.text, "lxml")
    #soup = BeautifulSoup(resp.text, "html.parser")  # parser estándar incluido en la librería estándar


    patron = cfg["descarga"]["nombre_zip"].lower()        # “03-bases-de-datos”

    for enlace in soup.find_all("a", href=True):
        href  = enlace["href"]
        texto = enlace.get_text(" ", strip=True).lower()
        if patron in href.lower() or patron in texto:
            zip_url = urljoin(pagina, href)               # resuelve href relativo
            logging.info(f"✅ ZIP localizado: {zip_url}")
            return zip_url

    raise FileNotFoundError(f"No se encontró ningún enlace ZIP que contenga '{patron}'")

def descargar_y_extraer(cfg: dict) -> None:
    zip_url = obtener_url_zip(cfg)
    nombre_zip = Path(zip_url).name

    tmp_dir   = Path("temp"); tmp_dir.mkdir(exist_ok=True)
    dst_dir   = Path(cfg["descarga"]["carpeta_destino"])/cfg["descarga"]["subcarpeta"]
    ruta_zip  = tmp_dir / nombre_zip

    logging.info(f"📥 Descargando ZIP… ({zip_url})")
    r = requests.get(zip_url, stream=True, timeout=120, verify=False)
    r.raise_for_status()

    with open(ruta_zip, "wb") as f:
        for chunk in r.iter_content(chunk_size=8192):
            if chunk: f.write(chunk)
    logging.info(f"✅ ZIP guardado en {ruta_zip}")

    dst_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ruta_zip, "r") as z:
        z.extractall(dst_dir)
    logging.info(f"📂 Extraído en {dst_dir}")

# ────────────────────────────────────────────
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s",
                        handlers=[
                            logging.FileHandler("logs/descarga_informes.log", encoding="utf-8"),
                            logging.StreamHandler()
                        ])
    cfg = cargar_config()
    try:
        descargar_y_extraer(cfg)
        logging.info("🏁 Descarga & extracción completada con éxito")
    except Exception as e:
        logging.error(f"💥 Proceso abortado: {e}")
