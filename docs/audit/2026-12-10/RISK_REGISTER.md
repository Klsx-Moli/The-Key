# RISK_REGISTER — The-Key (2026-12-10)

## ORANGE

**RT-01 · CI en rojo desde el 2026-09-29.** Run `36589585473`, `tests.yml`. Toda la línea de trabajo posterior se apoya en un estado que nadie mira.

**RT-02 · Nueve PRs abiertos en cuatro líneas independientes.** Siete apuntan a una rama que no es `main` (`sanitize-session-evidence`). Si esa base no se fusiona, los siete quedan huérfanos: es exactamente lo que ocurrió en el otro repositorio del conjunto, donde siete borradores encadenados quedaron sin base. Mitigación: fusionar B antes que C, o reconsiderar la base.

**RT-03 · Dos ramas con contenido único y sin PR.** `ci-portable-hardening` y `docs-contracts-alignment`: 2180 líneas entre ambas, con pruebas propias. Medido: 208 pasan, 1 falla (causa ya corregida en otra rama) y 110 hallazgos de lint por base anterior. Riesgo de pérdida si se archivan sin re-portar.

## YELLOW

**RT-04 · Gates de documentación con falsos positivos.** `parity_gate` comparaba `README.md` con `README.en.md` (no existe) en lugar de `README.es.md`, y su ventana de negación era de una línea: 11 parejas en rojo, ninguna por un problema real. Corregido en PR #2 con pruebas.

**RT-05 · Versión publicada frente a versión del paquete.** Los README no citaban versión; el gate de paridad de versión exige coherencia con `0.2.0`. Corregido.

**RT-06 · CI solo en Windows.** Corregido en PR #2 (linux 3.11/3.12 + lint con versión anclada).

## GREEN

**RT-07 · 106 hallazgos de ruff.** Limpiados en PR #2 con `per-file-ignores` justificados por fichero (no globales).

**RT-08 · Alertas de dependencias desactivadas.** Requiere autorización para activarlas.
