# BRANCH_MAP — The-Key (2026-12-10)

`main` = `38ca087`. **Once ramas de agente** y cuatro líneas independientes sobre main.

## Líneas

| Línea | Ramas | Base | Contenido |
|---|---|---|---|
| A · baseline | `agent/…/fase0-baseline` (4 commits) | main | Gates de documentación, lint a cero, CI multiplataforma. PR #2 |
| B · evidencia | `agent/…/sanitize-session-evidence` (1 commit) | main | Redacción de metadatos de sesión, `secret_entropy`. PR #1 |
| C · pila sobre B | `docs-gates-parity`, `test-platform-npm`, `wheel-package-data`, `lint-src-safe`, `coordinator-tamper-hardening`, `audit-baseline`, `lint-tests-scripts-zero` | B | Siete PRs en borrador (#3–#9), cada uno apilado sobre B |
| D · sin PR | `ci-portable-hardening`, `docs-contracts-alignment` | B | **Sin PR abierto.** Contenido único, base anterior al lint |

## Detalle

| Rama | Adelante vs main | PR |
|---|---|---|
| fase0-baseline | 4 | #2 (borrador, base main) |
| sanitize-session-evidence | 1 | #1 (borrador, base main) |
| docs-gates-parity | 2 | #3 (borrador, base B) |
| test-platform-npm | 2 | #4 (borrador, base B) |
| wheel-package-data | 2 | #5 (borrador, base B) |
| lint-src-safe | 2 | #6 (borrador, base B) |
| coordinator-tamper-hardening | 2 | #7 (borrador, base B) |
| audit-baseline | 2 | #8 (borrador, base B) |
| lint-tests-scripts-zero | 2 | #9 (borrador, base B) |
| ci-portable-hardening | 2 | **—** |
| docs-contracts-alignment | 2 | **—** |

## Las dos ramas sin PR

Ambas parten de B (`fdb1121`) y tienen un commit propio:

- `ci-portable-hardening` (`7ab641d`): 1113 líneas en 12 ficheros — `portable_entry.py`, contratos de entrada, `run-demo.ps1`, 409 líneas de pruebas nuevas.
- `docs-contracts-alignment` (`efb39db`): 1067 líneas en 15 ficheros — contratos de CLI, guías bilingües, 311 líneas de pruebas nuevas.

**Medido sobre `ci-portable-hardening`, con el entorno del repositorio:** 208 pasan, **1 falla** (`test_non_python_adapters_execute_only_fixed_commands[node-app-files0-expected_command0]`, el mismo caso que el PR #2 corrige) y **110 hallazgos de ruff**, porque su base es anterior al trabajo de lint del PR #2.

Conclusión: **su contenido es único y válido, pero la rama es anterior al arreglo que las demás ya tienen**. Convertirlas en PR tal cual produciría dos PRs en rojo por causas ya resueltas en otra rama. La vía limpia es re-portar sus commits sobre `fase0-baseline` (ver `PENDING.md` P-03).

## Orden de integración recomendado

1. **PR #2** (línea A) → deja main verde y con lint aplicado.
2. **PR #1** (línea B) → independiente, sin conflicto con A.
3. **PRs #3–#9** (línea C) → en el orden de la pila, ya con A en main para que el lint no vuelva a fallar.
4. Re-portar D sobre la base ya verde.

Ninguna rama se borra: no hay ramas contenidas en main ni autorización para borrar.
