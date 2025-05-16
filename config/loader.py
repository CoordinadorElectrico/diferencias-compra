import yaml
from pathlib import Path

def cargar_config(ruta_config: str = "config/config.yaml") -> dict:
    ruta = Path(ruta_config)
    if not ruta.exists():
        raise FileNotFoundError(f"❌ Archivo de configuración no encontrado: {ruta}")
    with open(ruta, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    return config

# Test
if __name__ == "__main__":
    cfg = cargar_config()
    print("✅ Configuración cargada con éxito")
    print(cfg)