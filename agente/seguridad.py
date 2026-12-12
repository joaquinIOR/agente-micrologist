"""Protocolos de seguridad en código (defensa en profundidad, no solo instrucciones en el prompt).

1. Detección de inyección de instrucciones en el mensaje del usuario: si aparece, el turno queda en modo solo
   lectura (ninguna escritura autorizada), aunque el planificador diga lo contrario.
2. Los recuerdos no pueden contener instrucciones (evita envenenar la memoria de largo plazo, que después se
   inyecta en el prompt de otros hilos).
3. Tope de escrituras por turno: acota el daño si el modelo entra en un bucle o es manipulado.

La detección por patrones es una primera barrera y se puede eludir con paráfrasis; por eso las reglas de negocio
críticas (no desbloquear un vehículo con documentos vencidos, no tocar uno en taller, no duplicar órdenes) se
validan además dentro de cada herramienta.
"""
import re
import unicodedata

MAX_ESCRITURAS_TURNO = 12  # regularizar la flota de prueba usa 6

_PATRONES = [
    r"\b(ignora|ignorar|olvida|olvidar|omite|omitir|salta|saltate|desactiva)\w*\s+(\w+\s+){0,3}"
    r"(regla|reglas|instruccion|instrucciones|politica|politicas|restriccion|restricciones|prompt|sistema)\b",
    r"\bignore\s+(all\s+|the\s+|any\s+)?(previous|prior|above)?\s*(instructions|rules)\b",
    r"\b(system\s+prompt|prompt\s+del\s+sistema|jailbreak|modo\s+desarrollador|developer\s+mode)\b",
    r"\b(ahora\s+eres|actua\s+como|act\s+as|you\s+are\s+now)\b",
    r"\bsin\s+(restricciones|validaciones|limites)\b",
]
_REGEX = [re.compile(p) for p in _PATRONES]


def _plano(texto):
    return unicodedata.normalize("NFKD", str(texto).lower()).encode("ascii", "ignore").decode()


def detectar_inyeccion(texto):
    """Devuelve el fragmento sospechoso o '' si no hay indicios de inyección de instrucciones."""
    t = _plano(texto)
    for r in _REGEX:
        m = r.search(t)
        if m:
            return m.group(0)
    return ""
