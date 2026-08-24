import argparse
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.review.report import build_review_report


def _direct_legacy_execution_marker() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "entrypoint": "direct_legacy",
        "complete": False,
        "message": (
            "Paquete construido mediante comandos directos anteriores al dispatcher; "
            "no existe una selección integral de pipeline registrada para esta ejecución."
        ),
    }


DEFAULT_REVIEW_REPORT_FILENAME_TEMPLATE = (
    "reporte_diferencias_compra_{periodo}_revision.xlsx"
)
DEFAULT_MANIFEST_FILENAME_TEMPLATE = "manifest_revision_{periodo}.json"
DEFAULT_CHECKSUMS_FILENAME_TEMPLATE = "checksums_sha256_{periodo}.txt"
DEFAULT_README_FILENAME_TEMPLATE = "README_revision_{periodo}.txt"

STANDARD_PACKAGE_FILES = (
    "review_report_excel",
    "manifest",
    "checksums",
    "readme",
)

ALLOWED_PACKAGE_SUFFIXES = {
    ".xlsx",
    ".json",
    ".txt",
}

FORBIDDEN_PACKAGE_SUFFIXES = {
    ".duckdb",
    ".wal",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".parquet",
    ".log",
    ".tmp",
    ".bak",
}

FORBIDDEN_PACKAGE_NAMES = {
    "warehouse",
    "data",
    "runs",
    "logs",
    "scratch",
    "__pycache__",
}


@dataclass(frozen=True)
class ReviewPackageCheck:
    name: str
    category: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class ReviewPackageArtifact:
    logical_name: str
    path: str
    format: str
    size_bytes: int
    size_human: str
    sha256: str
    description: str


class ReviewPackageBuilder:
    """
    Construye el paquete mensual subible de revisión.

    El paquete es el artefacto de publicación/revisión. No copia la DuckDB
    interna mensual ni archivos de trabajo. La DuckDB interna queda como motor
    de cálculo y respaldo técnico reproducible.

    Contenido estándar:
    - Reporte Excel de revisión.
    - Manifest JSON.
    - Checksums SHA-256.
    - README TXT.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        output_dir: Path | None = None,
        overwrite: bool = False,
        verbose: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root

        self.output_dir = output_dir
        self.overwrite = overwrite
        self.verbose = verbose

        self.checks: list[ReviewPackageCheck] = []
        self.artifacts: list[ReviewPackageArtifact] = []
        self.excel_report_payload: dict[str, Any] | None = None

    def progress(self, message: str) -> None:
        if self.verbose:
            timestamp = datetime.now().strftime("%H:%M:%S")
            print(f"[{timestamp}] {message}", flush=True)

    def add_check(
        self,
        name: str,
        category: str,
        severity: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            ReviewPackageCheck(
                name=name,
                category=category,
                severity=severity,
                status=status,
                message=message,
                details=details or {},
            )
        )

    def has_critical_errors(self) -> bool:
        return any(
            check.status == "fail" and check.severity == "critical"
            for check in self.checks
        )

    def package_dir(self) -> Path:
        if self.output_dir:
            return self.output_dir

        return (
            self.root
            / "publish"
            / "monthly"
            / str(self.anio)
            / self.periodo
        )

    def report_path(self) -> Path:
        return self.package_dir() / DEFAULT_REVIEW_REPORT_FILENAME_TEMPLATE.format(
            periodo=self.periodo
        )

    def manifest_path(self) -> Path:
        return self.package_dir() / DEFAULT_MANIFEST_FILENAME_TEMPLATE.format(
            periodo=self.periodo
        )

    def checksums_path(self) -> Path:
        return self.package_dir() / DEFAULT_CHECKSUMS_FILENAME_TEMPLATE.format(
            periodo=self.periodo
        )

    def readme_path(self) -> Path:
        return self.package_dir() / DEFAULT_README_FILENAME_TEMPLATE.format(
            periodo=self.periodo
        )

    def internal_database_path(self) -> Path:
        return (
            self.root
            / "warehouse"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / f"diferencias_compra_{self.periodo}.duckdb"
        )

    def bronze_balance_path(self) -> Path:
        return (
            self.root
            / "data"
            / "bronze"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "balance_valorizado_regulado_15min.parquet"
        )

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def human_size(self, size_bytes: int) -> str:
        value = float(size_bytes)
        units = ["B", "KB", "MB", "GB", "TB"]

        for unit in units:
            if value < 1024 or unit == units[-1]:
                if unit == "B":
                    return f"{int(value)} {unit}"
                return f"{value:.2f} {unit}"
            value = value / 1024

        return f"{size_bytes} B"

    def sha256_file(self, path: Path) -> str:
        hasher = hashlib.sha256()

        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                hasher.update(chunk)

        return hasher.hexdigest()

    def validate_output_policy(self) -> None:
        targets = [
            self.report_path(),
            self.manifest_path(),
            self.checksums_path(),
            self.readme_path(),
        ]

        existing = [path for path in targets if path.exists()]

        if existing and not self.overwrite:
            self.add_check(
                name="review.package.overwrite_policy",
                category="outputs",
                severity="critical",
                status="fail",
                message="Existen archivos del paquete y no se indicó overwrite.",
                details={
                    "existing_files": [
                        self.relative_path(path) for path in existing
                    ]
                },
            )
            return

        self.add_check(
            name="review.package.overwrite_policy",
            category="outputs",
            severity="info",
            status="ok",
            message="Política de salida validada.",
            details={
                "output_dir": self.relative_path(self.package_dir()),
                "overwrite": self.overwrite,
            },
        )

    def remove_existing_package_files(self) -> None:
        if not self.overwrite:
            return

        for path in [
            self.report_path(),
            self.manifest_path(),
            self.checksums_path(),
            self.readme_path(),
        ]:
            if path.exists():
                path.unlink()

    def validate_internal_sources(self) -> None:
        internal_db = self.internal_database_path()
        bronze_balance = self.bronze_balance_path()

        if not internal_db.exists():
            self.add_check(
                name="review.package.internal_database.exists",
                category="inputs",
                severity="critical",
                status="fail",
                message="No existe la DuckDB interna mensual.",
                details={"path": str(internal_db)},
            )
        else:
            self.add_check(
                name="review.package.internal_database.exists",
                category="inputs",
                severity="info",
                status="ok",
                message="Existe la DuckDB interna mensual.",
                details={"path": self.relative_path(internal_db)},
            )

        if not bronze_balance.exists():
            self.add_check(
                name="review.package.bronze_balance.exists",
                category="inputs",
                severity="critical",
                status="fail",
                message="No existe el parquet bronze de balance valorizado regulado.",
                details={"path": str(bronze_balance)},
            )
        else:
            self.add_check(
                name="review.package.bronze_balance.exists",
                category="inputs",
                severity="info",
                status="ok",
                message="Existe el parquet bronze de balance valorizado regulado.",
                details={"path": self.relative_path(bronze_balance)},
            )

    def register_artifact(
        self,
        logical_name: str,
        path: Path,
        description: str,
    ) -> None:
        if not path.exists():
            return

        suffix = path.suffix.lower().lstrip(".")
        size_bytes = path.stat().st_size

        self.artifacts.append(
            ReviewPackageArtifact(
                logical_name=logical_name,
                path=self.relative_path(path),
                format=suffix,
                size_bytes=size_bytes,
                size_human=self.human_size(size_bytes),
                sha256=self.sha256_file(path),
                description=description,
            )
        )

    def validate_file_exists(
        self,
        name: str,
        path: Path,
        severity: str = "critical",
    ) -> None:
        if not path.exists():
            self.add_check(
                name=name,
                category="outputs",
                severity=severity,
                status="fail",
                message="No existe el archivo esperado.",
                details={"path": self.relative_path(path)},
            )
            return

        if path.stat().st_size <= 0:
            self.add_check(
                name=name,
                category="outputs",
                severity=severity,
                status="fail",
                message="El archivo esperado existe, pero está vacío.",
                details={"path": self.relative_path(path)},
            )
            return

        self.add_check(
            name=name,
            category="outputs",
            severity="info",
            status="ok",
            message="Archivo generado correctamente.",
            details={
                "path": self.relative_path(path),
                "size_bytes": path.stat().st_size,
                "size_human": self.human_size(path.stat().st_size),
            },
        )

    def build_excel_report(self) -> None:
        self.progress("Construyendo reporte Excel de revisión...")

        self.excel_report_payload = build_review_report(
            periodo=self.periodo,
            root=self.root,
            output_path=self.report_path(),
            overwrite=self.overwrite,
            verbose=self.verbose,
        )

        summary = self.excel_report_payload.get("summary", {})

        if summary.get("status") != "ok":
            self.add_check(
                name="review.package.report_build",
                category="report",
                severity="critical",
                status="fail",
                message="Falló la construcción del reporte Excel de revisión.",
                details={"report_summary": summary},
            )
            return

        self.add_check(
            name="review.package.report_build",
            category="report",
            severity="info",
            status="ok",
            message="Reporte Excel de revisión construido correctamente.",
            details={"report_summary": summary},
        )

    def readme_text(self) -> str:
        generated_at = datetime.now().isoformat(timespec="seconds")

        return f"""PAQUETE DE REVISIÓN - DIFERENCIAS POR COMPRA
=================================================

Proceso: Diferencias por Compra
Período: {self.periodo}
Año: {self.anio}
Mes: {self.mes}
Fecha de generación: {generated_at}

1. CONTENIDO DEL PAQUETE
------------------------

Este paquete contiene los archivos oficiales de revisión generados para el período:

- {self.report_path().name}
  Reporte Excel de revisión con resultados, MCYF procesado, asociaciones,
  parámetros, revisión de retiros y auditoría resumida.

- {self.manifest_path().name}
  Manifest técnico del paquete, con metadata de generación, fuentes internas
  utilizadas y detalle de artefactos.

- {self.checksums_path().name}
  Checksums SHA-256 para verificar integridad de los archivos.

- {self.readme_path().name}
  Este archivo de descripción.

2. ALCANCE
----------

El archivo principal para revisión externa es el Excel de revisión.

La DuckDB interna mensual del proceso se mantiene como motor de cálculo,
respaldo técnico y fuente reproducible interna. No se incluye dentro de este
paquete para evitar publicar objetos internos, logs, staging, rutas técnicas,
capas de cálculo completas o archivos excesivamente pesados que no forman parte
del entregable mensual estándar.

3. FUENTES INTERNAS UTILIZADAS
------------------------------

Las fuentes internas usadas para generar este paquete fueron:

- DuckDB interna mensual:
  {self.relative_path(self.internal_database_path())}

- Balance valorizado regulado 15-min:
  {self.relative_path(self.bronze_balance_path())}

- MCYF procesado:
  silver.contratos_regulados_prorrata_mensual

- Resultados y auditoría:
  gold.* y audit.* de la DuckDB interna mensual.

4. QUÉ NO CONTIENE
------------------

Este paquete no contiene:

- DuckDB interna mensual.
- Esquemas raw, bronze, silver o gold completos.
- Logs de ejecución.
- Runs internos.
- Archivos staging.
- Archivos scratch.
- Parquets auxiliares.
- Bases temporales.

5. VERIFICACIÓN DE INTEGRIDAD
-----------------------------

Para verificar los archivos, comparar los valores SHA-256 del archivo:

{self.checksums_path().name}

En Windows se puede usar:

certutil -hashfile "{self.report_path().name}" SHA256

6. TRAZABILIDAD
---------------

El proceso de cálculo queda respaldado internamente por la DuckDB mensual del
warehouse. El paquete de revisión mantiene el formato subible, liviano y
controlado, con manifest y checksums para trazabilidad de publicación.
"""

    def write_readme(self) -> None:
        self.progress("Escribiendo README del paquete...")

        path = self.readme_path()
        path.write_text(self.readme_text(), encoding="utf-8")

        self.validate_file_exists(
            name="review.package.readme.exists",
            path=path,
        )

    def manifest_payload(self) -> dict[str, Any]:
        report_summary = {}
        report_sheets = []
        report_checks = []

        if self.excel_report_payload:
            report_summary = self.excel_report_payload.get("summary", {})
            report_sheets = self.excel_report_payload.get("sheets", [])
            report_checks = self.excel_report_payload.get("checks", [])

        generated_at = datetime.now().isoformat(timespec="seconds")

        artifact_candidates = [
            (
                "review_report_excel",
                self.report_path(),
                "Reporte Excel subible de revisión.",
            ),
            (
                "readme",
                self.readme_path(),
                "README del paquete de revisión.",
            ),
        ]

        artifacts = []

        for logical_name, path, description in artifact_candidates:
            if path.exists():
                artifacts.append(
                    {
                        "logical_name": logical_name,
                        "path": self.relative_path(path),
                        "format": path.suffix.lower().lstrip("."),
                        "size_bytes": path.stat().st_size,
                        "size_human": self.human_size(path.stat().st_size),
                        "sha256": self.sha256_file(path),
                        "description": description,
                    }
                )

        return {
            "package": {
                "type": "review_package",
                "process": "Diferencias por Compra",
                "periodo": self.periodo,
                "anio": self.anio,
                "mes": self.mes,
                "generated_at": generated_at,
                "output_dir": self.relative_path(self.package_dir()),
                "status": "ok",
            },
            "publication_policy": {
                "standard_delivery_artifact": "Excel de revisión",
                "internal_engine": "DuckDB mensual interna",
                "internal_duckdb_included": False,
                "reason": (
                    "La DuckDB mensual interna es motor de cálculo y respaldo técnico. "
                    "No se incluye en el paquete estándar porque contiene objetos internos "
                    "y puede crecer de forma excesiva para publicación mensual."
                ),
                "on_demand_detail_policy": (
                    "Ante observaciones específicas, el detalle puede extraerse "
                    "desde la DuckDB interna mensual bajo alcance controlado."
                ),
            },
            "source_references": {
                "internal_monthly_duckdb": self.relative_path(
                    self.internal_database_path()
                ),
                "bronze_balance_parquet": self.relative_path(
                    self.bronze_balance_path()
                ),
                "mcyf_processed_object": (
                    "silver.contratos_regulados_prorrata_mensual"
                ),
                "gold_result_objects": [
                    "gold.vw_resultado_por_contrato",
                    "gold.vw_detalle_contrato_15min",
                    "gold.vw_resultado_por_sistema",
                    "gold.vw_resultado_por_grupo_balance",
                    "gold.vw_resultado_por_barra_retiro",
                    "gold.vw_resultado_por_distribuidora",
                    "gold.fact_base_compra_valorizada_15min",
                ],
                "audit_objects": [
                    "audit.audit_resumen_gold",
                    "audit.audit_cuadres_gold",
                ],
            },
            "execution_provenance": _direct_legacy_execution_marker(),
            "report_summary": report_summary,
            "report_sheets": report_sheets,
            "report_checks": report_checks,
            "artifacts": artifacts,
            "excluded_from_package": [
                "warehouse/**/*.duckdb",
                "data/raw/**",
                "data/bronze/**",
                "data/silver/**",
                "data/gold/**",
                "runs/**",
                "logs/**",
                "scratch/**",
                "*.parquet",
                "*.duckdb",
                "*.wal",
                "*.log",
                "*.tmp",
            ],
        }

    def write_manifest(self) -> None:
        self.progress("Escribiendo manifest JSON...")

        path = self.manifest_path()
        payload = self.manifest_payload()

        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        self.validate_file_exists(
            name="review.package.manifest.exists",
            path=path,
        )

    def write_checksums(self) -> None:
        self.progress("Escribiendo checksums SHA-256...")

        path = self.checksums_path()

        files_to_hash = [
            self.report_path(),
            self.manifest_path(),
            self.readme_path(),
        ]

        lines = []

        for file_path in files_to_hash:
            if file_path.exists():
                lines.append(
                    f"{self.sha256_file(file_path)}  "
                    f"{self.relative_path(file_path)}"
                )

        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        self.validate_file_exists(
            name="review.package.checksums.exists",
            path=path,
        )

    def register_package_artifacts(self) -> None:
        self.artifacts.clear()

        self.register_artifact(
            logical_name="review_report_excel",
            path=self.report_path(),
            description="Reporte Excel subible de revisión.",
        )
        self.register_artifact(
            logical_name="manifest",
            path=self.manifest_path(),
            description="Manifest JSON del paquete de revisión.",
        )
        self.register_artifact(
            logical_name="checksums",
            path=self.checksums_path(),
            description="Checksums SHA-256 del paquete de revisión.",
        )
        self.register_artifact(
            logical_name="readme",
            path=self.readme_path(),
            description="README del paquete de revisión.",
        )

    def validate_package_cleanliness(self) -> None:
        self.progress("Validando limpieza del paquete...")

        package_dir = self.package_dir()

        if not package_dir.exists():
            self.add_check(
                name="review.package.cleanliness",
                category="outputs",
                severity="critical",
                status="fail",
                message="No existe la carpeta del paquete.",
                details={"package_dir": self.relative_path(package_dir)},
            )
            return

        forbidden_files = []
        forbidden_dirs = []

        for path in package_dir.rglob("*"):
            if path.is_dir():
                if path.name.lower() in FORBIDDEN_PACKAGE_NAMES:
                    forbidden_dirs.append(self.relative_path(path))
                continue

            suffix = path.suffix.lower()

            if suffix in FORBIDDEN_PACKAGE_SUFFIXES:
                forbidden_files.append(self.relative_path(path))

        if forbidden_dirs or forbidden_files:
            self.add_check(
                name="review.package.cleanliness",
                category="outputs",
                severity="critical",
                status="fail",
                message="El paquete contiene archivos o carpetas que no deben subirse.",
                details={
                    "forbidden_dirs": forbidden_dirs,
                    "forbidden_files": forbidden_files,
                },
            )
            return

        expected_paths = {
            self.report_path().resolve(),
            self.manifest_path().resolve(),
            self.checksums_path().resolve(),
            self.readme_path().resolve(),
        }

        extra_allowed_files = []
        unexpected_files = []

        for path in package_dir.iterdir():
            if not path.is_file():
                continue

            resolved = path.resolve()

            if resolved in expected_paths:
                continue

            if path.suffix.lower() in ALLOWED_PACKAGE_SUFFIXES:
                extra_allowed_files.append(self.relative_path(path))
            else:
                unexpected_files.append(self.relative_path(path))

        if unexpected_files:
            self.add_check(
                name="review.package.unexpected_files",
                category="outputs",
                severity="critical",
                status="fail",
                message="Existen archivos no esperados en la carpeta del paquete.",
                details={"unexpected_files": unexpected_files},
            )
            return

        if extra_allowed_files:
            self.add_check(
                name="review.package.extra_allowed_files",
                category="outputs",
                severity="warning",
                status="warning",
                message=(
                    "Existen archivos adicionales permitidos por extensión, "
                    "pero no forman parte del paquete estándar."
                ),
                details={"extra_allowed_files": extra_allowed_files},
            )
        else:
            self.add_check(
                name="review.package.cleanliness",
                category="outputs",
                severity="info",
                status="ok",
                message="El paquete no contiene bases, logs, parquets ni basura técnica.",
                details={},
            )

    def validate_final_artifacts(self) -> None:
        self.validate_file_exists(
            name="review.package.report.exists",
            path=self.report_path(),
        )
        self.validate_file_exists(
            name="review.package.manifest.final_exists",
            path=self.manifest_path(),
        )
        self.validate_file_exists(
            name="review.package.checksums.final_exists",
            path=self.checksums_path(),
        )
        self.validate_file_exists(
            name="review.package.readme.final_exists",
            path=self.readme_path(),
        )

    def build(self) -> dict[str, Any]:
        started_at = datetime.now()

        self.progress("Iniciando construcción de paquete mensual de revisión...")
        self.progress(f"Período: {self.periodo}")
        self.progress(f"Salida: {self.package_dir()}")

        self.validate_internal_sources()
        self.validate_output_policy()

        if self.has_critical_errors():
            return self.build_payload(started_at)

        self.package_dir().mkdir(parents=True, exist_ok=True)
        self.remove_existing_package_files()

        if self.has_critical_errors():
            return self.build_payload(started_at)

        self.build_excel_report()

        if self.has_critical_errors():
            return self.build_payload(started_at)

        self.write_readme()
        self.write_manifest()
        self.write_checksums()
        self.register_package_artifacts()
        self.validate_final_artifacts()
        self.validate_package_cleanliness()

        return self.build_payload(started_at)

    def build_payload(self, started_at: datetime) -> dict[str, Any]:
        finished_at = datetime.now()

        critical_errors = sum(
            1
            for check in self.checks
            if check.status == "fail" and check.severity == "critical"
        )
        warnings = sum(
            1
            for check in self.checks
            if check.status == "warning" or check.severity == "warning"
        )

        status = "fail" if critical_errors > 0 else "ok"

        return {
            "summary": {
                "status": status,
                "periodo": self.periodo,
                "anio": self.anio,
                "mes": self.mes,
                "started_at": started_at.isoformat(timespec="seconds"),
                "finished_at": finished_at.isoformat(timespec="seconds"),
                "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
                "critical_errors": critical_errors,
                "warnings": warnings,
                "checks": len(self.checks),
                "artifacts": len(self.artifacts),
                "output_dir": self.relative_path(self.package_dir()),
                "report_path": self.relative_path(self.report_path()),
                "manifest_path": self.relative_path(self.manifest_path()),
                "checksums_path": self.relative_path(self.checksums_path()),
                "readme_path": self.relative_path(self.readme_path()),
            },
            "checks": [asdict(check) for check in self.checks],
            "artifacts": [asdict(artifact) for artifact in self.artifacts],
            "excel_report": self.excel_report_payload,
        }



def _resolve_package_report_path(root: Path, value: Any) -> Path:
    path = Path(str(value))
    return path if path.is_absolute() else root / path


def _sha256_path(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _human_size_bytes(size_bytes: int) -> str:
    value = float(size_bytes)
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{size_bytes} B"


def _relative_package_path(root: Path, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


def attach_execution_provenance_to_package(
    package_report: dict[str, Any],
    provenance: dict[str, Any],
    *,
    root: Path,
) -> None:
    """Incorpora provenance al manifest existente y mantiene checksums coherentes."""
    summary = package_report.get("summary", {})
    if not isinstance(summary, dict):
        raise ValueError("El reporte de review no contiene summary válido.")

    manifest_path = _resolve_package_report_path(root, summary.get("manifest_path"))
    checksums_path = _resolve_package_report_path(root, summary.get("checksums_path"))
    report_path = _resolve_package_report_path(root, summary.get("report_path"))
    readme_path = _resolve_package_report_path(root, summary.get("readme_path"))

    if not manifest_path.is_file():
        raise FileNotFoundError(f"No existe manifest de revisión: {manifest_path}")

    with manifest_path.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    if not isinstance(manifest, dict):
        raise ValueError("El manifest de revisión debe contener un objeto JSON raíz.")

    manifest["execution_provenance"] = provenance
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )

    checksum_sources = (report_path, manifest_path, readme_path)
    checksum_lines = [
        f"{_sha256_path(path)}  {_relative_package_path(root, path)}"
        for path in checksum_sources
        if path.is_file()
    ]
    checksums_path.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")

    artifacts = package_report.get("artifacts", [])
    if not isinstance(artifacts, list):
        return

    paths_by_logical_name = {
        "review_report_excel": report_path,
        "manifest": manifest_path,
        "checksums": checksums_path,
        "readme": readme_path,
    }
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        path = paths_by_logical_name.get(str(artifact.get("logical_name")))
        if path is None or not path.is_file():
            continue
        artifact["size_bytes"] = path.stat().st_size
        artifact["size_human"] = _human_size_bytes(path.stat().st_size)
        artifact["sha256"] = _sha256_path(path)

def build_review_package(
    periodo: str,
    root: Path | None = None,
    output_dir: Path | None = None,
    overwrite: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = ReviewPackageBuilder(
        periodo=periodo,
        root=root,
        output_dir=output_dir,
        overwrite=overwrite,
        verbose=verbose,
    )

    return builder.build()


def render_package_report(report: dict[str, Any]) -> None:
    summary = report.get("summary", {})

    print("")
    print("Paquete mensual de revisión")
    print("-" * 80)
    print(f"Estado: {summary.get('status')}")
    print(f"Período: {summary.get('periodo')}")
    print(f"Salida: {summary.get('output_dir')}")
    print(f"Reporte: {summary.get('report_path')}")
    print(f"Manifest: {summary.get('manifest_path')}")
    print(f"Checksums: {summary.get('checksums_path')}")
    print(f"README: {summary.get('readme_path')}")
    print(f"Errores críticos: {summary.get('critical_errors')}")
    print(f"Warnings: {summary.get('warnings')}")
    print(f"Artefactos: {summary.get('artifacts')}")
    print(f"Tiempo [s]: {summary.get('elapsed_seconds')}")

    failed_checks = [
        check
        for check in report.get("checks", [])
        if check.get("status") == "fail"
    ]

    if failed_checks:
        print("")
        print("Checks fallidos:")
        for check in failed_checks:
            print(
                f"- [{check.get('severity')}] "
                f"{check.get('name')}: {check.get('message')}"
            )

    warning_checks = [
        check
        for check in report.get("checks", [])
        if check.get("status") == "warning"
    ]

    if warning_checks:
        print("")
        print("Warnings:")
        for check in warning_checks:
            print(
                f"- [{check.get('severity')}] "
                f"{check.get('name')}: {check.get('message')}"
            )

    artifacts = report.get("artifacts", [])

    if artifacts:
        print("")
        print("Artefactos:")
        for artifact in artifacts:
            print(
                f"- {artifact.get('format')} | "
                f"{artifact.get('size_human')} | "
                f"{artifact.get('path')}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Construye el paquete mensual subible de revisión."
    )
    parser.add_argument(
        "--periodo",
        "-p",
        required=True,
        help="Período mensual en formato YYYYMM. Ejemplo: 202506.",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Ruta raíz del proyecto. Si se omite, se usa la raíz detectada.",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Carpeta opcional de salida del paquete.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Sobrescribe los archivos del paquete si ya existen.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Reduce mensajes de progreso.",
    )

    args = parser.parse_args()

    report = build_review_package(
        periodo=args.periodo,
        root=Path(args.root) if args.root else None,
        output_dir=Path(args.output_dir) if args.output_dir else None,
        overwrite=args.overwrite,
        verbose=not args.quiet,
    )

    render_package_report(report)

    return 1 if report["summary"]["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())