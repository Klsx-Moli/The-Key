# PENDING — The-Key (2026-12-10)

| # | Pendiente | Bloqueo | Coste |
|---|---|---|---|
| P-01 | Revisar y fusionar PR #2 (deja main verde) | Revisión humana | 20 min |
| P-02 | Revisar y fusionar PR #1, después #3–#9 en orden | Revisión humana; el orden importa | 1 h |
| P-03 | Re-portar `ci-portable-hardening` y `docs-contracts-alignment` sobre `fase0-baseline` | Requiere rebase manual de 2 commits con conflicto en `scripts/ci/secret_entropy.py` y su prueba. **No se hizo aquí**: reescribir una rama publicada exige force-push, que está prohibido en este encargo | 30 min |
| P-04 | Job de lint que impida la recaída fuera del alcance de los PRs | Depende de P-01 | 10 min |
| P-05 | Activar alertas de dependencias | Cambia configuración del repositorio | 2 min |
| P-06 | Publicar en PyPI/índice el wheel con los assets gobernados | Depende de #5 y de decisión de release | — |

## Incógnitas

| # | Incógnita | Qué la resolvería |
|---|---|---|
| Q-01 | Si los PRs #3–#9 siguen verdes una vez fusionado #2 (comparten `pyproject.toml` de lint) | Ejecutar `ruff check .` y `pytest` sobre cada rama tras fusionar #2 |
| Q-02 | Si `ci-portable-hardening` y `docs-contracts-alignment` son dos tercios del mismo cambio | Comparar sus diffs entre sí: ambas tocan `secret_entropy.py` y su prueba |
