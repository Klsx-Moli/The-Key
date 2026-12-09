# THEKEY — THE KING OF CHECKMATE

**Transacciones Codex gobernadas para cambios más seguros de agentes de código.**

Esta es la portada breve en español. La ruta completa para evaluación está en [English README](README.md) y en [JUDGES.md](JUDGES.md).

THEKEY une un plan declarado, la revisión previa CHECKMATE, autorización humana explícita, autorización de política determinista, controles y evidencia persistida. El aislamiento de flujo de trabajo protege el árbol fuente, pero no es un sandbox de sistema operativo.

Para probarlo sin compilar, descarga el [portable para jueces fijado al commit verificado](https://github.com/Klsx-Moli/The-Key/blob/fdb1121523309faddafe5ece76559e97d1fd1a2f/releases/openai-build-week-2026/THEKEY-Portable-Windows-x64.zip?raw=true) y comprueba su SHA-256:

```text
589cdb85a7c478148b72d0337cfdb8b8454acc4e4c7c782b6e9a05b3969e2f0f
```

y abre `THEKEY.exe` en Windows 10/11 x64. Consulta las instrucciones completas en [JUDGES.md](JUDGES.md) y [la guía rápida en español](docs/build-week/JUDGE_QUICKSTART.es.md).

Para ejecutar la demo del núcleo 0.2.0 desde el código fuente:

```powershell
git clone https://github.com/Klsx-Moli/The-Key.git
cd The-Key
pwsh -NoProfile -File .\scripts\demo.ps1
```

El script instala el proyecto y ejecuta `python -m thekey demo` en su entorno virtual.

El proyecto se declara preexistente por su propietario; el repositorio distingue las extensiones verificables hechas durante Build Week y los límites de la evidencia histórica en el [índice de procedencia](docs/build-week/provenance/PROVENANCE_INDEX.md).
