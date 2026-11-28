"""Motor de reglas de transformacion: ¿puede este bulto convertirse en lo que pide el cliente?

Aplica las reglas del Word (data/reglas_transformacion.yaml) de forma determinista. El modelo
de lenguaje nunca decide si una transformacion es posible: solo la explica.

Principios:
- Nunca cambia el grado. Nunca agranda una medida. Nunca inventa un acabado: solo 2B -> 2B y
  No.1 -> 2B al laminar, con una reduccion de espesor entre el 50 % y el 75 %.
- Cada propuesta lleva la ruta, las operaciones y la regla aplicada (con su texto literal).
- Lo que el Word no aclara (laminar y despues cortar) no se propone como firme: se devuelve
  aparte como pendiente de confirmar con el mentor.

Rutas, de mejor a peor: exacto < corte < laminacion < sustitucion de dimensiones.
"""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from . import config

RUTA_REGLAS = config.RAIZ / "data" / "reglas_transformacion.yaml"
ORDEN_RUTA = {"exacto": 0, "corte": 1, "laminacion": 2, "laminacion+corte": 3, "sustitucion": 4}
EPS = 1e-6
BOBINAS = {"bobina", "fleje"}   # en el Excel ambos son bobinas (sin largo)


@dataclass(frozen=True)
class Pedido:
    """Lo que pide el cliente, ya traducido a datos del inventario."""

    euronormas: frozenset[str]
    formato: str
    espesor_mm: float
    acabados: tuple[str, ...] | None = None   # None = cualquiera
    ancho_mm: float | None = None
    largo_mm: float | None = None             # solo chapa
    cantidad_kg: float | None = None


@lru_cache(maxsize=4)
def cargar_reglas(ruta: Path = RUTA_REGLAS) -> dict:
    """Reglas del Word como datos."""
    with open(ruta, encoding="utf-8") as f:
        return yaml.safe_load(f)


# --- Utilidades ---------------------------------------------------------------------

def _igual(a, b) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) <= EPS


def _cabe(origen, pedido) -> bool:
    """La medida del bulto alcanza la pedida (pedido None = sin requisito)."""
    return pedido is None or (origen is not None and float(origen) + EPS >= float(pedido))


def _euronormas(bulto: dict) -> set[str]:
    return {e for e in (bulto.get("en") or "").split("/") if e}


def _medidas(espesor, ancho, largo) -> str:
    partes = [f"{espesor:g}"] + [f"{m:g}" for m in (ancho, largo) if m]
    return "x".join(partes)


def _merma_corte(bulto: dict, pedido: Pedido) -> float:
    """Fraccion del bulto que sobra al cortar a lo pedido (0 = nada)."""
    ancho = pedido.ancho_mm or bulto["ancho_mm"]
    sobra = 1 - ancho / bulto["ancho_mm"]
    if bulto["formato"] == "chapa" and pedido.formato == "chapa" and pedido.largo_mm and bulto["largo_mm"]:
        sobra = 1 - (ancho * pedido.largo_mm) / (bulto["ancho_mm"] * bulto["largo_mm"])
    return max(0.0, round(sobra, 3))


# --- Evaluacion de un bulto -----------------------------------------------------------

def evaluar(pedido: Pedido, bulto: dict, reglas: dict | None = None) -> dict | None:
    """Mejor forma de servir el pedido con este bulto, o None si ninguna regla lo permite.

    Comprueba otra vez grado, espesor y medidas: es la ultima barrera y no se fia de que el
    filtro previo lo hiciera.

    Returns:
        {ruta, operaciones: [{regla, descripcion}], resultado: {...}, merma, firme: bool} o None.
    """
    reglas = reglas or cargar_reglas()
    if not (_euronormas(bulto) & pedido.euronormas) or not bulto.get("espesor_mm"):
        return None
    acabado_ok = pedido.acabados is None or bulto.get("acabado") in pedido.acabados
    espesor_ok = _igual(bulto["espesor_mm"], pedido.espesor_mm)

    # 1 · Exacto: mismo formato, espesor, acabado y medidas
    if acabado_ok and espesor_ok and bulto["formato"] == pedido.formato \
            and (pedido.ancho_mm is None or _igual(bulto["ancho_mm"], pedido.ancho_mm)) \
            and (pedido.largo_mm is None or _igual(bulto["largo_mm"], pedido.largo_mm)):
        return _resultado("exacto", [], bulto, bulto["acabado"], pedido, merma=0.0)

    # 2 · Corte: mismo grado, acabado y espesor; solo se reducen medidas
    if acabado_ok and espesor_ok:
        corte = _corte(pedido, bulto, reglas)
        if corte:
            return _resultado("corte", [corte], bulto, bulto["acabado"], pedido, merma=_merma_corte(bulto, pedido))

    # 3 · Laminacion: bobina 2B/No.1 a menor espesor (50-75 %), resultado 2B
    lam = reglas["laminacion"]
    final = lam["acabados"].get(bulto.get("acabado"))
    if bulto["formato"] in lam["formatos_origen"] and final and \
            (pedido.acabados is None or final in pedido.acabados) and not espesor_ok:
        reduccion = 1 - pedido.espesor_mm / bulto["espesor_mm"]
        if lam["reduccion_min"] - EPS <= reduccion <= lam["reduccion_max"] + EPS:
            op = {"regla": lam["id"], "descripcion":
                  f"Laminar {bulto['formato']} {bulto['acabado']} {_medidas(bulto['espesor_mm'], bulto['ancho_mm'], None)} "
                  f"a {final} {_medidas(pedido.espesor_mm, bulto['ancho_mm'], None)} (reducción del {reduccion:.1%})"}
            laminado = {**bulto, "espesor_mm": pedido.espesor_mm, "acabado": final}
            sin_corte = pedido.formato in BOBINAS and pedido.formato == bulto["formato"] and \
                (pedido.ancho_mm is None or _igual(bulto["ancho_mm"], pedido.ancho_mm))
            if sin_corte:
                return _resultado("laminacion", [op], bulto, final, pedido, merma=0.0, reduccion=reduccion)
            corte = _corte(pedido, laminado, reglas)
            if corte:
                return _resultado("laminacion+corte", [op, corte], bulto, final, pedido,
                                  merma=_merma_corte(laminado, pedido), reduccion=reduccion,
                                  firme=bool(lam.get("encadenar_corte")))

    # 4 · Sustitucion de dimensiones: chapa con otras medidas, mismo grado, acabado y espesor
    sus = reglas["sustitucion_dimensiones"]
    if acabado_ok and espesor_ok and pedido.formato in sus["formatos"] and bulto["formato"] in sus["formatos"]:
        op = {"regla": sus["id"], "descripcion":
              f"Proponer chapa {_medidas(bulto['espesor_mm'], bulto['ancho_mm'], bulto['largo_mm'])} en lugar de "
              f"{_medidas(pedido.espesor_mm, pedido.ancho_mm, pedido.largo_mm)} (mismo grado, acabado y espesor)"}
        return _resultado("sustitucion", [op], bulto, bulto["acabado"], pedido, merma=None)
    return None


def _corte(pedido: Pedido, bulto: dict, reglas: dict) -> dict | None:
    """Operacion de corte de `bulto` a lo pedido, o None si la regla no lo permite."""
    if pedido.formato not in reglas["corte"]["destinos"].get(bulto["formato"], []):
        return None
    if not _cabe(bulto["ancho_mm"], pedido.ancho_mm):
        return None
    # De chapa a chapa el largo tiene que alcanzar; de una bobina sale el largo que haga falta.
    if bulto["formato"] == "chapa" and pedido.formato == "chapa" and not _cabe(bulto["largo_mm"], pedido.largo_mm):
        return None
    cambia = (pedido.formato != bulto["formato"]
              or (pedido.ancho_mm is not None and not _igual(bulto["ancho_mm"], pedido.ancho_mm))
              or (pedido.largo_mm is not None and not _igual(bulto["largo_mm"], pedido.largo_mm)))
    if not cambia:
        return None
    destino = _medidas(pedido.espesor_mm, pedido.ancho_mm, pedido.largo_mm if pedido.formato == "chapa" else None)
    origen = _medidas(bulto["espesor_mm"], bulto["ancho_mm"], bulto["largo_mm"])
    return {"regla": reglas["corte"]["id"],
            "descripcion": f"Cortar {bulto['formato']} {origen} a {pedido.formato} {destino}"}


def _resultado(ruta: str, operaciones: list[dict], bulto: dict, acabado: str, pedido: Pedido, merma, *,
               reduccion: float | None = None, firme: bool = True) -> dict:
    resultado = {
        "formato": pedido.formato if operaciones and ruta != "sustitucion" else bulto["formato"],
        "acabado": acabado, "espesor_mm": pedido.espesor_mm if ruta.startswith("laminacion") else bulto["espesor_mm"],
        "ancho_mm": pedido.ancho_mm or bulto["ancho_mm"] if ruta not in ("exacto", "sustitucion") else bulto["ancho_mm"],
        "largo_mm": bulto["largo_mm"] if ruta in ("exacto", "sustitucion") else pedido.largo_mm,
    }
    cubre_pct = None if pedido.cantidad_kg is None else min(100, round(100 * bulto["stock_kg"] / pedido.cantidad_kg))
    propuesta = {"ruta": ruta, "operaciones": operaciones, "resultado": resultado, "merma": merma, "firme": firme,
                 "cubre_cantidad": pedido.cantidad_kg is None or bulto["stock_kg"] >= pedido.cantidad_kg,
                 "cubre_pct": cubre_pct}
    if reduccion is not None:
        propuesta["reduccion_espesor"] = round(reduccion, 3)
    return propuesta


# --- Busqueda + evaluacion ------------------------------------------------------------

def proponer(pedido: Pedido, candidatos: list[dict], reglas: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Evalua los candidatos y devuelve (propuestas firmes, pendientes de confirmar), ordenadas.

    La sustitucion de dimensiones solo se ofrece si no hay ninguna otra ruta (lo dice el Word).
    """
    reglas = reglas or cargar_reglas()
    firmes, pendientes = [], []
    for bulto in candidatos:
        p = evaluar(pedido, bulto, reglas)
        if p is None:
            continue
        p["bulto"] = bulto
        (firmes if p["firme"] else pendientes).append(p)
    if reglas["sustitucion_dimensiones"].get("solo_si_no_hay_otra") and \
            any(p["ruta"] != "sustitucion" for p in firmes):
        firmes = [p for p in firmes if p["ruta"] != "sustitucion"]

    def orden(p: dict):
        """Dentro de cada ruta: menos material sobrante (merma, medidas mas cercanas, menor reduccion al
        laminar) y, a igualdad, el peso mas cercano a la cantidad pedida (sin cantidad, el de mas stock)."""
        b = p["bulto"]
        # Parecido a lo pedido solo si se pidieron medidas: sin ancho pedido no se premia lo estrecho.
        parecido = (abs(b["ancho_mm"] - pedido.ancho_mm) if pedido.ancho_mm else 0) + \
                   (abs((b["largo_mm"] or 0) - pedido.largo_mm) if pedido.largo_mm else 0)
        peso = abs((b["stock_kg"] or 0) - pedido.cantidad_kg) if pedido.cantidad_kg else -(b["stock_kg"] or 0)
        return (ORDEN_RUTA[p["ruta"]], not p["cubre_cantidad"], p["merma"] if p["merma"] is not None else 1.0,
                parecido, p.get("reduccion_espesor", 0.0), peso)

    # Lo pendiente de confirmar solo interesa si no hay ningun bulto exacto.
    if any(p["ruta"] == "exacto" for p in firmes):
        pendientes = []
    return sorted(firmes, key=orden), sorted(pendientes, key=orden)


def combinar(pedido: Pedido, propuestas: list[dict]) -> list[dict] | None:
    """Los menos bultos posibles que juntos suman la cantidad pedida, o None si no hace falta o no llega.

    Se prefiere la mejor ruta: primero se intenta solo con exactos; si no llega, con exactos y cortes, etc.
    Dentro de cada intento se cogen los bultos mas pesados primero (asi se usan los menos posibles).
    """
    if not pedido.cantidad_kg or any(p["cubre_cantidad"] for p in propuestas) or not propuestas:
        return None
    for nivel in sorted({ORDEN_RUTA[p["ruta"]] for p in propuestas}):
        usables = sorted((p for p in propuestas if ORDEN_RUTA[p["ruta"]] <= nivel),
                         key=lambda p: -(p["bulto"]["stock_kg"] or 0))
        elegidos, total = [], 0.0
        for p in usables:
            elegidos.append(p)
            total += p["bulto"]["stock_kg"] or 0
            if total + EPS >= pedido.cantidad_kg:
                return elegidos
    return None


def espesor_maximo_origen(espesor_pedido: float, reglas: dict | None = None) -> float:
    """El bulto mas grueso que podria laminarse hasta el espesor pedido (reduccion maxima)."""
    reglas = reglas or cargar_reglas()
    return espesor_pedido / (1 - reglas["laminacion"]["reduccion_max"])
