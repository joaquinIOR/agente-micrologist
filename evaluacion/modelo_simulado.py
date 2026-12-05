"""LLM simulado para probar la observabilidad SIN API key ni cuota.

NO reemplaza al modelo real: sirve para verificar que trazas, métricas y dashboard funcionan. Los datos que genera
son sintéticos y deben rotularse así. Para el informe se usan las corridas con Gemini/Groq.

Imita lo que se vio en las pruebas con Gemini: interpreta la solicitud por palabras clave (por eso falla con
errores de tipeo), aplica la política leyendo los resultados de las herramientas, a veces da por terminado antes
de tiempo (el revisor suele detectarlo y se replanifica), a veces intenta bloquear un vehículo en taller, y sufre
límites por minuto (429) y caídas del proveedor (que activan el respaldo).
"""
import json
import random
import re
import time
import unicodedata
import uuid
from types import SimpleNamespace
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

PATENTE = re.compile(r"\b([A-Z]{4}\d{2})\b", re.IGNORECASE)
REVISION = "[Revisión automática]"


class ErrorSimulado(Exception):
    def __init__(self, msg, status_code=None, espera=1):
        super().__init__(msg)
        self.status_code = status_code
        self.response = SimpleNamespace(headers={"retry-after": str(espera)})


def _plano(texto):
    return unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()


def _intencion(texto):
    t = _plano(texto)
    if any(p in t for p in ("recuerda", "recordar", "anota", "ten en cuenta")):
        return "recordar"
    if any(p in t for p in ("informe", "reporte")):
        return "informe"
    if any(p in t for p in ("regulariza", "pendiente", "orden", "bloquea", "pon al dia", "arregla")):
        return "accion"
    if "?" in texto or any(p in t for p in ("como esta", "cuando", "que paso", "estado de")):
        return "pregunta"
    return "charla"


class ModeloSimulado(BaseChatModel):
    model: str = "sim-gemini-2.5-flash"
    semilla: int = 0
    escala: float = 0.25  # multiplica las latencias simuladas
    p_429: float = 0.05  # límite por minuto
    p_caida: float = 0.0  # caída del proveedor (activa el respaldo)
    p_olvido: float = 0.08  # termina antes de completar el plan
    p_insiste: float = 0.3  # intenta bloquear un vehículo en taller
    rng: Any = None
    caida: int = 0
    olvido: bool = False

    def model_post_init(self, _):
        self.rng = random.Random(self.semilla)

    @property
    def _llm_type(self):
        return "simulado"

    def bind_tools(self, tools, **kw):
        return self.bind(rol="ejecutor")

    def with_structured_output(self, schema, **kw):
        return self.bind(rol=schema.__name__) | RunnableLambda(
            lambda m: schema(**m.additional_kwargs["estructura"]))

    # ---------------------------------------------------------------------------------------------------------
    def _generate(self, messages, stop=None, run_manager=None, rol="ejecutor", **kw):
        r = self.rng
        tokens_in = sum(len(str(m.content)) for m in messages) // 4
        base = {"Plan": 1.2, "Revision": 0.7, "ejecutor": 0.9}[rol]
        time.sleep(self.escala * (base + tokens_in / 2500) * r.lognormvariate(0, 0.35))
        if self.caida or r.random() < self.p_caida:
            self.caida = (self.caida or 4) - 1
            raise ErrorSimulado("503 Service Unavailable (simulado)", status_code=503)
        if r.random() < self.p_429:
            raise ErrorSimulado("429 Resource exhausted: límite por minuto (simulado)", status_code=429)
        mensaje = {"Plan": self._planificar, "Revision": self._revisar, "ejecutor": self._ejecutar}[rol](messages)
        salida = json.dumps(mensaje.additional_kwargs.get("estructura", "")) + str(mensaje.content) + \
            json.dumps([c["args"] for c in mensaje.tool_calls], ensure_ascii=False)
        mensaje.usage_metadata = {"input_tokens": tokens_in, "output_tokens": len(salida) // 4 + 15,
                                  "total_tokens": tokens_in + len(salida) // 4 + 15}
        mensaje.response_metadata = {"model_name": self.model}
        return ChatResult(generations=[ChatGeneration(message=mensaje)])

    def _get_ls_params(self, stop=None, **kw):
        return {"ls_provider": "simulado", "ls_model_name": self.model, "ls_model_type": "chat"}

    # --- planificador ----------------------------------------------------------------------------------------
    def _planificar(self, messages):
        conversacion = str(messages[-1].content)
        usuario = [l for l in conversacion.splitlines() if l.startswith("usuario: ")]
        ultimo = usuario[-1][9:] if usuario else ""
        if ultimo.startswith(REVISION):
            reales = [u for u in usuario if not u[9:].startswith(REVISION)]
            intencion = _intencion(reales[-1][9:]) if reales else "accion"
            pasos = ["Revisar lo que falta", "Completar las acciones pendientes"]
        else:
            intencion = _intencion(ultimo)
            pasos = {"recordar": ["Guardar el recuerdo"],
                     "informe": ["Consultar el estado de la flota", "Redactar el informe"],
                     "accion": ["Consultar la flota", "Consultar la política", "Atender documentos vencidos",
                                "Atender documentos por vencer", "Atender mantenciones"],
                     "pregunta": ["Consultar el vehículo o la flota", "Responder"],
                     "charla": []}[intencion]
        escrituras = {"recordar": ["guardar_recuerdo"], "informe": ["redactar_informe"],
                      "accion": ["crear_orden", "cambiar_estado"]}.get(intencion, [])
        return AIMessage("", additional_kwargs={"estructura": {"pasos": pasos, "escrituras": escrituras}})

    # --- revisor ---------------------------------------------------------------------------------------------
    def _revisar(self, messages):
        if self.olvido and self.rng.random() < 0.8:  # el revisor suele detectar lo que quedó sin hacer
            self.olvido = False
            return AIMessage("", additional_kwargs={"estructura": {
                "completo": False, "pendiente": "Quedaron pendientes sin orden de trabajo"}})
        self.olvido = False
        return AIMessage("", additional_kwargs={"estructura": {"completo": True, "pendiente": ""}})

    # --- ejecutor --------------------------------------------------------------------------------------------
    def _ejecutar(self, messages):
        sistema = str(messages[0].content)
        autorizadas = re.search(r"autorizadas en esta solicitud: ([^.]*)\.", sistema).group(1)
        # turno actual: desde el último mensaje real del usuario
        inicio = max(i for i, m in enumerate(messages)
                     if m.type == "human" and not str(m.content).startswith(REVISION))
        pedido = str(messages[inicio].content)
        intencion = _intencion(pedido)
        turno = messages[inicio:]
        llamadas = [c for m in turno if m.type == "ai" for c in m.tool_calls]
        resultados = {m.name: m.content for m in turno if m.type == "tool"}
        hechas = {(c["name"], json.dumps(c["args"], sort_keys=True)) for c in llamadas}

        def llamar(*pares):
            nuevas = [(n, a) for n, a in pares if (n, json.dumps(a, sort_keys=True)) not in hechas]
            if not nuevas:
                return None
            return AIMessage("", tool_calls=[{"name": n, "args": a, "id": uuid.uuid4().hex[:8]} for n, a in nuevas])

        patentes = [p.upper() for p in PATENTE.findall(pedido)]
        if intencion == "recordar" and "guardar_recuerdo" in autorizadas:
            return llamar(("guardar_recuerdo", {"texto": pedido})) or self._responder("Lo dejé registrado.")
        if "que paso con el primero" in _plano(pedido):
            previas = [c["args"].get("patente") for m in messages[:inicio] if m.type == "ai"
                       for c in m.tool_calls if c["name"] == "cambiar_estado"]
            return self._responder(f"El primero que bloqueé fue {previas[0]}." if previas
                                   else "No encuentro bloqueos anteriores en esta conversación.")
        if patentes and intencion in ("pregunta", "accion") and "consultar_vehiculo" not in resultados:
            return llamar(*[("consultar_vehiculo", {"patente": p}) for p in patentes])
        if not patentes and intencion in ("accion", "informe") and "revisar_flota" not in resultados:
            return llamar(("revisar_flota", {}))
        if intencion == "accion" and "buscar_politica" not in resultados:
            return llamar(("buscar_politica", {"consulta": "qué hacer con documentos vencidos, por vencer y mantención"}))

        if intencion == "accion":
            if patentes and "No existe" in resultados.get("consultar_vehiculo", ""):
                return self._responder(f"No existe un vehículo con patente {patentes[0]}; no realicé cambios.")
            pendientes = self._acciones(resultados, patentes, pedido)
            pendientes = [(n, a) for n, a in pendientes if (n, json.dumps(a, sort_keys=True)) not in hechas]
            if pendientes and llamadas and self.rng.random() < self.p_olvido:
                self.olvido = True  # da por terminado antes de tiempo
                pendientes = []
            if pendientes:
                return llamar(*pendientes[:2])
            rechazos = [m.content for m in turno if m.type == "tool" and m.content.startswith("Rechaz")]
            hechos = [f"{c['name']}({', '.join(str(v) for v in c['args'].values())})" for c in llamadas
                      if c["name"] in ("crear_orden", "cambiar_estado")]
            return self._responder("Acciones realizadas: " + ("; ".join(hechos) or "ninguna") +
                                   (". Rechazos: " + " ".join(rechazos) if rechazos else "."))
        if intencion == "informe":
            if "redactar_informe" in autorizadas and "redactar_informe" not in resultados:
                return llamar(("redactar_informe", {"titulo": "Estado de la flota",
                                                    "contenido_markdown": resultados.get("revisar_flota", "")[:400]}))
            return self._responder("Informe generado. " + resultados.get("redactar_informe", ""))
        if intencion == "pregunta":
            ficha = resultados.get("consultar_vehiculo", "")
            if ficha.startswith("No existe"):
                return self._responder(ficha)
            extra = " Recuerda que el taller no recibe vehículos los sábados; puedes enviarlo el lunes." \
                if "sábado" in sistema and "taller" in _plano(pedido) else ""
            return self._responder(f"Estado consultado: {ficha[:160]}{extra}")
        return self._responder("Hola, ¿en qué te ayudo con la flota?")

    def _acciones(self, resultados, patentes, pedido):
        """Aplica la política a lo que devolvieron las herramientas."""
        if patentes and "bloquea" in _plano(pedido):
            return [("cambiar_estado", {"patente": p, "estado": "bloqueado"}) for p in patentes]
        try:
            flota = json.loads(resultados.get("revisar_flota", "{}"))
        except json.JSONDecodeError:
            return []
        acciones = []
        for d in flota.get("documentos", []):
            p, dias = d["patente"], d["dias_restantes"]
            if dias < 0:
                if d["estado"] != "en_taller" or self.rng.random() < self.p_insiste:
                    acciones.append(("cambiar_estado", {"patente": p, "estado": "bloqueado"}))
                prioridad = "alta"
            else:
                prioridad = "media" if dias <= 15 else "baja"
            acciones.append(("crear_orden", {"patente": p, "tipo": "documento", "prioridad": prioridad,
                                             "motivo": f"{d['tipo']} {'vencido' if dias < 0 else 'por vencer'}"}))
        for m in flota.get("mantenciones_atrasadas", []):
            acciones.append(("crear_orden", {"patente": m["patente"], "tipo": "mantencion", "prioridad": "media",
                                             "motivo": "mantención por kilometraje"}))
        return acciones

    def _responder(self, texto):
        return AIMessage(texto)
