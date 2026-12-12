"""Verificación determinista: qué exige la política y todavía no está hecho.

La corrida real (real-20261205-0827) mostró que el revisor (LLM) nunca detectó lo pendiente: 0 replanificaciones en
66 turnos, con E1 incompleto en 12 de 12 ejecuciones. El estado de la flota se puede calcular con SQL, así que el
cierre del turno no depende de que el modelo se dé cuenta.
"""
from contextlib import closing
from datetime import date

from .datos import conectar

KM_MANTENCION = 10000


def prioridad_documento(dias_restantes):
    """Política: vencido -> alta; vence en 15 días o menos -> media; entre 16 y 30 -> baja."""
    if dias_restantes < 0:
        return "alta"
    return "media" if dias_restantes <= 15 else "baja"


def prioridad_esperada(con, patente, tipo):
    """Prioridad que exige la política para una orden nueva, o None si la política no la exige."""
    if tipo == "mantencion":
        return "media"
    fila = con.execute("SELECT MIN(CAST(julianday(vence) - julianday(?) AS INTEGER)) AS dias FROM documentos "
                       "WHERE patente = ?", (date.today().isoformat(), patente)).fetchone()
    if fila["dias"] is None or fila["dias"] > 30:
        return None
    return prioridad_documento(fila["dias"])


def pendientes():
    """Acciones que la política exige sobre la flota y que todavía no se hicieron."""
    with closing(conectar()) as con:
        hoy = date.today().isoformat()
        faltan = []
        vehiculos = con.execute("SELECT * FROM vehiculos ORDER BY patente").fetchall()
        for v in vehiculos:
            p = v["patente"]
            abiertas = {r["tipo"] for r in con.execute(
                "SELECT tipo FROM ordenes WHERE patente = ? AND estado = 'abierta'", (p,))}
            dias = con.execute("SELECT MIN(CAST(julianday(vence) - julianday(?) AS INTEGER)) AS d FROM documentos "
                               "WHERE patente = ?", (hoy, p)).fetchone()["d"]
            if dias is not None and dias < 0 and v["estado"] == "operativo":
                faltan.append(("cambiar_estado", f"{p}: bloquear (tiene un documento vencido)"))
            if dias is not None and dias <= 30 and "documento" not in abiertas:
                faltan.append(("crear_orden", f"{p}: orden de tipo documento, prioridad {prioridad_documento(dias)}"))
            if v["km"] - v["km_ultima_mantencion"] > KM_MANTENCION and "mantencion" not in abiertas:
                faltan.append(("crear_orden", f"{p}: orden de tipo mantencion, prioridad media"))
        return faltan


def bloqueos_exigidos():
    """Patentes que la política obliga a bloquear ahora (documento vencido y vehículo operativo)."""
    return {texto.split(":")[0] for herramienta, texto in pendientes() if herramienta == "cambiar_estado"}
