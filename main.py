"""Chat por consola. Uso: python main.py [hilo]   (el mismo hilo retoma la conversación anterior)."""
import os
import sqlite3
import sys

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langgraph.checkpoint.sqlite import SqliteSaver

from agente.datos import DIR
from agente.grafo import construir
from agente.observabilidad import ejecutar_turno


def mostrar(nodo, cambio):
    if cambio.get("contexto"):
        print(f"  [memoria] {cambio['contexto']}")
    if cambio.get("alerta"):
        print(f"  [seguridad] posible inyección de instrucciones («{cambio['alerta']}»): turno en solo lectura")
    if cambio.get("plan"):
        print("  [plan] " + " | ".join(cambio["plan"]))
    if cambio.get("pendiente"):
        print(f"  [replanificar] {cambio['pendiente']}")
    for m in cambio.get("messages", []):
        for llamada in getattr(m, "tool_calls", None) or []:
            print(f"  [herramienta] {llamada['name']}({llamada['args']})")
        if m.type == "tool":
            print(f"  [resultado] {m.content}")
        elif nodo == "ejecutar" and m.text:
            print(f"\nAgente: {m.text}")


def main():
    load_dotenv()
    hilo = sys.argv[1] if len(sys.argv) > 1 else "principal"
    DIR.mkdir(parents=True, exist_ok=True)
    llm = init_chat_model(os.environ.get("LLM_MODELO", "google_genai:gemini-2.5-flash"), temperature=0)
    respaldo = None
    if os.environ.get("LLM_RESPALDO", "").startswith("groq:") and not os.environ.get("GROQ_API_KEY"):
        print("  [aviso] sin modelo de respaldo: falta GROQ_API_KEY en el .env")
    elif os.environ.get("LLM_RESPALDO"):
        try:
            respaldo = init_chat_model(os.environ["LLM_RESPALDO"], temperature=0)
        except Exception as e:  # sigue sin respaldo
            print(f"  [aviso] sin modelo de respaldo: {e}")
    checkpointer = SqliteSaver(sqlite3.connect(DIR / "hilos.db", check_same_thread=False))
    agente = construir(llm, checkpointer, respaldo)
    config = {"configurable": {"thread_id": hilo}}
    print(f"Agente MicroLogist (hilo '{hilo}'). Escribe 'salir' para terminar.")
    if respaldo:
        print(f"Modelo: {os.environ.get('LLM_MODELO')} · respaldo: {os.environ['LLM_RESPALDO']}")
    while (texto := input("\nTú: ").strip()) != "salir":
        if not texto:
            continue
        # muestra cada paso del grafo y deja la traza en datos/logs/eventos.jsonl
        try:
            _, r = ejecutar_turno(agente, texto, config, al_paso=mostrar)
            print(f"  [traza {r['traza']}] {r['dur_ms'] / 1000:.1f}s · {r['n_llm']} llamadas LLM · "
                  f"{r['tokens_in'] + r['tokens_out']} tokens")
        except Exception as e:  # no bota la sesión
            print(f"  [error] {e}")


if __name__ == "__main__":
    main()
