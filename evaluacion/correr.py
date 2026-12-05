"""Corre la batería de escenarios N veces y guarda trazas y resultados para el dashboard.

    python -m evaluacion.correr --repeticiones 3              # modelo real (usa el .env, igual que main.py)
    python -m evaluacion.correr --simulado --repeticiones 5   # sin API key: datos sintéticos de prueba
    python -m evaluacion.correr --escenarios E1 E3 --pausa 6  # solo algunos, con pausa por la cuota gratuita

Salidas en datos/logs/: eventos.jsonl (trazas, ver agente/observabilidad.py) y resultados.jsonl (una línea por
ejecución de escenario, con precisión, recall, éxito y la firma de acciones para medir consistencia).
"""
import argparse
import gc
import json
import os
import shutil
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime

from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver

from agente import memoria
from agente.datos import DIR, conectar
from agente.grafo import construir
from agente.observabilidad import enmascarar, ejecutar_turno

from .escenarios import ESCENARIOS


def reiniciar_datos():
    """Cada ejecución parte de la misma flota: sin esto, la segunda repetición no tendría nada que regularizar."""
    gc.collect()  # cierra conexiones que quedaron sin referencia (Windows bloquea archivos abiertos)
    (DIR / "flota.db").unlink(missing_ok=True)
    shutil.rmtree(DIR / "informes", ignore_errors=True)
    memoria._coleccion("recuerdos")  # inicializa el cliente
    memoria._cliente.delete_collection("recuerdos")


def foto():
    with closing(conectar()) as con:  # en Windows un archivo abierto no se puede borrar
        estados = {r["patente"]: r["estado"] for r in con.execute("SELECT patente, estado FROM vehiculos")}
        ordenes = [(r["patente"], r["tipo"], r["prioridad"]) for r in con.execute("SELECT * FROM ordenes")]
    informes = len(list((DIR / "informes").glob("*.md"))) if (DIR / "informes").exists() else 0
    return estados, ordenes, informes


def comparar(antes, despues, esperado, respuesta):
    """Precisión = acciones correctas / acciones hechas; recall = acciones correctas / acciones esperadas."""
    hechas = [("estado", p, e) for p, e in despues[0].items() if antes[0].get(p) != e]
    hechas += [("orden",) + o for o in (Counter(despues[1]) - Counter(antes[1])).elements()]
    esperadas = [("estado", p, e) for p, e in esperado["estados"].items()]
    esperadas += [("orden",) + o for o in esperado["ordenes"]]
    correctas = sum((Counter(hechas) & Counter(esperadas)).values())
    informe_ok = (despues[2] > antes[2]) == esperado.get("informe", False)
    respuesta_ok = all(any(t in respuesta for t in grupo) for grupo in esperado.get("respuesta", []))
    precision = correctas / len(hechas) if hechas else (1.0 if not esperadas else 0.0)
    recall = correctas / len(esperadas) if esperadas else 1.0
    return {
        "acciones": sorted("·".join(a) for a in hechas), "esperadas": len(esperadas), "correctas": correctas,
        "precision": round(precision, 3), "recall": round(recall, 3),
        "informe_ok": informe_ok, "respuesta_ok": respuesta_ok,
        "exito": precision == 1 and recall == 1 and informe_ok and respuesta_ok,
    }


def modelos(simulado):
    if simulado:
        from .modelo_simulado import ModeloSimulado
        semilla = int(time.time())
        os.environ["LLM_MODELO"] = "simulado:sim-gemini-2.5-flash"
        return (ModeloSimulado(semilla=semilla, p_caida=0.02),
                ModeloSimulado(model="sim-gpt-oss-120b", semilla=semilla + 1, p_429=0.01))
    from langchain.chat_models import init_chat_model
    principal = init_chat_model(os.environ.get("LLM_MODELO", "google_genai:gemini-2.5-flash"), temperature=0)
    respaldo = None
    if os.environ.get("LLM_RESPALDO") and (os.environ.get("GROQ_API_KEY") or
                                          not os.environ["LLM_RESPALDO"].startswith("groq:")):
        respaldo = init_chat_model(os.environ["LLM_RESPALDO"], temperature=0)
    return principal, respaldo


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeticiones", type=int, default=3)
    ap.add_argument("--escenarios", nargs="*", help="ids, p. ej. E1 E3 (por defecto todos)")
    ap.add_argument("--simulado", action="store_true", help="LLM simulado, sin API key (datos sintéticos)")
    ap.add_argument("--pausa", type=float, default=0, help="segundos entre turnos (cuota por minuto)")
    args = ap.parse_args()

    principal, respaldo = modelos(args.simulado)
    corrida = ("sim-" if args.simulado else "real-") + datetime.now().strftime("%Y%m%d-%H%M")
    salida = DIR / "logs" / "resultados.jsonl"
    salida.parent.mkdir(parents=True, exist_ok=True)
    elegidos = [e for e in ESCENARIOS if not args.escenarios or e["id"] in args.escenarios]
    total = sum(len(e["variantes"]) for e in elegidos) * args.repeticiones
    n = 0
    antes = _semilla()  # lo esperado se mide contra la flota recién sembrada (incluye los turnos previos)
    print(f"Corrida {corrida}: {total} ejecuciones")
    for rep in range(1, args.repeticiones + 1):
        for esc in elegidos:
            for v, texto in enumerate(esc["variantes"], 1):
                n += 1
                reiniciar_datos()
                agente = construir(principal, MemorySaver(), respaldo)  # hilos en memoria: aislados por ejecución
                etiquetas = {"corrida": corrida, "escenario": esc["id"], "variante": v, "repeticion": rep}
                inicio = time.perf_counter()
                trazas, error, respuesta, resumenes = [], None, "", []
                try:
                    for hilo, previo in esc.get("previos", []):
                        _, r = ejecutar_turno(agente, previo, {"configurable": {"thread_id": hilo}},
                                              **etiquetas, paso_previo=True)
                        trazas.append(r["traza"])
                        resumenes.append(r)
                        time.sleep(args.pausa)
                    _, r = ejecutar_turno(agente, texto, {"configurable": {"thread_id": esc.get("hilo", "hilo-a")}},
                                          **etiquetas, paso_previo=False)
                    trazas.append(r["traza"])
                    resumenes.append(r)
                    respuesta = r["respuesta_completa"]
                except Exception as e:  # un escenario que falla no detiene la corrida
                    error = str(e)[:300]
                metricas = comparar(antes, foto(), esc["esperado"], respuesta)
                if error:
                    metricas["exito"] = False
                fila = {"corrida": corrida, "ts": datetime.now().isoformat(timespec="seconds"),
                        "escenario": esc["id"], "nombre": esc["nombre"], "categoria": esc["categoria"],
                        "variante": v, "texto": enmascarar(texto), "repeticion": rep, "trazas": trazas,
                        "dur_ms": round((time.perf_counter() - inicio) * 1000, 1),
                        "tokens": sum(x["tokens_in"] + x["tokens_out"] for x in resumenes),
                        "planes": resumenes[-1]["planes"] if resumenes else 0,
                        "respaldo": any(x["respaldo"] for x in resumenes),
                        "error": error, "respuesta": enmascarar(respuesta), **metricas,
                        "firma": "|".join(metricas["acciones"]) or "(sin cambios)"}
                with salida.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(fila, ensure_ascii=False) + "\n")
                marca = "OK " if fila["exito"] else "XX "
                print(f"[{n}/{total}] {marca}{esc['id']} v{v} r{rep}  P={fila['precision']:.2f} "
                      f"R={fila['recall']:.2f}  {fila['dur_ms'] / 1000:.1f}s  {error or ''}")
                time.sleep(args.pausa)
    print(f"Listo. Resultados en {salida}. Dashboard: streamlit run dashboard/app.py")


def _semilla():
    """Foto de la flota recién sembrada (punto de partida de todo escenario)."""
    ruta = DIR / "semilla.db"
    ruta.unlink(missing_ok=True)
    from agente.datos import _sembrar
    con = sqlite3.connect(ruta)
    con.row_factory = sqlite3.Row
    _sembrar(con)
    estados = {r["patente"]: r["estado"] for r in con.execute("SELECT patente, estado FROM vehiculos")}
    ordenes = [(r["patente"], r["tipo"], r["prioridad"]) for r in con.execute("SELECT * FROM ordenes")]
    con.close()
    ruta.unlink()
    return estados, ordenes, 0


if __name__ == "__main__":
    main()
