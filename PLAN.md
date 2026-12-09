# PLAN — Klsx-Moli/The-Key (Olas, Agentes y Orden de Reconciliación)

## 1. Principios operativos y de aislamiento

- Ningún trabajo toca directamente `main`, realiza force-push ni elimina ramas, PRs, tags o releases existentes.
- Todo worktree de implementación parte del commit saneado [`fdb1121523309faddafe5ece76559e97d1fd1a2f`](https://github.com/Klsx-Moli/The-Key/pull/1) (`agent/Klsx-Moli/The-Key/20261210/sanitize-session-evidence`) para garantizar que ninguna rama nueva replique metadatos sin sanear en su árbol ni en sus diffs de PR.
- Partición estricta de archivos por agente/worktree para eliminar colisiones.

## 2. Reparto del equipo autónomo de ingeniería

| Rol | Agente | Rama aislada (`agent/Klsx-Moli/The-Key/20261210/...`) | Alcance atómico |
|---|---|---|---|
| **Líder de Programa & Reconciliador** | `/root` | `sanitize-session-evidence`, `coordinator-tamper-hardening`, `audit-baseline`, `reconcile/The-Key/2026-12-10` | Saneamiento de evidencia + endurecimiento de `secret_entropy.py`; detección fail-closed de manipulación en `RunCoordinator`; tipado/lint cero final y reconciliación completa. |
| **Ingeniero Base / Empaquetado** | `thekey_engineer` | `docs-gates-parity`, `test-platform-npm`, `wheel-package-data`, `lint-src-safe` | Paridad ES/EN + claims + enlaces ZIP verificados; fix multiplataforma `npm`; wheel autónoma fuera del checkout; limpieza segura de imports/variables en `src/thekey`. |
| **Revisor de Seguridad** | `thekey_security_reviewer` | `security-hardening` | Filtrado defensivo de entorno en subprocesos (`sanitize_subprocess_env`), ampliación de redacción de secretos en logs/diagnósticos, `hmac.compare_digest` en tokens de revisión, defensas path/git/symlink en `project_loader.py` y `project_repair.py`. |
| **Arquitecto & Rendimiento** | `thekey_arch_perf_engineer` | `perf-reliability` | SQLite `EventStore` con `WAL`, `busy_timeout`, `BEGIN IMMEDIATE` y context manager; escritura atómica endurecida; hashing por streaming (`file_digest`); caché validado por `mtime` de esquemas JSON en `PolicyEngine` con benchmarks antes/después. |
| **Ingeniero de CI/CD & Portable** | `thekey_cicd_quality_engineer` | `ci-portable-hardening` | Permisos mínimos `contents: read`, `concurrency`, `timeout-minutes`, matriz Linux (`3.11`/`3.12`) + Windows, gate de wheel y escaneo ampliado en GitHub Actions; endurecimiento de scripts PowerShell (`$LASTEXITCODE`), `portable_entry.py` y `QuoteArgument` en `TheKeyLauncher.cs`. |
| **Ingeniero de Pruebas & Adversarial** | `thekey_test_adversarial_engineer` | `adversarial-coverage` | Medición de cobertura de líneas/ramas (`pytest-cov`), corrección de defectos borde en máquina de estados/presupuestos/CLI/roles y suite adversarial determinista de alta cobertura. |
| **Documentador & Gobernanza** | `thekey_docs_governance_specialist` | `docs-contracts-alignment` | Corrección de `THEKEY_CONTRACT.md` (`thekey-mimo`), paridad `CONTRIBUTING` y `THREAT_MODEL`, actualización verificable de `STATUS.md`/`SECURITY.md`/`GOVERNANCE.md` y validación automática de los 11 JSON Schemas y 9 contratos de fase YAML. |

## 3. Olas de ejecución y orden de reconciliación (`reconcile/The-Key/2026-12-10`)

1. **Ola 1 — Saneamiento y desbloqueo de base (`PR #1`):**
   - `sanitize-session-evidence` (base obligatoria).
2. **Ola 2 — Desbloqueo de CI, multiplataforma y empaquetado (`PR #3, #4, #5, #6`):**
   - `test-platform-npm` -> `docs-gates-parity` -> `wheel-package-data` -> `lint-src-safe`.
3. **Ola 3 — Seguridad profunda, integridad transaccional, rendimiento, contratos y cobertura (`PR #7+`):**
   - `coordinator-tamper-hardening` -> `security-hardening` -> `perf-reliability` -> `docs-contracts-alignment` -> `adversarial-coverage` -> `ci-portable-hardening`.
4. **Ola 4 — Reconciliación integral, tipado/lint cero y validación adversarial cruzada:**
   - Fusión ordenada en `reconcile/The-Key/2026-12-10`, ejecución tras cada paso de `compileall`, `pytest`, `ruff check src tests scripts` (0 hallazgos), `mypy src/thekey` (0 errores), `parity_gate.py`, `docs_claims.py`, `version_parity.py`, `secret_entropy.py`, `thekey demo` editable, smoke de wheel en venv aislado y verificación en vivo de GitHub Actions (`windows`, `linux`, `docs-gates`, `secret-scan`).
