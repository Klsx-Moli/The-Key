# Guía de contribución — THEKEY 0.2.0

> Versión en inglés: [CONTRIBUTING.en.md](CONTRIBUTING.en.md)

Gracias por tu interés en THEKEY. Esta guía es corta y seria.

THEKEY aplica aislamiento de flujo de trabajo y autorización de política determinista; no proporciona sandboxing a nivel de sistema operativo.

## Preparar el entorno de desarrollo

THEKEY soporta desarrollo y verificación tanto en **Linux / macOS (Bash)** como
en **Windows 11 (PowerShell 7)** con Python 3.11 o 3.12.

### Linux / macOS (Bash)

```bash
git clone https://github.com/Klsx-Moli/The-Key.git
cd The-Key
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

### Windows 11 (PowerShell 7)

```powershell
git clone https://github.com/Klsx-Moli/The-Key.git
cd The-Key
pwsh -NoProfile -File .\scripts\demo.ps1
.venv\Scripts\python -m pip install -e ".[dev]"
```

El script `.\scripts\demo.ps1` crea `.venv`, instala con `pip install -e .` y
ejecuta la demo canónica; el comando adicional instala las herramientas de
desarrollo (`pytest`, `pytest-cov`, `ruff`, `Pillow`, `numpy`).

## Ejecutar tests, compilación y lint

### Linux / macOS (Bash)

```bash
.venv/bin/python -m compileall src
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check src tests scripts/ci
```

### Windows 11 (PowerShell 7)

```powershell
.venv\Scripts\python -m compileall src
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check src tests scripts/ci
```

## Ejecutar la demo y verificar integridad

### Linux / macOS (Bash)

```bash
.venv/bin/python -m thekey demo
.venv/bin/python -m thekey.launchers.mimo_launcher   # equivalente a: .venv/bin/thekey-mimo
.venv/bin/python -m thekey history verify
.venv/bin/python -m thekey evidence verify --run-id <RUN_ID>
```

### Windows 11 (PowerShell 7)

```powershell
.venv\Scripts\python -m thekey demo
.venv\Scripts\python -m thekey.launchers.mimo_launcher   # equivalente a: .venv\Scripts\thekey-mimo
.venv\Scripts\python -m thekey history verify
.venv\Scripts\python -m thekey evidence verify --run-id <RUN_ID>
```

## Ejecutar las puertas de gobernanza y CI localmente

Antes de abrir un PR, ejecuta los cuatro verificadores deterministas de CI
definidos en `.github/workflows/tests.yml`:

```bash
python scripts/ci/parity_gate.py          # paridad normativa ES/EN
python scripts/ci/docs_claims.py          # ausencia de afirmaciones prohibidas o no verificadas
python scripts/ci/version_parity.py       # paridad de versión (__init__.py, pyproject.toml, STATUS.md, CHANGELOG.md)
python scripts/ci/secret_entropy.py --root .  # escaneo de entropía y firmas de credenciales
```

En Windows sustituye `python` por `.venv\Scripts\python` y en Linux/macOS por
`.venv/bin/python`.

## Cambios pequeños vs. cambios de arquitectura

- **Cambio pequeño:** corrección de bug, mejora de mensaje, nueva política,
  nuevo perfil de verificador, adaptador de solo lectura externo.
- **Cambio de arquitectura:** modificación del núcleo de transacciones, de la
  máquina de estados, del event store, del guardia RBAC v2 o de las puertas
  obligatorias. Requiere RFC y seguir [GOVERNANCE.md](GOVERNANCE.md).

## Proponer RFCs

Los RFC describen diseños futuros (p. ej. Fase C/D, contrato de adaptadores).
Se documentan como issues etiquetados `rfc`. Un RFC puede existir como diseño
sin obligar a su implementación en esta versión.

## Reportar bugs

Usa la plantilla de bug en GitHub. Incluye pasos de reproducción, entorno
(Linux o Windows 11, versión de Python, Bash o `pwsh`) y salida relevante. Para
vulnerabilidades, sigue [SECURITY.md](SECURITY.md), no abras un issue público.

## Elegir issues por etiqueta

- `good first issue`: aptos para quienes se inician.
- `help wanted`: extensiones prácticas.
- `enhancement` / `documentation` / `bug` / `security`: mejoras dirigidas.
- `rfc` / `phase-c` / `phase-d`: diseño futuro.
- `adapter`: adaptadores externos de solo lectura.
- `windows` / `ci`: específicos de plataforma o automatización.

## Etiquetas esperadas

`good first issue`, `help wanted`, `enhancement`, `documentation`, `bug`,
`security`, `rfc`, `phase-c`, `phase-d`, `adapter`, `windows`, `ci`.

## Criterios de aceptación para PRs

- Los tests pasan (`pytest -q`) y `ruff check` no introduce errores.
- La demo alcanza `RELEASE_ELIGIBLE` (o el cambio no la rompe).
- Pasan `parity_gate.py`, `docs_claims.py`, `version_parity.py` y
  `secret_entropy.py`.
- No se agregan afirmaciones de seguridad o marketing no verificadas.
- Se mantiene la paridad ES/EN al tocar documentación normativa.
- El núcleo no crece innecesariamente en este release.

## Paridad ES/EN

Al modificar documentación normativa ([README.md](README.md) /
[README.en.md](README.en.md), [THREAT_MODEL.md](THREAT_MODEL.md) /
[THREAT_MODEL.en.md](THREAT_MODEL.en.md), `CONTRIBUTING.md` /
[CONTRIBUTING.en.md](CONTRIBUTING.en.md)) debes actualizar la versión en el otro
idioma correspondiente. `scripts/ci/parity_gate.py` lo verifica en CI.

## Prohibiciones

- No añadas afirmaciones de seguridad o marketing no verificadas.
- No expandas el núcleo innecesariamente en este release.
- No integres NPSC en el núcleo; NPSC es un adaptador de solo lectura opcional.
- No uses el término «auto-approval»; usa «autorización de política
  determinista».

## Cuándo un aporte toca el núcleo y cuándo debe ser un adaptador externo

Si el aporte cambia el flujo de transacción gobernada, la máquina de estados, el
event store o las puertas obligatorias, toca el núcleo y requiere RFC
([THEKEY_CONTRACT.md](THEKEY_CONTRACT.md), [GOVERNANCE.md](GOVERNANCE.md)). Si
aporta un proveedor externo (p. ej. otro compilador como NPSC), debe vivir como
adaptador de solo lectura externo, sin acoplarse al núcleo.
