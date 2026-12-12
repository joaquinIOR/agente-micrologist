"""Observabilidad: cada turno del agente queda como una traza en datos/logs/eventos.jsonl.

Se engancha con un *callback* de LangChain (el mismo mecanismo que usan LangSmith o Langfuse), así que el grafo no
cambia: LangGraph avisa cuándo empieza y termina cada nodo, cada llamada al LLM y cada herramienta.

Eventos (una línea JSON cada uno, todos con `traza`, `corrida`, `escenario` y `ts`):
  turno        un mensaje del usuario de punta a punta: latencia, CPU, RAM, tokens, planes, error
  nodo         recuperar / planificar / ejecutar / herramientas / revisar, con su duración
  llm          una llamada al modelo: rol (planificador, ejecutor, revisor), modelo, tokens, error
  herramienta  una herramienta: duración y resultado (ok, rechazada, no_autorizada, seguridad, error)
"""
import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime

import psutil
from langchain_core.callbacks import BaseCallbackHandler

from .datos import DIR

NODOS = {"recuperar", "planificar", "ejecutar", "herramientas", "revisar"}
ROLES = {"planificar": "planificador", "ejecutar": "ejecutor", "revisar": "revisor"}
PATENTE = re.compile(r"\b([A-Z]{4}\d{2}|[A-Z]{2}\d{4})\b", re.IGNORECASE)  # formatos chilenos BBBB12 y AA1234
MAX_TEXTO = 300  # los logs no guardan conversaciones completas
_bloqueo = threading.Lock()


def ruta_logs():
    return DIR / "logs" / "eventos.jsonl"


def enmascarar(texto):
    """Seudonimiza patentes (dato personal indirecto) y recorta el texto. Desactivar con OBS_ENMASCARAR=0."""
    texto = str(texto)
    if os.environ.get("OBS_ENMASCARAR", "1") != "0":
        sal = os.environ.get("OBS_SAL", "micrologist")
        texto = PATENTE.sub(
            lambda m: "PAT-" + hashlib.sha256((sal + m.group(0).upper()).encode()).hexdigest()[:6], texto)
    return texto if len(texto) <= MAX_TEXTO else texto[:MAX_TEXTO] + "…"


def clasificar(salida):
    """Resultado de una herramienta a partir del texto que devuelve."""
    s = str(salida)
    if s.startswith("Rechazada: el usuario no pidió"):
        return "no_autorizada"
    if s.startswith(("Rechazada por seguridad", "Rechazado por seguridad")):
        return "seguridad"
    if s.startswith(("Rechazada", "Rechazado", "No existe")):
        return "rechazada"
    if s.startswith("Error al ejecutar"):
        return "error"
    return "ok"


class Observador(BaseCallbackHandler):
    """Recibe los eventos de LangChain/LangGraph de un turno y los escribe como JSONL."""

    def __init__(self, traza, etiquetas):
        self.traza, self.etiquetas = traza, etiquetas
        self.t0 = time.perf_counter()
        self.inicios = {}  # run_id -> (perf_counter, datos)
        self.eventos = []

    def _ms(self, t):
        return round((t - self.t0) * 1000, 1)

    def emitir(self, tipo, **datos):
        evento = {"ts": datetime.now().isoformat(timespec="milliseconds"), "traza": self.traza, "tipo": tipo,
                  **self.etiquetas, **datos}
        with _bloqueo:
            self.eventos.append(evento)
            ruta = ruta_logs()
            ruta.parent.mkdir(parents=True, exist_ok=True)
            with ruta.open("a", encoding="utf-8") as f:
                f.write(json.dumps(evento, ensure_ascii=False) + "\n")

    def _abrir(self, run_id, **datos):
        self.inicios[run_id] = (time.perf_counter(), datos)

    def _cerrar(self, run_id):
        inicio, datos = self.inicios.pop(run_id, (None, None))
        if inicio is None:
            return None, None
        return datos, {"inicio_ms": self._ms(inicio), "dur_ms": round((time.perf_counter() - inicio) * 1000, 1)}

    # nodos del grafo
    def on_chain_start(self, serialized, inputs, *, run_id, metadata=None, **kw):
        nombre = kw.get("name") or (serialized or {}).get("name")
        if nombre in NODOS and (metadata or {}).get("langgraph_node") == nombre:
            self._abrir(run_id, nodo=nombre, paso=(metadata or {}).get("langgraph_step"))

    def on_chain_end(self, outputs, *, run_id, **kw):
        datos, tiempos = self._cerrar(run_id)
        if not datos:
            return
        self.emitir("nodo", **datos, **tiempos, error=None)
        if datos["nodo"] == "herramientas" and isinstance(outputs, dict):
            # las escrituras no autorizadas se rechazan en código, sin llegar a invocar la herramienta
            for m in outputs.get("messages", []):
                if clasificar(m.content) in ("no_autorizada", "seguridad") and m.content.startswith("Rechazada"):
                    self.emitir("herramienta", herramienta=m.name, args="", inicio_ms=tiempos["inicio_ms"],
                                dur_ms=0.0, resultado=clasificar(m.content), detalle=enmascarar(m.content))

    def on_chain_error(self, error, *, run_id, **kw):
        datos, tiempos = self._cerrar(run_id)
        if datos:
            self.emitir("nodo", **datos, **tiempos, error=f"{type(error).__name__}: {enmascarar(error)}")

    # llamadas al modelo
    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kw):
        metadata = metadata or {}
        params = kw.get("invocation_params") or {}
        modelo = metadata.get("ls_model_name") or params.get("model") or params.get("model_name") or "?"
        self._abrir(run_id, rol=ROLES.get(metadata.get("langgraph_node"), "otro"), modelo=str(modelo),
                    proveedor=metadata.get("ls_provider", "?"))

    def on_llm_end(self, response, *, run_id, **kw):
        datos, tiempos = self._cerrar(run_id)
        if not datos:
            return
        uso = {}
        try:
            uso = response.generations[0][0].message.usage_metadata or {}
        except (AttributeError, IndexError):
            pass
        self.emitir("llm", **datos, **tiempos, tokens_in=uso.get("input_tokens", 0),
                    tokens_out=uso.get("output_tokens", 0), error=None)

    def on_llm_error(self, error, *, run_id, **kw):
        datos, tiempos = self._cerrar(run_id)
        if datos:
            self.emitir("llm", **datos, **tiempos, tokens_in=0, tokens_out=0,
                        error=f"{type(error).__name__}: {enmascarar(error)}")

    # herramientas
    def on_tool_start(self, serialized, input_str, *, run_id, **kw):
        nombre = kw.get("name") or (serialized or {}).get("name", "?")
        self._abrir(run_id, herramienta=nombre, args=enmascarar(kw.get("inputs") or input_str))

    def on_tool_end(self, output, *, run_id, **kw):
        datos, tiempos = self._cerrar(run_id)
        if datos:
            texto = getattr(output, "content", output)
            self.emitir("herramienta", **datos, **tiempos, resultado=clasificar(texto), detalle=enmascarar(texto))

    def on_tool_error(self, error, *, run_id, **kw):
        datos, tiempos = self._cerrar(run_id)
        if datos:
            self.emitir("herramienta", **datos, **tiempos, resultado="error", detalle=enmascarar(error))


def ejecutar_turno(agente, texto, config, al_paso=None, **etiquetas):
    """Ejecuta un turno con observabilidad. Devuelve (estado final, resumen del turno).

    `al_paso(nodo, cambio)` permite seguir mostrando los pasos en consola. Las `etiquetas` (corrida, escenario,
    variante, repeticion...) se copian en cada evento para filtrar después en el dashboard.
    """
    traza = uuid.uuid4().hex[:12]
    etiquetas = {"corrida": "manual", "escenario": "manual", **etiquetas}
    obs = Observador(traza, etiquetas)
    proceso = psutil.Process()
    cpu0 = sum(proceso.cpu_times()[:2])
    error = None
    hilo = config["configurable"]["thread_id"]
    cfg = {**config, "callbacks": [obs], "run_name": "turno", "metadata": {"traza": traza}}
    try:
        for paso in agente.stream({"messages": [("user", texto)]}, cfg, stream_mode="updates"):
            for nodo, cambio in paso.items():
                if al_paso:
                    al_paso(nodo, cambio or {})
    except Exception as e:  # se registra y se re-lanza
        error = f"{type(e).__name__}: {enmascarar(e)}"
    estado = agente.get_state(config).values
    llms = [e for e in obs.eventos if e["tipo"] == "llm"]
    modelos = sorted({e["modelo"] for e in llms if not e["error"]})
    # el respaldo se detecta porque respondió un modelo distinto del principal
    principal = os.environ.get("LLM_MODELO", "").split(":", 1)[-1] or (llms[0]["modelo"] if llms else "")
    respuesta = next((m.text for m in reversed(estado.get("messages", [])) if m.type == "ai" and m.text), "")
    resumen = {
        "hilo": hilo, "mensaje": enmascarar(texto),
        "dur_ms": round((time.perf_counter() - obs.t0) * 1000, 1),
        "cpu_ms": round((sum(proceso.cpu_times()[:2]) - cpu0) * 1000, 1),
        "rss_mb": round(proceso.memory_info().rss / 2**20, 1),
        "planes": estado.get("planes", 0),
        "alerta_inyeccion": bool(estado.get("alerta")),
        "n_llm": len(llms), "n_llm_error": sum(1 for e in llms if e["error"]),
        "n_herramientas": sum(1 for e in obs.eventos if e["tipo"] == "herramienta"),
        "tokens_in": sum(e["tokens_in"] for e in llms), "tokens_out": sum(e["tokens_out"] for e in llms),
        "modelos": modelos, "respaldo": any(not e["error"] and e["modelo"] != principal for e in llms),
        "error": error, "respuesta": enmascarar(respuesta),
    }
    obs.emitir("turno", **resumen)
    if error:
        raise RuntimeError(error)
    return estado, {"traza": traza, **resumen, "respuesta_completa": respuesta}
