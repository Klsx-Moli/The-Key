# BASELINE — Klsx-Moli/The-Key (Fase 0)

- **Repositorio:** [Klsx-Moli/The-Key](https://github.com/Klsx-Moli/The-Key)
- **Visibilidad:** `PUBLIC`
- **Licencia:** `MIT`
- **Rama por defecto:** `main` (`protected=false`)
- **Commit inicial auditado (`HEAD` / `origin/main`):** [`38ca087e29ef9d6794747bda7972c3f0b8c7ced4`](https://github.com/Klsx-Moli/The-Key/tree/38ca087e29ef9d6794747bda7972c3f0b8c7ced4) (`2026-09-29T15:21:32Z`)
- **Lenguajes detectados:** Python, C#, PowerShell
- **Topics / Releases / Tags / Issues iniciales:** `0` topics, `0` releases, `0` tags, `0` issues abiertas, `0` PRs abiertas al inicio de Fase 0
- **Fecha de línea base:** `2026-12-10` (`Europe/Madrid`)

## 1. Estado inicial de CI remoto en `main`

Ejecución histórica sobre `38ca087e29ef9d6794747bda7972c3f0b8c7ced4` ([Run #36589585473](https://github.com/Klsx-Moli/The-Key/actions/runs/36589585473)):

| Job | Runner | Conclusión | Detalle verificado |
|---|---|---|---|
| [`windows`](https://github.com/Klsx-Moli/The-Key/actions/runs/36589585473/job/109478868392) | `windows-latest` (Python 3.11.9) | `SUCCESS` | `compileall src` OK, `196 passed` en `26.57 s`, `scripts/demo.ps1` alcanza `RELEASE_ELIGIBLE` (`4/4` gates). |
| [`docs-gates`](https://github.com/Klsx-Moli/The-Key/actions/runs/36589585473/job/109478868578) | `ubuntu-latest` (Python 3.11) | `FAILURE` | `scripts/ci/parity_gate.py` falla con 10 diagnósticos (`README.md` ahora es EN pero el gate exige léxico ES contra `README.en.md`; negación partida en dos líneas en `README.md:69-70` oculta el `not` ante `an operating-system sandbox`). `docs_claims.py` (no alcanzado tras el fallo anterior) también falla en `README.md:70`. |
| [`secret-scan`](https://github.com/Klsx-Moli/The-Key/actions/runs/36589585473/job/109478867955) | `ubuntu-latest` | `SUCCESS` (falso negativo) | `grep` y `scripts/ci/secret_entropy.py` excluían `*.html` y permitían que palabras benignas lejanas (`placeholder`/`example`) suprimieran líneas minificadas completas. |

## 2. Ejecución de línea base local aislada (`bwrap --unshare-all`)

Ejecutada sobre exportación limpia (`git archive 38ca087`) con Python `3.12.15`, `pytest 9.2.0`, `ruff 0.17.6`, `mypy`, `bandit 1.9.4` y `pip-audit`, sin red ni acceso a `HOME` o credenciales:

| Verificación | Comando | Resultado en `38ca087` |
|---|---|---|
| Instalación editable | `python -m pip install --no-build-isolation -e ".[dev]"` + `pip check` | `PASS` (0 conflictos de dependencias). |
| Sintaxis Python | `python -m compileall -q src` | `PASS` (exit `0`). |
| Suite de pruebas (Linux) | `python -m pytest -q` | `195 passed, 1 failed` (`tests/unit/test_project_verification.py` espera literal `npm.cmd` en todas las plataformas mientras `project_verification.py` usa `npm` en POSIX). |
| Demo gobernada editable | `python -m thekey demo` | `PASS` (`RELEASE_ELIGIBLE`, `4/4` gates). |
| Wheel instalada fuera del checkout | `python -m build --wheel` + `thekey demo` en venv limpio externo | `FAIL` (exit `4 INVALID_POLICY`: el wheel de 44 entradas no empaqueta `governance/`, `examples/` ni `phases/`). |
| Paridad y claims documentales | `python scripts/ci/parity_gate.py` / `docs_claims.py` | `FAIL` (`10` fallos en `parity_gate.py`, `1` fallo en `docs_claims.py`). |
| Paridad de versión | `python scripts/ci/version_parity.py` | `PASS` (`0.2.0`). |
| Lint (`ruff`) | `ruff check src tests scripts` | `FAIL` (`110` hallazgos: `38` en `src/thekey`, `36` en `tests`, `36` en `scripts`). |
| Tipado estático (`mypy`) | `mypy --ignore-missing-imports src/thekey` | `FAIL` (`14` errores en `7` archivos de `38` analizados). |
| Seguridad estática (`bandit`) | `bandit -q -r src/thekey scripts -ll` | `0` High, `1` Medium (`B506` en `output_validator.py:82` por `yaml.load` con subclase custom de `SafeLoader`). |
| Auditoría de dependencias (`pip-audit`) | `pip-audit` sobre paquetes del proyecto | `0` vulnerabilidades conocidas en dependencias runtime/dev (`pyyaml`, `jsonschema`, `pydantic`, `pytest`, `ruff`, `Pillow`, `numpy`); avisos únicamente sobre `pip 25.0.1` del entorno base (corregidos en `pip >= 26.2`). |
| Artefacto portable Windows | Verificación estática ZIP + SHA-256 | `PASS` integridad (`22,846,085` bytes, SHA-256 `589cdb85...c782b6e9a05b3969e2f0f`, `124/124` hashes internos íntegros), pero los enlaces de descarga en `README.md`, `README.es.md`, `JUDGES.md` y `TESTING_INSTRUCTIONS.md` daban `404` por apuntar a un tag/release no creado (`openai-build-week-2026-submission`). |

## 3. Hallazgos críticos de seguridad, integridad y arquitectura en `38ca087`

1. **Exposición residual en captura HTML suplementaria (`CRÍTICO`):** Un archivo HTML de evidencia suplementaria contenía en su bloque embebido `client-bootstrap` / hidratación tokens de sesión/acceso, attestations, identificadores de cuenta/usuario y metadatos IP/geolocalización sin redactar, no detectados por `secret_entropy.py`.
2. **Cuatro bypasses en `RunCoordinator._detect_tampered_evidence()` (`ALTO`):** Corromper `runs/<id>/evidence/*.json` con JSON inválido, borrar `EVID-EXEC.json`, vaciar `artifact_hash` o borrar un artefacto sellado permitía que `_detect_tampered_evidence()` devolviera `[]` en silencio.
3. **Herencia íntegra de `os.environ` en subprocesos (`MEDIO-ALTO`):** `actions.py` y `project_verification.py` copiaban `os.environ` completo hacia procesos hijos de verificación/tests y redactaban un subconjunto estrecho de patrones en logs diagnósticos.
4. **Fugas de handle SQLite y condiciones de carrera en `EventStore` (`MEDIO`):** `sqlite3.connect(..., isolation_level=None)` sin cierre determinista (`__enter__`/`__exit__`), sin `busy_timeout`/WAL explícito ni `BEGIN IMMEDIATE` al calcular `seq` y `prev_hash` encadenado.
5. **Escape de barra invertida final en `TheKeyLauncher.cs` (`MEDIO`):** `QuoteArgument` en C# no duplicaba barras invertidas previas a comillas o al cierre (`"C:\\"` -> `"\"C:\\\""`), rompiendo `CommandLineToArgvW` al inspeccionar raíces de unidad en Windows.
6. **Deriva documental y CLI (`MEDIO`):** `THEKEY_CONTRACT.md:56` documentaba `python -m thekey-mimo` (inválido en Python por el guion) y `STATUS.md` reflejaba conteos antiguos (`170` tests, `123/123` hashes).
