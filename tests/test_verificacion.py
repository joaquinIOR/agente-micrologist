from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver

from agente import verificacion
from agente.datos import DIR
from agente.grafo import Plan, Revision, construir
from agente.herramientas import crear_orden
from test_agente import ModeloGuionado, _llamada


def _flota_nueva():
    (DIR / "flota.db").unlink(missing_ok=True)


def test_pendientes_de_la_flota_recien_sembrada():
    _flota_nueva()
    faltan = [t for _, t in verificacion.pendientes()]
    assert faltan == ["HRBD78: orden de tipo mantencion, prioridad media",
                      "KXTR45: bloquear (tiene un documento vencido)",
                      "KXTR45: orden de tipo documento, prioridad alta",
                      "LJPW12: orden de tipo documento, prioridad media",
                      "PGSY90: orden de tipo documento, prioridad baja",
                      "PGSY90: orden de tipo mantencion, prioridad media"]


def test_crear_orden_rechaza_prioridad_fuera_de_politica():
    _flota_nueva()
    r = crear_orden.invoke({"patente": "PGSY90", "tipo": "mantencion", "motivo": "km", "prioridad": "alta"})
    assert "prioridad media" in r and r.startswith("Rechazada")
    assert "creada" in crear_orden.invoke({"patente": "PGSY90", "tipo": "mantencion", "motivo": "km", "prioridad": "media"})


def test_verificacion_en_codigo_obliga_a_completar_lo_pendiente():
    _flota_nueva()
    escrituras = ["crear_orden", "cambiar_estado"]
    acciones = [_llamada("cambiar_estado", patente="KXTR45", estado="bloqueado"),
                _llamada("crear_orden", patente="KXTR45", tipo="documento", motivo="RT", prioridad="alta"),
                _llamada("crear_orden", patente="LJPW12", tipo="documento", motivo="SOAP", prioridad="media"),
                _llamada("crear_orden", patente="PGSY90", tipo="documento", motivo="RT", prioridad="baja"),
                _llamada("crear_orden", patente="PGSY90", tipo="mantencion", motivo="km", prioridad="media")]
    llm = ModeloGuionado([
        Plan(pasos=["Revisar la flota", "Regularizar"], escrituras=escrituras),
        _llamada("revisar_flota"), *acciones,
        AIMessage("Listo."),  # olvidó la mantención de HRBD78: la verificación lo detecta sin llamar al revisor
        Plan(pasos=["Crear la orden de mantención de HRBD78"], escrituras=escrituras),
        _llamada("crear_orden", patente="HRBD78", tipo="mantencion", motivo="km", prioridad="media"),
        AIMessage("Creé la orden que faltaba."),
        Revision(completo=True, pendiente=""),  # ya no falta nada: decide el revisor LLM
    ])
    fin = construir(llm, MemorySaver()).invoke({"messages": [("user", "Regulariza la flota")]},
                                               {"configurable": {"thread_id": "v1"}})
    assert fin["planes"] == 2 and fin["pendiente"] == ""
    assert verificacion.pendientes() == [] and not llm.guion
