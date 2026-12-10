# PULL_REQUESTS — The-Key (2026-12-10)

Nueve PRs abiertos, todos en borrador, todos de esta sesión de auditoría.

| # | Título | Rama | Base | Tamaño |
|---|---|---|---|---|
| 9 | chore(lint): resolve all Ruff findings across test suite and helper scripts | lint-tests-scripts-zero | B | 20 ficheros, +103/-56 |
| 8 | docs(audit): record Phase 0 BASELINE.md and multi-agent PLAN.md | audit-baseline | B | 2 ficheros, +78/-0 |
| 7 | security(coordinator): fail closed on corrupted/missing evidence and add context manager | coordinator-tamper-hardening | B | 3 ficheros, +162/-26 |
| 6 | chore(lint): remove unused bindings and sort core imports | lint-src-safe | B | 9 ficheros, +12/-27 |
| 5 | fix(packaging): ship governed demo assets in installed wheels | wheel-package-data | B | 4 ficheros, +87/-4 |
| 4 | test(adapters): expect the native npm executable on each platform | test-platform-npm | B | 1 fichero, +2/-1 |
| 3 | fix(docs): validate bilingual entry points and restore portable downloads | docs-gates-parity | B | 14 ficheros, +153/-81 |
| 2 | fix(ci): CI verde en Windows y Linux, gates de documentación reparados y lint a cero | fase0-baseline | **main** | 40 ficheros, +596/-124 |
| 1 | security(provenance): redact residual session metadata and harden secret_entropy gate | sanitize-session-evidence | **main** | 4 ficheros, +214/-51 |

`B` = `agent/Klsx-Moli/The-Key/20261210/sanitize-session-evidence` (PR #1).

## Lectura de la pila

Los PRs #3–#9 no se pueden revisar como cambios independientes hasta que #1 esté en `main`: su diff contra `main` incluye el de #1. Es una pila legítima, pero exige fusionar en orden y no en paralelo.

#2 es independiente de toda la pila: parte de `main` y no comparte ficheros con ella salvo la configuración de lint, donde su versión es la definitiva.

## Ninguno fusionado

Nada se ha fusionado en esta auditoría: las nueve propuestas quedan para revisión humana.

## Adenda — estado real de CI por PR (medido)

| PR | Rama | Run | Resultado |
|---|---|---|---|
| #2 | `agent/…/fase0-baseline` | `48436709353` | **success** (`windows`, `docs-gates`, `secret-scan`) |
| #1 | `agent/…/sanitize-session-evidence` | `48433141349` | **failure** en `docs-gates` → `ES/EN parity gate RESULT: FAIL` |

Lectura: **el PR #1 está rojo porque no contiene el arreglo del gate de paridad
que vive en el PR #2.** No es un defecto del trabajo de seguridad de #1: es la
consecuencia de tener dos líneas que arreglan y usan el mismo gate en ramas
distintas.

Esto confirma el orden de integración de `BRANCH_MAP.md`: fusionar #2 primero
deja el gate corregido en `main`, y #1 pasa a verde al rebasar sobre él. Al
revés, #2 heredaría un `main` con el gate roto.
