"""Evalúa la recuperación semántica (la parte "R" del RAG) con consultas etiquetadas.

    python -m evaluacion.recuperacion                     # embeddings por defecto de Chroma (all-MiniLM-L6-v2, inglés)
    python -m evaluacion.recuperacion --modelo paraphrase-multilingual-MiniLM-L12-v2   # requiere sentence-transformers

Métricas: acierto@1 (el primer documento es el correcto) y acierto@k (el correcto está entre los k primeros),
además del MRR (rango recíproco medio). Cada consulta usa palabras distintas a las del documento esperado, como
lo haría un usuario real.
"""
import argparse
import json

import chromadb

from agente.memoria import NORMATIVA, POLITICAS

# (colección, consulta, índice del documento esperado)
CONSULTAS = [
    ("politicas", "¿qué hago si un camión tiene la revisión técnica vencida?", 0),
    ("politicas", "el SOAP de la furgoneta vence en 10 días, ¿qué prioridad le doy?", 1),
    ("politicas", "¿cada cuántos kilómetros toca la mantención?", 2),
    ("politicas", "¿puedo bloquear un camión que está en reparación?", 3),
    ("politicas", "hay varias cosas pendientes, ¿por cuál parto?", 4),
    ("politicas", "permiso de circulación caducado, ¿el vehículo puede salir a ruta?", 0),
    ("politicas", "un documento vence en tres semanas", 1),
    ("politicas", "¿le creo otra orden si ya tiene una abierta?", 3),
    ("normativa", "¿cada cuánto hace la revisión técnica un camión de carga?", 0),
    ("normativa", "¿cada cuánto tiempo revisa un auto particular?", 1),
    ("normativa", "¿qué pasa si me pillan manejando sin revisión técnica?", 2),
    ("normativa", "¿en qué mes pagan los camiones el permiso de circulación?", 3),
    ("normativa", "¿qué necesito para sacar el permiso de circulación?", 4),
    ("normativa", "¿qué pasa si no pago el permiso de circulación?", 5),
    ("normativa", "¿hasta cuándo se paga el seguro obligatorio?", 4),
    ("normativa", "periodicidad de inspección de vehículos pesados", 0),
]


def evaluar(modelo=None, k=3):
    cliente = chromadb.EphemeralClient()
    kwargs = {}
    if modelo:
        from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
        kwargs["embedding_function"] = SentenceTransformerEmbeddingFunction(model_name=modelo)
    docs = {"politicas": POLITICAS, "normativa": [t for t, _ in NORMATIVA]}
    cols = {}
    for nombre, textos in docs.items():
        col = cliente.get_or_create_collection(f"eval-{nombre}", **kwargs)
        col.add(ids=[str(i) for i in range(len(textos))], documents=textos)
        cols[nombre] = col
    filas = []
    for nombre, consulta, esperado in CONSULTAS:
        ids = [int(i) for i in cols[nombre].query(query_texts=[consulta], n_results=k)["ids"][0]]
        rango = ids.index(esperado) + 1 if esperado in ids else None
        filas.append({"coleccion": nombre, "consulta": consulta, "rango": rango})
    n = len(filas)
    resumen = {
        "modelo": modelo or "all-MiniLM-L6-v2 (por defecto)", "k": k, "consultas": n,
        "acierto@1": round(sum(f["rango"] == 1 for f in filas) / n, 3),
        f"acierto@{k}": round(sum(f["rango"] is not None for f in filas) / n, 3),
        "mrr": round(sum(1 / f["rango"] for f in filas if f["rango"]) / n, 3),
    }
    return resumen, filas


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--modelo", help="modelo de sentence-transformers (por defecto, el de Chroma)")
    ap.add_argument("-k", type=int, default=3)
    a = ap.parse_args()
    resumen, filas = evaluar(a.modelo, a.k)
    for f in filas:
        print(f"  {'✓' if f['rango'] == 1 else ('~' if f['rango'] else '✗')} [{f['coleccion']}] {f['consulta']} "
              f"→ rango {f['rango'] or '-'}")
    print(json.dumps(resumen, ensure_ascii=False))
