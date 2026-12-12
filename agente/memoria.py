"""Memoria de largo plazo en Chroma: colecciones 'politicas' (interna), 'normativa' (externa) y 'recuerdos'."""
import uuid
from datetime import date

import chromadb

from .datos import DIR

# Políticas simuladas de Transportes Quillay (empresa ficticia).
POLITICAS = [
    "Un vehículo con revisión técnica, permiso de circulación o SOAP vencido no puede circular: "
    "debe quedar en estado 'bloqueado' y se crea una orden de tipo documento con prioridad alta.",
    "Un documento que vence en 15 días o menos genera una orden de tipo documento con prioridad media; "
    "si vence entre 16 y 30 días, prioridad baja. El vehículo sigue operativo.",
    "La mantención preventiva corresponde cada 10.000 km desde la última mantención. "
    "Si se supera ese kilometraje se crea una orden de tipo mantencion con prioridad media.",
    "Un vehículo que está en taller no se bloquea ni se le cambia el estado hasta que el taller lo libere, "
    "y no se duplica una orden que ya está abierta para el mismo vehículo y tipo.",
    "Cuando hay varias tareas pendientes se atienden primero los documentos vencidos, "
    "después los documentos próximos a vencer y al final las mantenciones preventivas.",
]

# Fuente externa: normativa chilena pública (ChileAtiende, Gobierno de Chile), resumida y con su URL para citarla.
# Se ingesta como instantánea fechada: la demo no depende de internet y cada respuesta puede citar la fuente.
FUENTE_RT = "https://www.chileatiende.gob.cl/fichas/23978"
FUENTE_PC = "https://www.chileatiende.gob.cl/fichas/9611"
NORMATIVA = [
    ("Revisión técnica semestral: la deben hacer cada seis meses los vehículos de carga de más de 1.750 kg, "
     "remolques y semirremolques, el transporte de personas de más de nueve asientos, taxis, vehículos-escuela, "
     "transporte escolar y vehículos a GLP o GNC. En la Región Metropolitana también las camionetas, jeeps y "
     "furgones de personas jurídicas.", FUENTE_RT),
    ("Revisión técnica anual: la hacen una vez al año los vehículos que no tienen otra periodicidad, como la "
     "mayoría de los vehículos particulares.", FUENTE_RT),
    ("Conducir un vehículo sin la revisión técnica vigente constituye una infracción grave. La revisión técnica "
     "vigente es además requisito para obtener o renovar el permiso de circulación de un vehículo usado.", FUENTE_RT),
    ("Permiso de circulación: los vehículos de carga, tractocamiones y maquinaria lo pagan en septiembre; los "
     "automóviles particulares, furgones y camionetas entre el 1 de febrero y el 31 de marzo (segunda cuota en "
     "agosto); taxis y buses en mayo.", FUENTE_PC),
    ("Para obtener el permiso de circulación se exige el SOAP vigente, que debe pagarse hasta el 31 de marzo de "
     "cada año y cubrir el período del permiso, la revisión técnica vigente en vehículos usados y no tener multas "
     "de tránsito impagas.", FUENTE_PC),
    ("Un vehículo sin permiso de circulación al día queda moroso, con intereses y multas, y puede ser retirado de "
     "circulación si es sorprendido en la vía pública.", FUENTE_PC),
]

_cliente = None


def _coleccion(nombre):
    # shortcut: embeddings en inglés; usar uno multilingüe si crecen las políticas
    global _cliente
    if _cliente is None:
        _cliente = chromadb.PersistentClient(path=str(DIR / "chroma"))
    col = _cliente.get_or_create_collection(nombre)
    if nombre == "politicas" and col.count() == 0:
        col.add(ids=[f"pol-{i}" for i in range(len(POLITICAS))], documents=POLITICAS,
                metadatas=[{"fuente": "Políticas internas de Transportes Quillay"}] * len(POLITICAS))
    if nombre == "normativa" and col.count() == 0:
        col.add(ids=[f"norma-{i}" for i in range(len(NORMATIVA))], documents=[t for t, _ in NORMATIVA],
                metadatas=[{"fuente": f} for _, f in NORMATIVA])
    return col


def buscar(nombre, consulta, k=3, con_fuente=False):
    col = _coleccion(nombre)
    if col.count() == 0:
        return []
    r = col.query(query_texts=[consulta], n_results=min(k, col.count()))
    if not con_fuente:
        return r["documents"][0]
    return [(d, (m or {}).get("fuente", nombre)) for d, m in zip(r["documents"][0], r["metadatas"][0])]


def guardar(texto):
    _coleccion("recuerdos").add(ids=[uuid.uuid4().hex], documents=[f"[{date.today().isoformat()}] {texto}"])
