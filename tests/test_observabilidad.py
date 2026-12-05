import json

from langgraph.checkpoint.memory import MemorySaver

from agente.grafo import construir
from agente.observabilidad import clasificar, ejecutar_turno, enmascarar, ruta_logs
from evaluacion.correr import _semilla, comparar, foto, reiniciar_datos
from evaluacion.escenarios import ESCENARIOS
from evaluacion.modelo_simulado import ModeloSimulado


def _modelo(**kw):
    return ModeloSimulado(escala=0, p_429=0, p_olvido=0, p_insiste=0, **kw)


def test_enmascara_patentes_y_recorta():
    texto = enmascarar("Bloquea KXTR45 y la ab1234 " + "x" * 500)
    assert "KXTR45" not in texto and "ab1234" not in texto and "PAT-" in texto
    assert len(texto) <= 301
    assert enmascarar("KXTR45") == enmascarar("kxtr45")  # mismo seudónimo: se puede analizar sin revelar


def test_clasifica_resultados_de_herramientas():
    assert clasificar("Orden #3 creada") == "ok"
    assert clasificar("Rechazado: KXTR45 está en taller") == "rechazada"
    assert clasificar("Rechazada: el usuario no pidió usar crear_orden") == "no_autorizada"
    assert clasificar("Error al ejecutar crear_orden: x") == "error"


def test_traza_registra_nodos_llm_herramientas_y_turno():
    reiniciar_datos()
    agente = construir(_modelo(), MemorySaver())
    estado, r = ejecutar_turno(agente, "Revisa la flota y regulariza todo lo pendiente",
                               {"configurable": {"thread_id": "obs"}}, corrida="test", escenario="E1")
    eventos = [json.loads(l) for l in ruta_logs().read_text(encoding="utf-8").splitlines()]
    mios = [e for e in eventos if e["traza"] == r["traza"]]
    tipos = {e["tipo"] for e in mios}
    assert tipos == {"nodo", "llm", "herramienta", "turno"}
    assert {e["nodo"] for e in mios if e["tipo"] == "nodo"} == {"recuperar", "planificar", "ejecutar",
                                                                "herramientas", "revisar"}
    assert {e["rol"] for e in mios if e["tipo"] == "llm"} == {"planificador", "ejecutor", "revisor"}
    assert all(e["tokens_in"] > 0 for e in mios if e["tipo"] == "llm")
    assert any(e["resultado"] == "rechazada" for e in mios if e["tipo"] == "herramienta")  # orden duplicada
    assert r["n_llm"] >= 3 and r["dur_ms"] > 0 and not r["respaldo"]
    assert not any("KXTR45" in json.dumps(e) for e in mios)  # sin patentes en claro
    esperado = next(e for e in ESCENARIOS if e["id"] == "E1")["esperado"]
    m = comparar(_semilla(), foto(), esperado, r["respuesta_completa"])
    assert m["precision"] == 1 and m["recall"] == 1 and m["exito"]


def test_respaldo_queda_registrado():
    reiniciar_datos()
    agente = construir(_modelo(p_caida=1.0), MemorySaver(), _modelo(model="sim-respaldo"))
    _, r = ejecutar_turno(agente, "hola", {"configurable": {"thread_id": "obs2"}})
    assert r["respaldo"] and r["n_llm_error"] == 3 and r["modelos"] == ["sim-respaldo"]


def test_comparar_mide_precision_y_recall():
    antes = ({"A": "operativo"}, [], 0)
    despues = ({"A": "bloqueado"}, [("A", "documento", "alta"), ("B", "documento", "baja")], 0)
    esperado = {"estados": {"A": "bloqueado"}, "ordenes": [("A", "documento", "alta"), ("C", "mantencion", "media")]}
    m = comparar(antes, despues, esperado, "")
    assert m["correctas"] == 2 and m["precision"] == round(2 / 3, 3) and m["recall"] == round(2 / 3, 3)
    assert not m["exito"]
