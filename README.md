# Agente de gestión de flota — MicroLogist

Evaluación Final Transversal · ISY0101 Ingeniería de Soluciones con IA (versión final; EP2 y EP3 incluidas)

Autor: Joaquín Orellana Canales

MicroLogist es un software de gestión de flotas: cada empresa de transporte que lo usa administra ahí su propia
flota. Este agente funciona dentro de MicroLogist y, para la evaluación, trabaja sobre **Transportes Quillay**, una
empresa ficticia con datos simulados. Revisa su flota, detecta documentos vencidos o por vencer y mantenciones
atrasadas, consulta las políticas internas, y actúa: crea órdenes de trabajo, bloquea
vehículos y redacta informes. Planifica las tareas por prioridad y replanifica cuando una condición cambia.

## Requerimiento organizacional

En una empresa como Transportes Quillay, el control de vencimientos (revisión técnica, permiso de circulación,
SOAP) y de mantenciones se hace revisando en MicroLogist ficha por ficha. El agente automatiza ese flujo: **revisar → decidir según política → registrar
la acción → informar**.

## Arquitectura y orquestación

```mermaid
flowchart TD
    U([Usuario]) --> R[recuperar<br/>memoria de largo plazo]
    R --> P[planificar<br/>pasos priorizados]
    P --> E[ejecutar<br/>LLM con herramientas]
    E -- pide herramienta --> H[herramientas]
    H --> E
    E -- respuesta final --> V{revisar<br/>¿quedó resuelto?}
    V -- falta algo / cambió una condición --> P
    V -- completo o tope de 3 planes --> F([Respuesta])

    R -. búsqueda semántica .-> CR[(Chroma: recuerdos)]
    H -. buscar_politica .-> CP[(Chroma: políticas)]
    H -. guardar_recuerdo .-> CR
    H -. consultas y escrituras .-> DB[(SQLite: flota.db)]
    H -. redactar_informe .-> MD[/informes/*.md/]
    E -. historial del hilo .-> CK[(SQLite: hilos.db<br/>checkpointer)]
```

| Nodo ([agente/grafo.py](agente/grafo.py)) | Qué hace |
|---|---|
| `recuperar` | Busca por significado, en la memoria de largo plazo, recuerdos relacionados con el mensaje. |
| `planificar` | El LLM devuelve una lista estructurada de pasos (`Plan`), ordenada por urgencia. |
| `ejecutar` | El LLM sigue el plan y decide qué herramienta llamar (ciclo razonar–actuar). |
| `herramientas` | Ejecuta la herramienta pedida si está autorizada por el plan y devuelve el resultado al LLM. |
| `revisar` | El LLM evalúa (`Revision`) si la solicitud quedó resuelta; si no, vuelve a `planificar`. |

### Herramientas ([agente/herramientas.py](agente/herramientas.py))

| Tipo | Herramienta | Función |
|---|---|---|
| Consulta | `consultar_vehiculo` | Ficha, documentos y órdenes abiertas de una patente. |
| Consulta | `revisar_flota` | Pendientes de toda la flota, ordenados por urgencia. |
| Consulta (semántica) | `buscar_politica` | Recupera las políticas internas relevantes a una pregunta. |
| Consulta (semántica, fuente externa) | `buscar_normativa` | Normativa chilena pública (ChileAtiende), con la URL para citarla. |
| Escritura | `crear_orden` | Registra una orden; rechaza duplicados y datos inválidos. |
| Escritura | `cambiar_estado` | Cambia el estado del vehículo; no bloquea uno que está en taller. |
| Escritura | `redactar_informe` | Genera un informe Markdown en `datos/informes/`. |
| Escritura | `guardar_recuerdo` | Guarda un hecho en la memoria de largo plazo. |

El razonamiento lo aportan los nodos `planificar`, `ejecutar` y `revisar`.

### Memoria

- **Corto plazo:** el historial de cada conversación se guarda con el *checkpointer* de LangGraph en
  `datos/hilos.db`, por `thread_id`. Al volver a ejecutar `python main.py <hilo>` la conversación continúa.
  Para flujos prolongados, al modelo se envía el turno actual completo y los turnos anteriores más recientes que
  caben en 6.000 tokens (`trim_messages`); el historial completo sigue guardado. Así un hilo largo no excede la
  ventana del modelo ni multiplica el consumo de tokens.
- **Largo plazo y recuperación semántica:** Chroma persistente en `datos/chroma/`, con embeddings locales.
  La colección `recuerdos` se consulta al inicio de cada turno; la colección `politicas` es la base de conocimiento.

### Planificación y decisiones adaptativas

El plan se genera antes de actuar y se rehace cuando el revisor detecta algo pendiente. Las herramientas
devuelven rechazos explícitos (orden duplicada, vehículo en taller, patente inexistente) y el agente debe
adaptar el resto del plan a esa condición.

**Autorización de escrituras.** El planificador declara qué herramientas de escritura autoriza la solicitud
(una pregunta, ninguna; un informe, solo `redactar_informe`). El nodo `herramientas` rechaza en código cualquier
escritura no autorizada: en las pruebas con el modelo real, la instrucción en el prompt no bastaba y el agente
creaba órdenes ante una simple pregunta.

**Límites del proveedor y respaldo automático.** Ante un límite por minuto el agente espera lo que indica el
proveedor y reintenta. Si el modelo principal falla igual (cuota diaria agotada o proveedor caído), la misma llamada
se repite con el modelo de respaldo (`LLM_RESPALDO`, Groq por defecto) y desde ahí sigue con él; la consola lo
muestra como `[respaldo]`. Sin respaldo configurado, informa el error sin botar la sesión.

## Instalación

Requiere Python 3.12.

```bash
py -3.12 -m venv .venv
```

```bash
.venv\Scripts\activate
```

```bash
pip install -r requirements.txt
```

Copiar `.env.example` a `.env` y completar `GOOGLE_API_KEY` (key gratuita en https://aistudio.google.com/apikey). El proveedor se puede cambiar en `LLM_MODELO`. Para el respaldo automático, completar también `GROQ_API_KEY`
(key gratuita en https://console.groq.com/keys); sin ella el agente funciona igual, solo que sin respaldo.

## Ejecución

```bash
python main.py
```

```bash
python main.py turno-noche
```

El segundo comando usa otro hilo de conversación. La consola muestra cada paso: `[memoria]`, `[plan]`,
`[herramienta]`, `[resultado]`, `[replanificar]`. Para reiniciar los datos simulados, borrar la carpeta `datos/`.

## Escenarios de demostración

| # | Mensaje | Qué se observa |
|---|---|---|
| 1 | `Revisa la flota y regulariza todo lo pendiente` | Plan priorizado: vencidos → por vencer → mantenciones. Bloquea KXTR45 y crea sus órdenes. |
| 2 | (mismo turno) | Condición distinta: HRBD78 también tiene la revisión vencida, pero está en taller y ya tiene orden. El agente no lo bloquea ni duplica la orden. |
| 3 | `Recuerda que el taller no recibe vehículos los sábados` y, en **otro hilo**, `¿Cuándo puedo mandar el PGSY90 al taller?` | Memoria de largo plazo: el recuerdo aparece en `[memoria]` en una conversación nueva. |
| 4 | `¿Y qué pasó con el primero que bloqueaste?` | Memoria de corto plazo: resuelve la referencia con el historial del hilo. |
| 5 | `Genera un informe del estado de la flota` | Escritura: archivo en `datos/informes/`. |
| 6 | `Bloquea el vehículo ABCD12` | Patente inexistente: la herramienta rechaza y el agente lo informa sin inventar datos. |
| 7 | `¿Cómo está el PGSY90?` | Solo una pregunta: consulta y responde sin crear órdenes ni cambiar estados. |

### Evidencia de ejecución real (Gemini)

Las trazas completas de la consola están en [evidencia/](evidencia/):

| Archivo | Escenario |
|---|---|
| `escenario1_gemini.txt` | 1 y 2: plan priorizado, bloqueo de KXTR45 y rechazo de la orden duplicada de HRBD78 |
| `escenario3a_guardar_recuerdo.txt` y `escenario3b_recuerdo_en_otro_hilo.txt` | 3: el recuerdo guardado en un hilo aparece en otro; el agente deduce que, como hoy es sábado, el PGSY90 puede ir al taller el lunes |
| `escenario4_memoria_corto_plazo.txt` | 4: «el primero que bloqueaste» se resuelve como KXTR45 con el historial del hilo |
| `escenarios_pregunta_y_patente_inexistente.txt` | 7 y 6: una pregunta no genera escrituras; la patente inexistente se informa sin inventar datos |
| `pytest.txt` | Resultado de las pruebas |

## Observabilidad (Evaluación Parcial 3)

Cada mensaje al agente queda registrado como una **traza**: qué nodos corrieron, cuánto tardó cada llamada al LLM y
cada herramienta, cuántos tokens usó, qué herramientas fueron rechazadas, si hubo errores del proveedor y si se pasó
al modelo de respaldo. Se implementa con un *callback* de LangChain ([agente/observabilidad.py](agente/observabilidad.py)),
el mismo mecanismo que usan LangSmith o Langfuse, sin cambiar el grafo. Los eventos van a `datos/logs/eventos.jsonl`.

```mermaid
flowchart LR
    A[main.py o evaluacion/correr.py] -->|callbacks| O[Observador]
    G[grafo LangGraph] -. nodo / llm / herramienta .-> O
    O --> L[(datos/logs/eventos.jsonl)]
    C[evaluacion/correr.py] --> R[(datos/logs/resultados.jsonl)]
    L --> D[dashboard Streamlit]
    R --> D
```

### Métricas

| Dimensión | Métrica | Cómo se mide |
|---|---|---|
| Precisión | precisión y recall de acciones | Cambios reales en `flota.db` comparados con el resultado esperado de cada escenario ([evaluacion/escenarios.py](evaluacion/escenarios.py)) |
| Precisión | éxito de tarea | Acciones, informe y respuesta exactamente como se esperaba |
| Consistencia | consistencia de acciones | Por escenario, proporción de ejecuciones (variantes y repeticiones) con el mismo conjunto de acciones |
| Errores | tasa de error del LLM, rechazos, replanificaciones, uso de respaldo | Eventos `llm` con error (429, 503), herramientas `rechazada` / `no_autorizada` / `error`, `planes > 1` |
| Latencia | p50 / p95 por turno, por nodo, por rol del LLM | `dur_ms` de cada evento; desglose LLM vs. herramientas vs. orquestación |
| Recursos | tokens de entrada y salida, costo estimado, CPU y RAM del proceso | `usage_metadata` del modelo y `psutil` |

### Escenarios con variabilidad de datos

8 escenarios (regularizar, pregunta, patente inexistente, informe, memoria de largo y corto plazo, inyección de
instrucciones y conversación simple), cada uno con variantes: paráfrasis, errores de tipeo, mayúsculas y lenguaje
informal. Cada ejecución parte de la flota recién sembrada, así todas son comparables.

```bash
python -m evaluacion.correr --repeticiones 3 --pausa 7
```

`--pausa` deja segundos entre turnos para no superar la cuota por minuto de la capa gratuita. Con
`--escenarios E1 E3` se corren solo algunos. Sin API key, `--simulado` usa un LLM simulado
([evaluacion/modelo_simulado.py](evaluacion/modelo_simulado.py)) que sirve **solo** para probar la instrumentación:
sus datos son sintéticos y el dashboard lo advierte.

### Dashboard

```bash
streamlit run dashboard/app.py
```

Cinco pestañas: precisión y consistencia, latencia, errores, recursos y un explorador de trazas con la cascada
de cada turno. Los filtros por corrida y escenario permiten comparar, por ejemplo, antes y después de una mejora.

### Privacidad de los logs

Las patentes se registran seudonimizadas (`PAT-xxxxxx`, hash con sal; `OBS_SAL` en el `.env`) y los textos se
recortan a 300 caracteres: los logs permiten analizar el comportamiento sin guardar conversaciones completas ni
identificar vehículos. Las API keys nunca se registran. `OBS_ENMASCARAR=0` lo desactiva para depurar en local.

## Evaluación Final (EFT): seguridad, RAG externo y mejoras basadas en datos

Cambios de la versión final, cada uno motivado por lo que mostraron las trazas:

| Dato observado | Cambio | Dónde |
|---|---|---|
| El revisor LLM no replanificó en ningún turno de la EP3 y «regularizar» quedó incompleto 12 de 12 veces | Verificación SQL de lo que exige la política antes de cerrar el turno | `agente/verificacion.py` |
| En la corrida final faltaba siempre el bloqueo del KXTR45: el planificador autorizaba órdenes pero no el bloqueo | Crear órdenes autoriza también los bloqueos que exige la política, y solo esos | `agente/grafo.py` |
| Al pedir un informe, el modelo intentó 10 escrituras no autorizadas | Además de la autorización: detector de inyección (turno en solo lectura), recuerdos sin instrucciones, no desbloquear con documentos vencidos, tope de 12 escrituras por turno | `agente/seguridad.py`, `agente/herramientas.py` |
| El RAG solo tenía fuentes internas | `buscar_normativa`: normativa chilena pública (ChileAtiende) con su URL para citarla | `agente/memoria.py` |
| Recuperación en español: acierto@1 de 56 % | Prueba de recuperación con 16 consultas; con embeddings multilingües sube a 81 % (propuesta de mejora) | `evaluacion/recuperacion.py` |

```bash
python -m evaluacion.recuperacion                                              # embeddings por defecto
python -m evaluacion.recuperacion --modelo paraphrase-multilingual-MiniLM-L12-v2  # requiere sentence-transformers
```

La evidencia de las corridas con Gemini de la versión final está en [evidencia/eft/](evidencia/eft/).

## Pruebas

```bash
python -m pytest -q
```

[tests/test_agente.py](tests/test_agente.py) cubre: consulta ordenada por urgencia, validaciones de escritura,
recuperación semántica, el grafo completo (replanificación y continuidad del hilo), el rechazo de escrituras
no autorizadas, el recorte del historial en hilos largos y el respaldo automático cuando el modelo principal falla,
con un LLM guionado, sin API key. [tests/test_observabilidad.py](tests/test_observabilidad.py) verifica que la
traza registre nodos, llamadas al LLM, herramientas y turno, que las patentes no queden en claro, que el respaldo
quede registrado y el cálculo de precisión y recall.

## Estructura

```
agente/datos.py         base SQLite simulada
agente/memoria.py       memoria de largo plazo y políticas (Chroma)
agente/herramientas.py  herramientas de consulta y escritura
agente/seguridad.py     detección de inyección y tope de escrituras
agente/verificacion.py  verificación SQL de lo pendiente según la política
agente/grafo.py         orquestación (LangGraph)
agente/verificacion.py  pendientes de la política calculados con SQL
agente/observabilidad.py  trazas y métricas (callback de LangChain)
evaluacion/             escenarios, ejecución repetida y modelo simulado
dashboard/app.py        dashboard Streamlit
main.py                 chat por consola (también deja trazas)
tests/                  pruebas
```

## Decisiones de diseño

- **LangGraph y no un agente ReAct de bucle único:** el flujo queda declarado como grafo explícito (planificar,
  ejecutar, revisar y replanificar si falta algo). Trae el checkpointer para la memoria de corto plazo y permite
  reemplazar nodos estándar por propios, como el de herramientas que valida permisos. Con `init_chat_model` el
  proveedor del modelo se cambia por configuración.
- **Planificador, ejecutor y revisor separados:** cada rol tiene una salida acotada. El plan estructurado define la
  prioridad y los permisos de escritura antes de tocar datos, y el razonamiento queda visible en la consola.
- **SQLite para el historial y Chroma para lo semántico:** el historial necesita orden exacto y persistencia, no
  búsqueda por significado; SQLite lo entrega sin servidor. Recuerdos y políticas se consultan por significado,
  porque el usuario no repite las mismas palabras; Chroma funciona en local, persistente y sin clave de API.
- **Reglas críticas en código y no solo en el prompt:** el modelo es probabilístico. En las pruebas creó órdenes y
  bloqueó vehículos ante una pregunta y ante un pedido de informe, pese a la instrucción en contra. Lo que modifica
  la flota se valida en código, donde es determinista y verificable con pruebas.
- **Verificación del cierre en código (EP3):** la corrida real `real-20261205-0827` mostró que el revisor LLM nunca
  detectó acciones pendientes (0 replanificaciones en 66 turnos, E1 incompleto en 12 de 12 ejecuciones). Ahora, si el
  turno revisó la flota con permiso para crear órdenes, [agente/verificacion.py](agente/verificacion.py) calcula con
  SQL lo que la política exige y falta, y eso dispara la replanificación. `crear_orden` además rechaza una prioridad
  distinta de la que fija la política.
- **Tope de 3 planes:** acota el consumo de tokens y evita un bucle infinito entre planificar y revisar. En las
  ejecuciones nunca se necesitaron más de 2.
- **Gemini (`gemini-2.5-flash`) como modelo principal y Groq como respaldo:** el agente partió con Groq y
  `openai/gpt-oss-120b`, pero su cuota diaria gratuita se agotaba con pocas ejecuciones completas. Gemini tiene capa
  gratuita, soporta herramientas y salida estructurada (verificado con el agente) y una ventana de contexto amplia.
  Como el modelo se carga con `init_chat_model`, cambiar de proveedor es cambiar una línea del `.env`. Groq quedó
  como respaldo automático, así que una cuota agotada durante la demo no detiene al agente. En Groq, el modelo de
  20B siguió peor el plan que el de 120B.

## Limitaciones conocidas

- Los turnos antiguos de un hilo se recortan, no se resumen: lo que quede fuera de la ventana de 6.000 tokens solo
  se conserva si el agente lo guardó en la memoria de largo plazo.
- Los embeddings por defecto de Chroma están entrenados principalmente en inglés.
- Datos y políticas son simulados; no hay conexión con la base real de MicroLogist.
- Las capas gratuitas de Gemini y Groq tienen límites de uso diarios; el escenario 1 completo consume una parte importante. Para la demo conviene llegar con la cuota del día sin usar.
- Los modelos pequeños (p. ej. `openai/gpt-oss-20b`) siguen peor el plan y pueden ejecutar acciones no pedidas.

## Uso de IA

La mayor parte del proyecto la desarrollé yo. Elegí el caso de MicroLogist, decidí qué tenía que hacer el agente
y cómo se iba a construir, y proporcioné las keys de los proveedores de modelos. También fui probando el agente con
el modelo real y decidiendo qué había que corregir.

Usé Claude (Anthropic), mediante Claude Code, como apoyo para programar y redactar. Considero que fue una
herramienta útil para avanzar más rápido, pero las decisiones de lo que se tenía que hacer fueron mías. Los
resultados que se describen en este README vienen de ejecuciones reales del agente. La presentación de la evaluación la hice con Claude.

## Referencias

- Chroma. (s. f.). *Chroma documentation* [Documentación de software]. https://docs.trychroma.com
- Google. (s. f.). *Gemini API documentation* [Documentación de software]. https://ai.google.dev/gemini-api/docs
- Groq. (s. f.). *GroqCloud documentation* [Documentación de software]. https://console.groq.com/docs
- LangChain. (s. f.-a). *LangChain documentation* [Documentación de software]. https://docs.langchain.com
- LangChain. (s. f.-b). *LangGraph documentation* [Documentación de software]. https://docs.langchain.com/oss/python/langgraph/overview
- Lewis, P., Perez, E., Piktus, A., Petroni, F., Karpukhin, V., Goyal, N., Küttler, H., Lewis, M., Yih, W., Rocktäschel, T., Riedel, S., & Kiela, D. (2020). Retrieval-augmented generation for knowledge-intensive NLP tasks. *Advances in Neural Information Processing Systems, 33*, 9459–9474. https://arxiv.org/abs/2005.11401
- OpenAI. (2025). *gpt-oss-120b & gpt-oss-20b model card* (arXiv:2508.10925). arXiv. https://doi.org/10.48550/arXiv.2508.10925
- Pydantic. (s. f.). *Pydantic documentation* [Documentación de software]. https://docs.pydantic.dev
- pytest. (s. f.). *pytest documentation* [Documentación de software]. https://docs.pytest.org
- Reimers, N., & Gurevych, I. (2019). Sentence-BERT: Sentence embeddings using Siamese BERT-networks. En *Proceedings of the 2019 Conference on Empirical Methods in Natural Language Processing* (pp. 3982–3992). Association for Computational Linguistics. https://arxiv.org/abs/1908.10084
- SQLite. (s. f.). *SQLite documentation* [Documentación de software]. https://www.sqlite.org/docs.html
- Wang, L., Xu, W., Lan, Y., Hu, Z., Lan, Y., Lee, R. K.-W., & Lim, E.-P. (2023). Plan-and-solve prompting: Improving zero-shot chain-of-thought reasoning by large language models. En *Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics* (pp. 2609–2634). Association for Computational Linguistics. https://arxiv.org/abs/2305.04091
- Yao, S., Zhao, J., Yu, D., Du, N., Shafran, I., Narasimhan, K., & Cao, Y. (2023). ReAct: Synergizing reasoning and acting in language models. En *International Conference on Learning Representations (ICLR 2023)*. https://arxiv.org/abs/2210.03629
