"""Las herramientas que el modelo puede llamar.

Cada herramienta es una funcion normal de Python (recibe el inventario y unos
argumentos, devuelve un diccionario) mas una descripcion en JSON Schema, que es
lo unico que ve el modelo. REGISTRO une las dos cosas.

Todo sale de los datos reales: el modelo elige filtros, el codigo busca.
"""

import re

from . import diccionario, dominio, propiedades_fichas, transformaciones
from .datos import ErrorDatos, Inventario
from .roles import COMERCIAL, Rol

MAX_RESULTADOS = 8
MAX_FICHAS = 3
MAX_TEXTO_FICHA = 4000
CANDIDATOS_CATALOGO = 5    # grados por uso: con 3, a veces todos estaban sin stock  # caracteres por ficha: las 41 fichas tienen entre 2.100 y 6.000


class ErrorHerramienta(Exception):
    """Argumentos invalidos. El mensaje se le devuelve al modelo para que se corrija."""


# --- Utilidades ---------------------------------------------------------------

# Columnas que ve el modelo de cada bulto. stock_kg es el peso del bulto.
_COLUMNAS_VISIBLES = ("id", "grado", "norma", "formato", "acabado", "temple", "espesor_mm", "ancho_mm",
                      "largo_mm", "stock_kg", "papel")


def _visible(bulto: dict, **extra) -> dict:
    return {c: bulto.get(c) for c in _COLUMNAS_VISIBLES} | extra


def _numero(nombre: str, valor) -> float | None:
    if valor is None:
        return None
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        raise ErrorHerramienta(f"{nombre} debe ser un número, no {valor!r}") from None
    if numero <= 0:
        raise ErrorHerramienta(f"{nombre} debe ser mayor que 0")
    return numero


def _grados(inv: Inventario, valor) -> set[str] | None:
    """Euronormas del grado pedido, en cualquier designacion."""
    if valor is None:
        return None
    ens = inv.catalogo().resolver(valor)
    if not ens:
        raise ErrorHerramienta(
            f"Grado no reconocido: {valor!r}. Grados del catálogo: {', '.join(inv.catalogo().nombres())}. "
            "Si el cliente describe un uso en lugar de un grado, consulta la ficha técnica de los candidatos.")
    return ens


def _formato(valor) -> str | None:
    if valor is None:
        return None
    formato = dominio.normalizar_formato(valor)
    if formato is None:
        raise ErrorHerramienta(f"Formato no reconocido: {valor!r}. Válidos: {', '.join(dominio.FORMATOS)}")
    return formato


def _acabados(valor) -> list[str] | None:
    """Uno o varios acabados separados por comas ("BA, SBA"); las familias ("No.4") se expanden."""
    if valor is None:
        return None
    acabados: list[str] = []
    for parte in (p.strip() for p in str(valor).split(",") if p.strip()):
        expandidos = dominio.expandir_acabado(parte)
        if expandidos is None and dominio.acabado_y_temple(parte)[1]:
            raise ErrorHerramienta(f"{parte!r} no es un acabado sino un temple (dureza): usa el filtro temple.")
        if expandidos is None:
            raise ErrorHerramienta(
                f"Acabado no reconocido: {parte!r}. Válidos: {', '.join(dominio.acabados_validos())}. "
                "Si es una palabra coloquial (brillante, satinado...), tradúcela antes con buscar_catalogo.")
        acabados += [a for a in expandidos if a not in acabados]
    return acabados


def _temple(valor) -> str | None:
    """Estado de temple (dureza): 1/4 HT, 2/4 HT o 3/4 HT."""
    if valor is None:
        return None
    _, temple = dominio.acabado_y_temple(valor)
    if temple is None:
        raise ErrorHerramienta(f"Temple no reconocido: {valor!r}. Válidos: {', '.join(dominio.TEMPLES)}")
    return temple


def _cumple_largo(bulto: dict, largo_min) -> bool:
    """Una chapa debe ser al menos tan larga como lo pedido; bobinas y flejes no tienen largo."""
    return largo_min is None or bulto["largo_mm"] is None or bulto["largo_mm"] >= largo_min


def _ajuste(bulto: dict, ancho_min, largo_min, cantidad_kg) -> tuple[int, list[str]]:
    """Puntuacion 0-100 de lo bien que encaja un bulto, con el porque de cada descuento."""
    puntos, notas = 100.0, []
    if ancho_min and bulto["ancho_mm"] > ancho_min:
        exceso = (bulto["ancho_mm"] - ancho_min) / ancho_min
        puntos -= min(25, 5 + 20 * exceso)
        notas.append(f"requiere corte de ancho: de {bulto['ancho_mm']:g} a {ancho_min:g} mm")
    if largo_min and bulto["largo_mm"] and bulto["largo_mm"] > largo_min:
        exceso = (bulto["largo_mm"] - largo_min) / largo_min
        puntos -= min(15, 3 + 12 * exceso)
        notas.append(f"requiere corte de largo: de {bulto['largo_mm']:g} a {largo_min:g} mm")
    if cantidad_kg and bulto["stock_kg"] < cantidad_kg:
        cubierto = bulto["stock_kg"] / cantidad_kg
        puntos -= 50 * (1 - cubierto)
        notas.append(f"este bulto cubre el {cubierto:.0%} de los {cantidad_kg:g} kg pedidos")
    return round(puntos), notas or ["cumple todos los requisitos"]


def _desperdicio(bulto: dict, ancho_min, largo_min) -> float:
    """Material que sobra al cortar (mm de ancho + largo): a igual ajuste, menos sobrante primero."""
    sobra = (bulto["ancho_mm"] - ancho_min) if ancho_min else 0.0
    if largo_min and bulto["largo_mm"]:
        sobra += bulto["largo_mm"] - largo_min
    return sobra


# --- Herramienta 1: buscar_stock ----------------------------------------------

def buscar_stock(inv: Inventario, grado=None, formato=None, acabado=None, espesor_min=None,
                 espesor_max=None, ancho_min=None, largo_min=None, cantidad_kg=None, con_papel=None,
                 temple=None) -> dict:
    """Bultos del inventario que cumplen lo pedido, ordenados por ajuste."""
    grados, formato, acabados = _grados(inv, grado), _formato(formato), _acabados(acabado)
    numeros = {n: _numero(n, v) for n, v in (("espesor_min", espesor_min), ("espesor_max", espesor_max),
                                             ("ancho_min", ancho_min), ("largo_min", largo_min),
                                             ("cantidad_kg", cantidad_kg))}
    # filtros_aplicados se puede volver a pasar tal cual a buscar_stock (lo usan los avisos de reposicion).
    if con_papel is not None and not isinstance(con_papel, bool):
        raise ErrorHerramienta("con_papel debe ser true o false")
    temple = _temple(temple)
    filtros = {"grado": grado, "formato": formato, "acabado": acabado} | numeros | {"con_papel": con_papel,
                                                                                    "temple": temple}
    filtros = {k: v for k, v in filtros.items() if v is not None}
    interpretado = {k: v for k, v in (("euronormas", sorted(grados) if grados else None),
                                      ("acabados", acabados)) if v}

    encontrados = [b for b in inv.buscar(grados=grados, formato=formato, acabados=acabados,
                                         espesor_min=numeros["espesor_min"], espesor_max=numeros["espesor_max"],
                                         ancho_min=numeros["ancho_min"])
                   if b["stock_kg"] and _cumple_largo(b, numeros["largo_min"])
                   and (con_papel is None or bool(b["papel"]) == con_papel)
                   and (temple is None or b["temple"] == temple)]
    bultos = []
    for b in encontrados:
        puntos, notas = _ajuste(b, numeros["ancho_min"], numeros["largo_min"], numeros["cantidad_kg"])
        bultos.append((-puntos, _desperdicio(b, numeros["ancho_min"], numeros["largo_min"]), -b["stock_kg"],
                       _visible(b, ajuste=puntos, notas=notas)))
    bultos.sort(key=lambda t: t[:3])
    productos = [t[3] for t in bultos]
    sin_corte = {t[3]["id"] for t in bultos if not t[1]}   # desperdicio 0: sirven tal cual, sin cortar

    resultado = {
        "filtros_aplicados": filtros,
        "interpretado": interpretado,
        "total_con_stock": len(productos),
        "stock_total_kg": round(sum(p["stock_kg"] for p in productos), 1),
        "productos": productos[:MAX_RESULTADOS],
    }
    if not productos:
        resultado["aviso"] = ("Sin stock con estos filtros. Si hay grado, formato y espesor, prueba "
                              "proponer_transformaciones (corte o laminación de otro bulto).")
    elif len(productos) > MAX_RESULTADOS:
        resultado["aviso"] = (f"Se muestran los {MAX_RESULTADOS} mejores de {len(productos)}. "
                              "Añade filtros (ancho, largo, acabado) para afinar.")
    cantidad = numeros["cantidad_kg"]
    if cantidad and productos and not any(p["stock_kg"] >= cantidad for p in productos):
        # Los menos bultos posibles, entre TODOS los que cumplen (no solo los 8 mostrados). Criterio de
        # Acerinox: primero solo con los que sirven sin cortar; si no llegan, se admiten los que hay que cortar.
        # Dentro de cada intento, los mas pesados primero.
        for usables in ([p for p in productos if p["id"] in sin_corte], productos):
            elegidos, total = [], 0.0
            for p in sorted(usables, key=lambda p: -p["stock_kg"]):
                elegidos.append(p)
                total += p["stock_kg"]
                if total >= cantidad:
                    break
            if total >= cantidad:
                break
        if total >= cantidad:
            resultado["combinacion"] = {
                "bultos": [{"id": p["id"], "kg": p["stock_kg"]} for p in elegidos], "kg_total": round(total, 1),
                "nota": f"Ningún bulto cubre {cantidad:g} kg solo: estos {len(elegidos)} juntos sí (los menos posibles)."}
        else:
            resultado["aviso_cantidad"] = (f"Todo el stock que cumple suma {total:g} kg: no llega a {cantidad:g} kg. "
                                           "Dilo y, si hay grado, formato y espesor, prueba proponer_transformaciones.")
    return resultado


# --- Herramienta 2: ficha_tecnica ---------------------------------------------

def ficha_tecnica(inv: Inventario, grado) -> dict:
    """Texto real de las fichas del catalogo de Acerinox para un grado."""
    grados = _grados(inv, grado)
    catalogo = inv.catalogo()
    resultado = {"grado": grado, "designaciones": [catalogo.grado(en).resumen() for en in sorted(grados)]}
    fichas = inv.fichas(grados)
    if not fichas:
        resultado["aviso"] = "No hay ficha en el catálogo de Acerinox para este grado: no justifiques usos con ella."
        return resultado
    resultado["fichas"] = []
    for f in fichas[:MAX_FICHAS]:
        try:
            texto = inv.texto_ficha(f["fichero"])[:MAX_TEXTO_FICHA]
        except (ErrorDatos, OSError) as e:  # un PDF ilegible no debe tumbar la conversacion
            texto = f"(No se ha podido leer esta ficha: {e})"
        resultado["fichas"].append({"acx": f["acx"], "euronorma": f["en"], "familia": f["familia"],
                                    "fichero": f["fichero"], "texto": texto})
    if len(fichas) > MAX_FICHAS:
        resultado["aviso"] = (f"Hay {len(fichas)} fichas; se muestran {MAX_FICHAS}. "
                              "Pide una Euronorma o un ACX concreto para ver otra.")
    return resultado


# --- Herramienta 3: alternativas ----------------------------------------------

def alternativas(inv: Inventario, producto_id=None, grado=None, formato=None, acabado=None,
                 espesor_mm=None, ancho_min=None) -> dict:
    """Bultos parecidos cuando lo pedido no esta. Ninguno cumple del todo: el cliente debe aceptarlo."""
    if producto_id is not None:
        encontrados = inv.por_ids([producto_id])
        if not encontrados:
            raise ErrorHerramienta(f"No existe el bulto {producto_id!r} en el inventario.")
        ref = encontrados[0]
        grado, formato, acabado = ref["en"], ref["formato"], ref["acabado"]
        espesor_mm = ref["espesor_mm"]
        ancho_min = ancho_min if ancho_min is not None else ref["ancho_mm"]
    grados, formato, acabados = _grados(inv, grado), _formato(formato), _acabados(acabado)
    espesor_mm, ancho_min = _numero("espesor_mm", espesor_mm), _numero("ancho_min", ancho_min)
    if grados is None or formato is None:
        raise ErrorHerramienta("Hacen falta al menos grado y formato (o un producto_id).")

    base = dict(grados=grados, formato=formato, acabados=acabados, ancho_min=ancho_min)
    propuestas, vistos = [], {producto_id}

    def proponer(tipo: str, nota: str, filas: list[dict]) -> None:
        for f in [f for f in filas if f["id"] not in vistos][:3]:
            vistos.add(f["id"])
            propuestas.append(_visible(f, tipo=tipo, nota=nota))

    # 1. Espesor cercano (hasta un 25 % de diferencia), mismo grado, formato y acabado.
    if espesor_mm is not None:
        filas = [f for f in inv.buscar(**base, espesor_min=espesor_mm * 0.75, espesor_max=espesor_mm * 1.25)
                 if f["espesor_mm"] != espesor_mm]
        filas.sort(key=lambda f: (abs(f["espesor_mm"] - espesor_mm), -f["stock_kg"]))
        proponer("espesor_cercano", "NO cumple el espesor pedido: solo si el cliente lo acepta.", filas)

    # 2. Otro acabado superficial, mismo grado, formato y espesor.
    if acabados is not None:
        filas = [f for f in inv.buscar(**dict(base, acabados=None), espesor_min=espesor_mm, espesor_max=espesor_mm)
                 if f["acabado"] not in acabados]
        filas.sort(key=lambda f: -f["stock_kg"])
        proponer("otro_acabado", "NO cumple el acabado pedido: solo si el cliente lo acepta.", filas)

    referencia = {k: v for k, v in dict(grado=grado, formato=formato, acabado=acabado, espesor_mm=espesor_mm,
                                        ancho_min=ancho_min).items() if v is not None}
    resultado = {"referencia": referencia, "alternativas": propuestas[:MAX_RESULTADOS]}
    if not propuestas:
        resultado["aviso"] = "No hay alternativas con stock. Dilo con claridad; no propongas productos."
    return resultado


# --- Herramienta 4: buscar_catalogo -------------------------------------------

# Lo que parece una designacion de acero dentro de una frase: 304, 316L, 1.4404, S31603, ACX240.
_CODIGO = re.compile(r"\b(?:1\.4\d{3}\w*|S\d{5}|ACX\s?\d{3}|\d{3}[A-Za-z]{0,3})\b", re.IGNORECASE)


def _codigos(inv: Inventario, consulta: str, traducidos: set[str]) -> tuple[list[dict], list[str]]:
    """Designaciones citadas en la frase: las que existen (con su grado) y las que no.

    `traducidos` son expresiones que ya resolvio el diccionario ("310" -> 310S): no son desconocidas.
    """
    conocidos, desconocidos = [], []
    for m in _CODIGO.finditer(consulta):
        codigo = m.group(0)
        if re.fullmatch(r"\d{3}", codigo) and int(codigo) < 200:   # 100 kg, 150 mm: no son aceros
            continue
        if codigo.lower() in traducidos:
            continue
        ens = inv.catalogo().resolver(codigo)
        if ens:
            conocidos.append({"codigo": codigo, "grados": sorted({inv.catalogo().grado(en).nombre for en in ens}),
                              "euronormas": sorted(ens)})
        elif codigo not in desconocidos:
            desconocidos.append(codigo)
    return conocidos, desconocidos


def _stock_mismo_aisi(inv: Inventario, en: str) -> list[dict]:
    """Otras Euronormas del mismo grado AISI (mismo nombre en el catalogo) que si tienen stock."""
    grado = inv.catalogo().grado(en)
    if grado is None:
        return []
    hermanas = []
    for otro in inv.catalogo():
        if otro.en == en or otro.nombre != grado.nombre:
            continue
        bultos = inv.buscar(grados={otro.en})
        if bultos:
            hermanas.append({"en": otro.en, "acx": sorted(otro.acx), "aisi": otro.nombre, "bultos": len(bultos),
                             "kg": round(sum(b["stock_kg"] or 0 for b in bultos))})
    return hermanas


def _grados_por_uso(inv: Inventario, consulta: str) -> dict | None:
    """Grados que cumplen el uso según los datos de las fichas (propiedades_fichas), con su stock.
    Lo decide el código, no el modelo: el modelo elige entre ellos y cita el dato."""
    por_uso = propiedades_fichas.grados_por_uso(consulta, propiedades_fichas.tabla(inv))
    if not por_uso:
        return None
    for p in por_uso["por_uso"]:
        for g in p["grados"]:
            bultos = inv.buscar(grados={g["en"]})
            g["en_stock"] = {"bultos": len(bultos), "kg": round(sum(b["stock_kg"] or 0 for b in bultos))}
        p["grados"].sort(key=lambda g: -g["en_stock"]["kg"])   # primero lo que hay en stock
    por_uso["como_usarlo"] = (
        "Estos grados los ha calculado el código con los datos de las fichas de Acerinox (PREN y aplicaciones) "
        "y los criterios revisados por el equipo. Recomienda solo grados de esta lista; si hay cumplen_todos, "
        "de esa. Cita el dato que lo justifica y la ficha. Prefiere los que tienen stock. Si el criterio "
        "lleva (?), está pendiente de confirmar con Acerinox: dilo si es relevante.")
    return por_uso


def buscar_catalogo(inv: Inventario, consulta) -> dict:
    """Traduce lo coloquial a lo tecnico: diccionario + codigos citados + busqueda en las fichas."""
    consulta = str(consulta or "").strip()
    if not consulta:
        raise ErrorHerramienta("consulta vacía: pasa la frase del cliente tal cual.")
    todos = diccionario.interpretar(consulta)
    traducidos = {p for t in todos if t["tipo"] in diccionario.TIPOS_GRADO for p in t["expresion"].split()}
    conocidos, desconocidos = _codigos(inv, consulta, traducidos)
    terminos = [t for t in todos if t["tipo"] not in ("no_disponible", "sin_datos")]
    resultado: dict = {"consulta": consulta, "terminos": terminos, "grados_citados": conocidos}
    no_disponible = [t for t in todos if t["tipo"] == "no_disponible"]
    if no_disponible:
        resultado["no_disponible"] = [{"expresion": t["expresion"], "nota": t["nota"]} for t in no_disponible]
        resultado["aviso_no_disponible"] = ("Eso no existe en el inventario: dilo claramente y no lo sustituyas "
                                            "por otro producto sin que el comercial lo pida.")
    sin_datos = [t for t in todos if t["tipo"] == "sin_datos"]
    if sin_datos:
        resultado["sin_datos"] = [{"expresion": t["expresion"], "nota": t["nota"]} for t in sin_datos]
    if desconocidos:
        resultado["codigos_desconocidos"] = desconocidos
        resultado["aviso_codigos"] = (f"{', '.join(desconocidos)} no existe en el catálogo de Acerinox: "
                                      "dilo al comercial; no lo sustituyas por otro grado sin preguntar.")
    por_uso = _grados_por_uso(inv, consulta)
    if por_uso:
        resultado["grados_por_uso"] = por_uso
    try:
        candidatos = inv.buscar_catalogo(consulta, k=CANDIDATOS_CATALOGO)
    except ErrorDatos as e:
        resultado["aviso_catalogo"] = str(e)
        return resultado
    for c in candidatos:
        bultos = inv.buscar(grados={c["en"]})
        c["en_stock"] = {"bultos": len(bultos), "kg": round(sum(b["stock_kg"] or 0 for b in bultos))}
        hermanas = _stock_mismo_aisi(inv, c["en"])
        if hermanas:
            c["stock_mismo_aisi"] = hermanas
    resultado["candidatos_por_uso"] = candidatos
    resultado["como_usarlo"] = (
        "candidatos_por_uso viene de buscar por significado en las fichas de Acerinox: el orden NO es "
        "una garantía. Elige solo si la evidencia lo justifica; si ninguna lo justifica, pregunta. "
        "Si un candidato no tiene stock pero tiene stock_mismo_aisi, ese grado AISI SÍ está disponible en "
        "otra Euronorma: no digas «no hay». Si lo pidió por AISI o por nombre (316L), ofrécelo; si pidió "
        "una Euronorma concreta, di que es otra Euronorma del mismo AISI y pregunta si le vale. Si no tiene ni lo uno ni lo otro, dilo y "
        "busca en stock los que sí encajan.")
    return resultado


# --- Herramienta 5: proponer_transformaciones ------------------------------------

def proponer_transformaciones(inv: Inventario, grado=None, formato=None, espesor_mm=None, acabado=None,
                              ancho_mm=None, largo_mm=None, cantidad_kg=None) -> dict:
    """Bultos que sirven el pedido tal cual o transformandolos segun las reglas del Word."""
    grados, formato, acabados = _grados(inv, grado), _formato(formato), _acabados(acabado)
    espesor_mm, ancho_mm = _numero("espesor_mm", espesor_mm), _numero("ancho_mm", ancho_mm)
    largo_mm, cantidad_kg = _numero("largo_mm", largo_mm), _numero("cantidad_kg", cantidad_kg)
    if grados is None or formato is None or espesor_mm is None:
        raise ErrorHerramienta("Hacen falta grado, formato y espesor_mm (sin ellos no se puede aplicar ninguna regla).")
    pedido = transformaciones.Pedido(frozenset(grados), formato, espesor_mm, tuple(acabados) if acabados else None,
                                     ancho_mm, largo_mm if formato == "chapa" else None, cantidad_kg)
    # Candidatos: mismo grado y espesor entre el pedido y el maximo laminable (reduccion del 75 %).
    candidatos = inv.buscar(grados=grados, espesor_min=espesor_mm - transformaciones.EPS,
                            espesor_max=transformaciones.espesor_maximo_origen(espesor_mm) + transformaciones.EPS)
    firmes, pendientes = transformaciones.proponer(pedido, candidatos)

    def visible(p: dict) -> dict:
        return {"id": p["bulto"]["id"], "ruta": p["ruta"], "operaciones": p["operaciones"],
                "resultado": p["resultado"], "merma": p["merma"], "cubre_cantidad": p["cubre_cantidad"],
                **({"cubre_pct": p["cubre_pct"]} if p.get("cubre_pct") is not None else {}),
                **({"reduccion_espesor": p["reduccion_espesor"]} if "reduccion_espesor" in p else {}),
                "bulto": _visible(p["bulto"])}

    reglas = transformaciones.cargar_reglas()
    usadas = {op["regla"] for p in firmes[:MAX_RESULTADOS] + pendientes[:3] for op in p["operaciones"]}
    textos = {r["id"]: " ".join(r["texto_original"].split()) for r in
              (reglas["corte"], reglas["laminacion"], reglas["sustitucion_dimensiones"])}
    rutas: dict[str, int] = {}
    for p in firmes:
        rutas[p["ruta"]] = rutas.get(p["ruta"], 0) + 1
    resultado = {
        "pedido": {k: v for k, v in dict(grado=grado, euronormas=sorted(grados), formato=formato, acabado=acabado,
                                         espesor_mm=espesor_mm, ancho_mm=ancho_mm, largo_mm=largo_mm,
                                         cantidad_kg=cantidad_kg).items() if v is not None},
        "propuestas_por_ruta": rutas,
        "propuestas": [visible(p) for p in firmes[:MAX_RESULTADOS]],
        "reglas_aplicadas": {r: textos[r] for r in sorted(usadas)},
    }
    if pendientes:
        resultado["pendientes_de_confirmar"] = [visible(p) for p in pendientes[:3]]
        resultado["aviso_pendientes"] = ("Laminar y después cortar no lo contempla el Word de reglas: preséntalo solo "
                                         "como posibilidad a confirmar con Acerinox, nunca como propuesta firme.")
    if not firmes:
        resultado["aviso"] = ("Ninguna regla permite servir este pedido con el inventario: dilo en una frase. No "
                              "inventes transformaciones. Busca lo más cercano con buscar_stock (un rango de "
                              "espesor o sin fijar el acabado), di qué cambia y pregunta si le vale.")
    combinacion = transformaciones.combinar(pedido, firmes)
    if combinacion:
        # Cada bulto va como {"id": ...}: asi entra en la evidencia del validador aunque no este en las propuestas.
        resultado["combinacion"] = {
            "bultos": [{"id": p["bulto"]["id"], "kg": p["bulto"]["stock_kg"], "ruta": p["ruta"]} for p in combinacion],
            "kg_total": round(sum(p["bulto"]["stock_kg"] for p in combinacion), 1),
            "nota": f"Ningún bulto cubre {cantidad_kg:g} kg solo: estos {len(combinacion)} juntos sí (los menos posibles)."}
    elif cantidad_kg and firmes and not any(p["cubre_cantidad"] for p in firmes):
        resultado["aviso"] = "Ni sumando todos los bultos posibles se llega a la cantidad pedida: dilo."
    if any(p["ruta"] != "exacto" for p in firmes[:MAX_RESULTADOS]):
        resultado["aviso_produccion"] = ("Las transformaciones (corte, laminación) requieren plazo de producción y "
                                         "confirmación de Acerinox antes de comprometerlas con el cliente: dilo.")
    return resultado


# --- Registro -----------------------------------------------------------------

_NUM = {"type": "number"}
_TXT = {"type": "string"}

REGISTRO = [
    {
        "nombre": "buscar_catalogo",
        "funcion": buscar_catalogo,
        "descripcion": (
            "Traduce una petición coloquial a datos técnicos. Úsala ANTES de buscar stock cuando el comercial "
            "use palabras no técnicas (brillante, satinado, rollo, cuarto duro, «el normal»...) o describa un uso "
            "o una propiedad en lugar de un grado (para escapes, agua salada, hornos, cuchillos...). Devuelve: "
            "los términos reconocidos con sus valores reales, los grados citados (y los que no existen), y los "
            "grados del catálogo de Acerinox más afines al uso, cada uno con la frase de su ficha que lo "
            "justifica y su stock. Pásale la frase del cliente tal cual."),
        "parametros": {
            "type": "object",
            "properties": {"consulta": {**_TXT, "description": "La petición del cliente, tal cual"}},
            "required": ["consulta"],
        },
    },
    {
        "nombre": "buscar_stock",
        "funcion": buscar_stock,
        "descripcion": (
            "Busca bultos en el inventario real de Acerinox. Todos los filtros son opcionales y se combinan. "
            "Cada bulto es una pieza física (bobina, chapa o fleje); stock_kg es su peso. Devuelve los mejores "
            "candidatos con una puntuación de ajuste (0-100) y notas (corte de ancho o largo, bulto que no "
            "cubre toda la cantidad). Medidas en milímetros y kilos. Acepta el grado en cualquier designación "
            "(316L, AISI 316L, 1.4404, S31603, ACX240, 2205). Llámala una vez por cada línea de material."),
        "parametros": {
            "type": "object",
            "properties": {
                "grado": {**_TXT, "description": "Grado del acero, p. ej. 304, 316L, 1.4404, 441 o 2205"},
                "formato": {**_TXT, "description": "bobina, chapa o fleje"},
                "acabado": {**_TXT, "description": "Acabado técnico: 2B, 2D, BA, SBA, No.1, No.4 (cualquier grano), "
                                                   "Scotch Brite, HL 240… Varios separados por comas: «BA, SBA»"},
                "espesor_min": {**_NUM, "description": "Espesor mínimo en mm"},
                "espesor_max": {**_NUM, "description": "Espesor máximo en mm. Para un espesor exacto, igual que espesor_min"},
                "ancho_min": {**_NUM, "description": "Ancho que necesita el cliente en mm. Un bulto más ancho se puede cortar"},
                "largo_min": {**_NUM, "description": "Largo que necesita el cliente en mm (solo chapas)"},
                "cantidad_kg": {**_NUM, "description": "Cantidad que pide el cliente en kg"},
                "con_papel": {"type": "boolean", "description": "true = solo bultos con papel interfoliado (protegidos)"},
                "temple": {**_TXT, "description": "Estado endurecido: 1/4 HT, 2/4 HT o 3/4 HT (cuarto, medio, tres cuartos duro)"},
            },
        },
    },
    {
        "nombre": "ficha_tecnica",
        "funcion": ficha_tecnica,
        "descripcion": (
            "Devuelve el texto real de las fichas técnicas del catálogo de Acerinox para un grado: designaciones "
            "(Euronorma, AISI, ACX), composición, aplicaciones, propiedades y resistencia a la corrosión. Úsala "
            "para elegir grado cuando el cliente describe un uso y para justificar una recomendación citando la ficha."),
        "parametros": {
            "type": "object",
            "properties": {"grado": {**_TXT, "description": "Grado del acero en cualquier designación"}},
            "required": ["grado"],
        },
    },
    {
        "nombre": "proponer_transformaciones",
        "funcion": proponer_transformaciones,
        "descripcion": (
            "Aplica las reglas de transformación de Acerinox (Word de reglas) para servir un pedido: devuelve "
            "los bultos que lo cumplen tal cual (exacto) o transformándolos: corte (chapa o bobina a chapa o "
            "fleje más pequeños), laminación (bobina 2B o N1 a menor espesor, reducción entre 50 % y 75 %, "
            "resultado 2B) y, solo si no hay otra opción, sustitución de dimensiones (chapa con otro ancho x "
            "largo, mismo grado, acabado y espesor). Cada propuesta trae sus operaciones, la merma de material "
            "y el texto literal de la regla. Úsala cuando no haya un bulto exacto o para ver la mejor forma de "
            "servir un pedido concreto. Nunca cambia el grado ni agranda medidas."),
        "parametros": {
            "type": "object",
            "properties": {
                "grado": {**_TXT, "description": "Grado pedido, en cualquier designación"},
                "formato": {**_TXT, "description": "bobina, chapa o fleje (lo que quiere el cliente)"},
                "espesor_mm": {**_NUM, "description": "Espesor pedido en mm"},
                "acabado": {**_TXT, "description": "Acabado pedido (opcional; varios separados por comas)"},
                "ancho_mm": {**_NUM, "description": "Ancho pedido en mm"},
                "largo_mm": {**_NUM, "description": "Largo pedido en mm (solo chapa)"},
                "cantidad_kg": {**_NUM, "description": "Cantidad pedida en kg"},
            },
            "required": ["grado", "formato", "espesor_mm"],
        },
    },
    {
        "nombre": "alternativas",
        "funcion": alternativas,
        "descripcion": (
            "Cuando lo pedido no está, busca bultos parecidos del mismo grado y formato: con un espesor cercano o "
            "con otro acabado. Ninguna alternativa cumple del todo: preséntalas como opciones que el cliente debe "
            "aceptar. No cambia nunca el grado. Se le puede dar el id de un bulto o los criterios."),
        "parametros": {
            "type": "object",
            "properties": {
                "producto_id": {**_TXT, "description": "Id de un bulto del inventario (B-1234) que sirve de referencia"},
                "grado": _TXT, "formato": _TXT, "acabado": _TXT,
                "espesor_mm": {**_NUM, "description": "Espesor pedido en mm"},
                "ancho_min": {**_NUM, "description": "Ancho que necesita el cliente en mm"},
            },
        },
    },
]

# `alternativas` (otro espesor, otro acabado) no esta en las reglas del Word: desactivada hasta que la
# aprueben los mentores. Para activarla, poner True: el codigo y sus tests siguen ahi.
ALTERNATIVAS_FUERA_DE_REGLAS = False
if not ALTERNATIVAS_FUERA_DE_REGLAS:
    REGISTRO = [h for h in REGISTRO if h["nombre"] != "alternativas"]

_POR_NOMBRE = {h["nombre"]: h for h in REGISTRO}


def esquemas(rol: Rol = COMERCIAL) -> list[dict]:
    """Lo que se le enseña al modelo: nombre, descripcion y parametros de las herramientas del rol."""
    return [{k: h[k] for k in ("nombre", "descripcion", "parametros")} for h in REGISTRO if rol.permite(h["nombre"])]


def ejecutar(inv: Inventario, nombre: str, argumentos: dict, rol: Rol = COMERCIAL) -> tuple[dict, bool]:
    """Ejecuta una herramienta. Devuelve (resultado, es_error) y nunca lanza por culpa del modelo.

    El resultado sale ya filtrado por el rol: lo que el rol no puede ver no llega al modelo.
    """
    herramienta = _POR_NOMBRE.get(nombre)
    if herramienta is None or not rol.permite(nombre):
        # Misma respuesta para una herramienta inexistente que para una vetada:
        # al modelo del cliente no se le confirma que existan herramientas internas.
        disponibles = [n for n in _POR_NOMBRE if rol.permite(n)]
        return {"error": f"No existe la herramienta {nombre!r}. Disponibles: {', '.join(disponibles)}"}, True
    validos = herramienta["parametros"]["properties"]
    sobran = [a for a in argumentos if a not in validos]
    faltan = [a for a in herramienta["parametros"].get("required", []) if a not in argumentos]
    if sobran or faltan:
        return {"error": f"Argumentos incorrectos para {nombre}. Sobran: {sobran}. Faltan: {faltan}. "
                         f"Válidos: {', '.join(validos)}"}, True
    try:
        return rol.filtrar(herramienta["funcion"](inv, **argumentos)), False
    except ErrorHerramienta as e:
        return {"error": str(e)}, True
