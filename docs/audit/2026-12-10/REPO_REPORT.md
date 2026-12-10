# REPO_REPORT — The-Key (2026-12-10)

**Rama base:** `main`, último commit `38ca087` (2026-09-29). CI en `main`: **rojo** (run `36589585473`, workflow `tests.yml`, 2026-09-29).

## Línea base medida (rama `fase0-baseline`, Linux, Python 3.12)

| Comprobación | Comando | Antes | Después |
|---|---|---|---|
| Pruebas | `pytest tests/ -q` | 195 pasan, **1 falla** | **217 pasan** |
| Gate de paridad documental | `python scripts/ci/parity_gate.py` | **FAIL** (11 parejas) | PASS (3 parejas) |
| Gate de afirmaciones | `python scripts/ci/docs_claims.py` | **FAIL** (1 falso positivo) | PASS |
| Ruff | `ruff check .` | **106 hallazgos** | **0** |
| Demo | `python -m thekey demo` | — | `RELEASE_ELIGIBLE 4/4` |

## Causas raíz

1. **El gate de paridad comparaba ficheros que no son pareja.** Emparejaba `README.md` con `README.en.md` cuando la traducción real es `README.es.md`, y su ventana de negación era de una línea, así que frases como "sin aislamiento de flujo de trabajo" se leían como afirmación positiva. Corregido: pareja real y ventana de dos líneas.
2. **Falso positivo en `docs_claims`.** El detector marcaba como afirmación absoluta un texto envuelto en negación. Se añadió ventana de negación y se separaron `scan_lines` y `check` para poder probarlos.
3. **Ci abierto en la documentación de arranque.** Los dos README no decían cómo ejecutar el proyecto ni citaban la versión publicada; ahora citan `0.2.0`, que es la del paquete.
4. **106 hallazgos de ruff** sin perfil de lint aplicado.
5. **CI solo en Windows** (y en rojo). Se añaden trabajos `linux` (3.11, 3.12) y `lint` con la versión anclada.

## Pruebas añadidas

- `tests/unit/test_parity_gate.py` — pareja correcta, negación en dos líneas, rutas con y sin guion.
- `tests/unit/test_docs_claims.py` — afirmación envuelta en negación, texto absoluto real, exclusiones.

## Resumen ejecutivo

`main` está rojo desde el 2026-09-29 por tres causas encadenadas: un gate de documentación que comparaba el par equivocado, un detector de afirmaciones con un falso positivo, y 106 hallazgos de lint. El PR #2 los cierra y lleva la suite a 217 pruebas en verde con la demo declarando `RELEASE_ELIGIBLE 4/4`. Riesgo GREEN: gates, pruebas y documentación; sin cambios de comportamiento del producto. Siguiente acción: revisar el PR #2 y decidir el orden de la pila de PRs (ver `PULL_REQUESTS.md`).
