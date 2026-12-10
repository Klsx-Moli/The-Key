# THEKEY — THE KING OF CHECKMATE

**Transacciones Codex gobernadas para cambios más seguros de agentes de código.**

Esta es la portada breve en español. La ruta completa para evaluación está en [English README](README.md) y en [JUDGES.md](JUDGES.md).

THEKEY une un plan declarado, la revisión previa CHECKMATE, autorización humana explícita, política determinista, gates y evidencia persistida. El aislamiento de workflow protege el árbol fuente, pero no es un sandbox de sistema operativo.

Para probarlo sin compilar, descarga el [portable para jueces](https://github.com/Klsx-Moli/The-Key/releases/download/openai-build-week-2026-submission/THEKEY-Portable-Windows-x64.zip), verifica:

```text
589cdb85a7c478148b72d0337cfdb8b8454acc4e4c7c782b6e9a05b3969e2f0f
```

y abre `THEKEY.exe` en Windows 10/11 x64. Consulta las instrucciones completas en [JUDGES.md](JUDGES.md) y [la guía rápida en español](docs/build-week/JUDGE_QUICKSTART.es.md).

Versión actual: `0.2.0`.

## Compilar y ejecutar desde el código

El núcleo en Python funciona en Windows 11, Linux y macOS con Python 3.11+; los
scripts de PowerShell (`scripts/demo.ps1`) y la interfaz WPF son exclusivos de
Windows.

```bash
git clone https://github.com/Klsx-Moli/The-Key.git
cd The-Key

python -m venv .venv
# Windows: .venv\Scripts\python.exe -m pip install -e .
# Linux/macOS: .venv/bin/python -m pip install -e .
python -m pip install -e .

# Demo gobernada canónica.
python -m thekey demo
```

Una ejecución correcta imprime `state: RELEASE_ELIGIBLE` con todas las puertas
superadas y una ruta `run_path` con la evidencia. En Windows, `scripts\demo.ps1`
prepara el entorno y ejecuta el mismo comando.

THEKEY verifica y repara dentro de una copia aislada: eso es aislamiento de
flujo de trabajo, no un sandbox de sistema operativo, y toda acción física
requiere autorización de política determinista antes del despacho. La ruta
completa en inglés está en el [English README](README.md).

El proyecto se declara preexistente por su propietario; el repositorio distingue las extensiones verificables hechas durante Build Week y los límites de la evidencia histórica en el [índice de procedencia](docs/build-week/provenance/PROVENANCE_INDEX.md).
