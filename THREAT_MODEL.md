# Modelo de amenazas — THEKEY 0.2.0

> Versión en inglés: [THREAT_MODEL.en.md](THREAT_MODEL.en.md)

Este documento es honesto y técnico; no hace afirmaciones absolutas sobre la
seguridad de THEKEY. THEKEY es un núcleo pequeño para transacciones gobernadas
sobre código.

## Objetivos de seguridad (realistas)

- Que un cambio de código automatizado sea **reproducible y auditable**.
- Que la fuente original no se modifique nunca (aislamiento de flujo de
  trabajo).
- Que la ejecución física exija revisión adversarial previa (`CHECKMATE`),
  autorización acotada y verificación de política antes de resolver manejadores.
- Que una puerta obligatoria fallida detenga la liberación de forma
  determinista.
- Que la evidencia permita detectar manipulación accidental o posterior en
  disco.

## Activos protegidos

- La fuente original del proyecto bajo cambio (solo lectura para el flujo
  gobernado canónico).
- El estado por ejecución, recibos RBAC v2 y artefactos de evidencia
  (`runs/<RUN_ID>/`, más el índice derivado `runs/history.jsonl`).
- El event store SQLite de solo adición encadenado por hash (`.thekey/events.db`)
  y la clave HMAC local de integridad de registros (`.thekey/evidence.key`).
- Las políticas, esquemas JSON, concesiones explícitas y contratos de fase
  ([governance/policies/](governance/policies/),
  [governance/schemas/](governance/schemas/),
  [governance/demo-authorizations/](governance/demo-authorizations/) y
  [phases/](phases/)).

## Fronteras de confianza

- **Dentro:** el proceso THEKEY, el workspace aislado (`workspaces/<RUN_ID>/`),
  los recibos de transacción gobernada y la política local validada por esquema.
- **Fuera:** el sistema anfitrión, otros procesos, la red, el usuario que
  ejecuta la herramienta, proveedores externos (p. ej. NPSC como adaptador).

THEKEY confía en que el sistema anfitrión no está comprometido. Ese límite está
fuera de su alcance.

## Superficie de ataque relevante

- Manipulación de la política, de los recibos de autorización o de los
  parámetros de ejecución.
- Intento de despacho de manejadores físicos con un rol no permitido o con un
  veredicto `CHECKMATE` distinto de `PASS`.
- Escritura fuera del workspace aislado (escapada de ruta o enlaces simbólicos).
- Alteración de artefactos de evidencia o del índice de historial tras la
  ejecución.
- Inyección a través del adaptador de solo lectura (entrada no confiable).
- Configuración incorrecta del entorno (Python, permisos, `PATH`).

## Amenazas plausibles

- **T1 — Escritura fuera del workspace:** un defecto de ruta podría escribir
  fuera del espacio aislado. Mitigación actual: el gestor de workspace autoriza
  rutas relativas a `workspaces/<RUN_ID>/` y rechaza escapes; la fuente original
  no se toca por diseño en el flujo gobernado.
- **T2 — Falsificación de evidencia:** un actor con acceso al disco podría
  reescribir artefactos. Mitigación actual: hashes SHA-256 en
  `artifact-hashes.json`, registros firmados con HMAC-SHA256 local y event store
  encadenado; la verificación (`thekey evidence verify --run-id <RUN_ID>` y
  `thekey history verify`) detecta discrepancias. No protege frente a un
  atacante con control total del disco y de `.thekey/evidence.key`.
- **T3 — Política débil o divergente:** una política mal configurada podría
  relajar puertas. Mitigación actual: `PolicyEngine` valida contra
  `governance/schemas/policy.schema.json`, vincula `policy_bundle_hash` en el
  contexto de acción y nunca compensa una puerta obligatoria fallida. Sigue
  dependiendo de la política cargada por el operador.
- **T4 — Entrada no confiable vía adaptador:** un adaptador de solo lectura
  podría recibir datos manipulados. Mitigación actual: el adaptador es de solo
  lectura y no ejecuta el proveedor; la validación de entrada es responsabilidad
  del consumidor.
- **T5 — Escalamiento de rol en despacho de acciones:** un actor distinto de
  `EXECUTOR` o sin recibo válido podría intentar invocar un manejador físico.
  Mitigación actual: `rbac_guard.enforce_action_context` aplica bloqueo cerrado
  (*fail-closed*) antes de resolver cualquier manejador.

## Mitigaciones presentes

- Aislamiento de flujo de trabajo (workspace controlado por `run_id`).
- Autorización de política determinista (hash del plan vinculado a concesión
  explícita, recibo `CHECKMATE` y `policy_bundle_hash`, sin aprobación
  interactiva implícita).
- Guardia RBAC v2 *fail-closed* antes de resolver manejadores físicos.
- Event store SQLite de solo adición y encadenado por hash (`.thekey/events.db`)
  más estado atómico por ejecución (`runs/<RUN_ID>/state.json`).
- Hashes SHA-256 de artefactos principales y firma HMAC-SHA256 local de
  registros de evidencia.
- Escaneo de secretos limitado y honesto sobre el workspace (`SCAN_SECRETS`) y
  escaneo de entropía/firmas en CI (`scripts/ci/secret_entropy.py`).
- Verificación reproducible de build + tests en aislamiento.

## Mitigaciones aún no presentes

- Identidades humanas criptográficas externas (PKI / hardware).
- Aislamiento de procesos mediante container o VM (aún no implementado).
- Bloqueo distribuido multi-desarrollador (el estado por ejecución aísla
  corridas concurrentes locales en un mismo host, pero no coordina múltiples
  máquinas).
- Escaneo de secretos exhaustivo (no es un sustituto de herramientas dedicadas).
- Firma de evidencia con clave externa custodiada fuera del host (KMS / HSM).

## Limitaciones explícitas

THEKEY **no proporciona sandboxing a nivel de sistema operativo**. El
aislamiento es de **flujo de trabajo**: el código se ejecuta en el mismo sistema
anfitrión que el usuario. No debe presentarse como un límite de seguridad del
sistema operativo.

## Relación entre aislamiento de flujo de trabajo y ausencia de sandbox de SO

El aislamiento de flujo de trabajo protege la **fuente original** y acota
**dónde se escriben los cambios**. No aísla el proceso del sistema operativo:
un workspace comprometido comparte los privilegios del usuario que ejecuta
THEKEY. Quien necesite aislamiento de SO debe ejecutar THEKEY dentro de su
propio sandbox (container, VM, cuenta restringida).

## Integridad de la evidencia y sus supuestos

La integridad se basa en:
- que el event store, la clave local `.thekey/evidence.key` y los artefactos no
  fueron reescritos coordinadamente tras la ejecución;
- que los hashes se calcularon sobre el contenido real;
- que la política aplicada es la esperada.

Si un atacante controla el disco o la política, la evidencia puede ser
regenerada coherentemente y la detección falla. Por eso la evidencia es
**auditable**, no **a prueba de manipulación absoluta**.

## Amenazas del adaptador de solo lectura opcional

NPSC y otros adaptadores externos son de solo lectura y opcionales. No forman
parte del núcleo. Una amenaza es que un adaptador mal escrito inyecte datos en
la entrada del núcleo. Mitigación: el adaptador no ejecuta el proveedor y el
núcleo valida lo que consume. NPSC no se integra en el núcleo.

## Riesgos por configuración incorrecta

- Ejecutar THEKEY con privilegios de administrador innecesarios.
- Usar una política que omita puertas obligatorias.
- No revisar los hallazgos de escaneo de secretos antes de liberar.
- Mezclar el estado de ejecución (`.thekey/`, `runs/`, `workspaces/`) con el
  control de versiones del proyecto.

## Riesgos residuales

- Dependencia de la integridad del sistema anfitrión.
- Identidad de autorización y clave HMAC locales simplificadas.
- Cobertura de escaneo de secretos limitada.
- Sin garantía frente a un atacante con control total del entorno.

## Fuera de alcance

- Aislamiento de procesos mediante container o VM integrado en THEKEY.
- Autorización enterprise multi-tenant.
- Ejecución remota de agentes.
- Integración de NPSC en el núcleo.

## Referencias

- [SECURITY.md](SECURITY.md)
- [GOVERNANCE.md](GOVERNANCE.md) / [THEKEY_CONTRACT.md](THEKEY_CONTRACT.md)
- [README.md](README.md)
