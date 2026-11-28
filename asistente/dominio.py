"""Reglas del dominio del acero inoxidable, como datos y no como prompt.

Aqui vive lo que un tecnico de Acerinox querria poder revisar y corregir:
como se nombra cada grado, como se normalizan los acabados del inventario y
como se deduce el formato de un bulto. Nada de este modulo sabe de donde vienen
los datos: el catalogo de grados se construye con lo que le pasa el adaptador.
"""

import re
import unicodedata
from dataclasses import dataclass, field

# --- Utilidades de texto ---------------------------------------------------------


def sin_tildes(texto: object) -> str:
    """Quita tildes y diacriticos: 'Dúplex' -> 'Duplex'."""
    return "".join(c for c in unicodedata.normalize("NFD", str(texto)) if unicodedata.category(c) != "Mn")


def _clave(texto: object) -> str:
    """Mayusculas, sin tildes, sin espacios ni separadores: 'aisi 316-l' -> 'AISI316L'."""
    return re.sub(r"[\s\-_]", "", sin_tildes(texto).upper())


# --- Grados ----------------------------------------------------------------------
# Un grado se identifica por su Euronorma (1.4301). Un mismo AISI puede cubrir varias
# Euronormas (316L = 1.4404, 1.4432 y 1.4435): por eso resolver devuelve un conjunto.

_PREFIJOS = ("WERKSTOFF", "W.NR.", "WNR.", "WNR", "ACEROINOXIDABLE", "INOXIDABLE", "ACERO", "INOX",
             "AISI", "ASTM", "TYPE", "TIPO", "UNS", "EN", "TP", "SS", "DUPLEX", "DÚPLEX")


@dataclass
class Grado:
    """Un grado del catalogo con todas sus designaciones."""

    en: str                                      # 1.4301 (identidad)
    nombre: str                                  # como se le llama normalmente: 304, 2205, 1.4828...
    aisi: set[str] = field(default_factory=set)  # 304, 304DDQ...
    uns: set[str] = field(default_factory=set)   # S30400
    acx: set[str] = field(default_factory=set)   # ACX120, ACX140...
    familia: str | None = None                   # austenítico | dúplex | ferrítico | martensítico
    refractario: bool = False

    def designaciones(self) -> set[str]:
        """Todas las formas en que se puede pedir este grado."""
        return {self.en, self.nombre, *self.aisi, *self.uns, *self.acx}

    def resumen(self) -> dict:
        """Lo que se le enseña al modelo de este grado."""
        return {"en": self.en, "nombre": self.nombre, "aisi": sorted(self.aisi), "uns": sorted(self.uns),
                "acx": sorted(self.acx), "familia": self.familia, "refractario": self.refractario}


class CatalogoGrados:
    """Traduce cualquier designacion (304L, AISI 316L, 1.4404, S31603, ACX240, 2205) a Euronormas."""

    def __init__(self, grados: list[Grado]):
        self._por_en = {g.en: g for g in grados}
        self._indice: dict[str, set[str]] = {}
        for g in grados:
            for designacion in g.designaciones():
                self._indice.setdefault(_clave(designacion), set()).add(g.en)

    def __len__(self) -> int:
        return len(self._por_en)

    def __iter__(self):
        return iter(sorted(self._por_en.values(), key=lambda g: g.en))

    def grado(self, en: str) -> Grado | None:
        return self._por_en.get(en)

    def nombres(self) -> list[str]:
        """Nombres habituales de todos los grados, para los mensajes de error al modelo."""
        return sorted({g.nombre for g in self._por_en.values()})

    def resolver(self, texto: object) -> set[str]:
        """Euronormas que corresponden a `texto`. Conjunto vacio si no se reconoce.

        Acepta designaciones dobles ('304L/304', '1.4404 (316L)'): devuelve la union,
        pero solo si se reconocen todas las partes (no se adivina la que falta).
        """
        partes = [p for p in re.split(r"[/()]", str(texto)) if p.strip()]
        if len(partes) > 1:
            conjuntos = [self._resolver_uno(p) for p in partes]
            return set().union(*conjuntos) if all(conjuntos) else set()
        return self._resolver_uno(str(texto))

    def _resolver_uno(self, texto: str) -> set[str]:
        clave = _clave(texto)
        for _ in range(3):  # prefijos encadenados: "EN AISI 304", "acero inox 316L"
            if clave in self._indice:
                return set(self._indice[clave])
            for prefijo in _PREFIJOS:
                if clave.startswith(_clave(prefijo)) and len(clave) > len(_clave(prefijo)):
                    clave = clave[len(_clave(prefijo)):]
                    break
            else:
                break
        return set(self._indice.get(clave, set()))


def construir_catalogo(fichas: list[dict], pares_inventario: list[tuple[str, str]]) -> CatalogoGrados:
    """Catalogo de grados a partir de los datos reales, sin tablas inventadas.

    Args:
        fichas: metadatos de las fichas del catalogo (en, aisi, uns, acx, familia,
            nombre_duplex, refractario), sacados del nombre de cada PDF.
        pares_inventario: pares (Euronorma, AISI) tal como aparecen en el inventario.

    Returns:
        Catalogo con un grado por Euronorma.
    """
    grados: dict[str, Grado] = {}

    def grado(en: str) -> Grado:
        return grados.setdefault(en, Grado(en=en, nombre=en))

    for f in fichas:
        if not f.get("en"):
            continue
        g = grado(f["en"])
        if f.get("aisi"):
            g.aisi.add(f["aisi"])
        g.uns.update(f.get("uns") or [])
        if f.get("acx"):
            g.acx.add(f["acx"])
        if f.get("nombre_duplex"):
            g.aisi.add(f["nombre_duplex"])  # 2205, 2304...: el nombre con el que se piden los duplex
        g.familia = g.familia or f.get("familia")
        g.refractario = g.refractario or bool(f.get("refractario"))
    for en, aisi in pares_inventario:
        aisi = (aisi or "").strip()
        if en and aisi and aisi != "-":
            grado(en).aisi.add(aisi.upper().replace("TI", "Ti") if aisi.upper().endswith("TI") else aisi)

    for g in grados.values():
        # El nombre habitual: el AISI mas corto (304 antes que 304DDQ); si no hay, la Euronorma.
        candidatos = sorted((a for a in g.aisi if not a.upper().startswith("S3")), key=lambda a: (len(a), a))
        g.nombre = candidatos[0] if candidatos else g.en
    # Grados sin ficha (1.4306, 1.4310Mo): la familia es la de otro grado con el mismo nombre AISI.
    familias = {g.nombre: g.familia for g in grados.values() if g.familia}
    for g in grados.values():
        g.familia = g.familia or familias.get(g.nombre)
    return CatalogoGrados(list(grados.values()))


# --- Formatos --------------------------------------------------------------------
# El Excel no trae el formato: se deduce de las medidas.
# PENDIENTE DEL MENTOR: que ancho separa una bobina de un fleje. 300 mm es la
# frontera que se ve en los datos (573 bobinas por debajo); se cambia aqui.
UMBRAL_FLEJE_MM = 300

_ALIAS_FORMATO = {
    "bobina": ["bobina", "bobinas", "coil", "coils", "rollo", "rollos"],
    "chapa": ["chapa", "chapas", "plancha", "planchas", "sheet", "sheets", "plate", "plates", "hoja"],
    "fleje": ["fleje", "flejes", "strip", "strips", "banda", "bandas", "tira", "tiras"],
}
FORMATOS = tuple(_ALIAS_FORMATO)
FORMATOS_PLANOS = set(FORMATOS)  # todos los del reto se pueden cortar a un ancho menor


def _clave_simple(texto: object) -> str:
    return " ".join(sin_tildes(texto).lower().replace(".", "").split())


_FORMATO = {_clave_simple(a): f for f, alias in _ALIAS_FORMATO.items() for a in alias}


def normalizar_formato(texto: object) -> str | None:
    """'Sheets' -> 'chapa'. None si no es un formato del inventario."""
    return _FORMATO.get(_clave_simple(texto))


def formato_de_bulto(largo_mm: float | None, ancho_mm: float | None) -> str:
    """Formato deducido de las medidas: con largo es chapa; sin largo, bobina o fleje por el ancho."""
    if largo_mm:
        return "chapa"
    if ancho_mm is not None and ancho_mm < UMBRAL_FLEJE_MM:
        return "fleje"
    return "bobina"


# --- Acabados ----------------------------------------------------------------------
# Valores reales del inventario y sus grafias. Canonico -> variantes.
# (?) = confirmar con el mentor. El valor original del Excel se conserva en el bulto.
_ALIAS_ACABADO = {
    "2B": ["2B"],
    "2D": ["2D"],
    "BA": ["BA"],
    "SBA": ["SBA"],                       # (?) BA especial
    "2D/BA": ["2D/BA"],                   # (?) mixto, no se separa sin confirmar
    "No.1": ["NR.1", "NR. 1", "No.1", "No1", "N1", "Nº1", "1D"],   # N1 del Word = NR.1 del Excel
    "No.1 L": ["NR.1 L"],                 # (?) variante de No.1
    "Scotch Brite": ["2K / Scotch Brite", "SCOTCH BRT", "Scotch Brite", "2K"],
    "No.4 G180": ["N4-G-180"],
    "No.4 G240": ["N4-G-240"],
    "No.4 G320": ["N4-G-320"],
    "No.4 G400": ["N4-G-400"],
    "HL 240": ["HL (240)", "HL"],         # hairline
    "EB-D25": ["EB-D25"],                 # (?) gofrados
    "EB-D252": ["EB-D252"],
    "EB-D42": ["EB-D42"],
}
# Familias: un termino que abarca varios valores reales ("No.4" = cualquier grano).
FAMILIAS_ACABADO = {
    "No.4": ["No.4 G180", "No.4 G240", "No.4 G320", "No.4 G400"],
}
_ALIAS_FAMILIA = {"No.4": ["No.4", "N4", "No4", "#4"]}
# No son acabados superficiales sino estado de temple (dureza): se guardan aparte.
TEMPLES = ("1/4 HT", "2/4 HT", "3/4 HT")


def _clave_acabado(texto: object) -> str:
    return re.sub(r"[\s.\-_/()#º°]", "", sin_tildes(texto).upper())


_ACABADO = {_clave_acabado(v): c for c, variantes in _ALIAS_ACABADO.items() for v in [c, *variantes]}
_FAMILIA = {_clave_acabado(v): f for f, variantes in _ALIAS_FAMILIA.items() for v in variantes}
_TEMPLE = {_clave_acabado(t): t for t in TEMPLES}


def normalizar_acabado(texto: object) -> str | None:
    """Valor canonico de un acabado concreto ('NR.1' -> 'No.1'). None si no se reconoce."""
    return _ACABADO.get(_clave_acabado(texto))


def expandir_acabado(texto: object) -> list[str] | None:
    """Acabados canonicos que cubre lo pedido: uno concreto o todos los de una familia ('N4')."""
    clave = _clave_acabado(texto)
    if clave in _FAMILIA:
        return list(FAMILIAS_ACABADO[_FAMILIA[clave]])
    canonico = _ACABADO.get(clave)
    return [canonico] if canonico else None


def acabado_y_temple(valor: object) -> tuple[str | None, str | None]:
    """Del texto del Excel: (acabado canonico, temple). Un temple no es acabado.

    Lo que no se reconoce se conserva tal cual (no se inventa una equivalencia).
    """
    texto = "" if valor is None else str(valor).strip()
    if texto in ("", "-"):
        return None, None
    clave = _clave_acabado(texto)
    if clave in _TEMPLE:
        return None, _TEMPLE[clave]
    return _ACABADO.get(clave, texto), None


def acabados_validos() -> list[str]:
    """Para los mensajes de error al modelo."""
    return list(_ALIAS_ACABADO) + list(FAMILIAS_ACABADO)


# --- Quien pregunta y como se le responde -------------------------------------------
# No hay roles ni inicio de sesion: el asistente deduce de como se escribe si es un cliente
# o un comercial (que se le cuenta) y cuanto sabe (cuanto tecnicismo usar). Cambia la forma,
# nunca el fondo: mismos bultos, mismas cifras. El prompt se genera de estas tablas
# (asistente/roles.py), que es lo que un responsable comercial revisaria.
# Acordado por el equipo el 26/11: trato de usted con todos, sin orden fijo de respuesta y,
# si no hay lo pedido o no se concreta, siempre un acercamiento con opciones parecidas.

PUBLICOS = [
    {
        "publico": "Cliente",
        "senales": "habla de su propia necesidad (\"necesito X para Y\", \"quiero comprar\", \"para mi "
                   "taller\"), pregunta si lo tenemos, cuánto cuesta o cuándo llega, firma como comprador",
        "como": "antes de proponerle un bulto concreto, compruebe que tiene lo imprescindible: grado (o el uso y "
                "qué debe aguantar), formato y espesor o medidas; si falta algo de eso, pregúntelo y mientras "
                "tanto no cite bultos (puede orientar sobre el material); si ya lo tiene, recomiende sin "
                "preguntar antes, aunque falte la cantidad o un detalle menor como el acabado, que se "
                "preguntan junto a la recomendación. Lo que le importa es qué producto le sirve y si lo "
                "hay: dígale cuál le conviene y por qué "
                "cumple lo que ha pedido (comprobado en la ficha técnica; si un requisito no se puede "
                "confirmar, dígalo), con su id y los kg disponibles; si no hay o no alcanza, propóngale las "
                "opciones parecidas que sí hay, diciendo qué mantienen y qué cambian, nunca una que incumpla un "
                "requisito de uso; siempre que le proponga un bulto, cierre recordándole que el presupuesto "
                "se lo prepara un comercial y qué bulto y cantidad debe pedirle (con la palabra «presupuesto» o su equivalente en el idioma del cliente: quotation, Angebot, devis), "
                "sin inventar teléfonos ni correos; no dé importes ni plazos, no "
                "compare precios entre grados (\"más económico\") y no redacte borradores",
    },
    {
        "publico": "Comercial",
        "senales": "habla de un tercero (\"mi cliente\", \"un cliente me pide\", \"me piden\"), pega un "
                   "correo que ha recibido, pregunta qué ofrecer o qué priorizar, habla de nuestro stock",
        "como": "muy breve, para alguien con prisa: qué hay (id y kg), si sirve tal cual o con qué "
                "transformación y, si no hay, las opciones parecidas que puede ofrecer; si ya está claro el "
                "grado y hay stock, cite ya los bultos que mejor encajan aunque falte algún dato (espesor, "
                "formato, cantidad) y diga cuál falta para afinar; aunque sea nuevo, dele el argumento técnico de "
                "venta (PREN, límite elástico, temperatura máxima, comprobado en la ficha), explicado en una "
                "frase si no lo domina, porque es lo que contará a su cliente; qué dato le falta "
                "confirmar con su cliente; borrador de respuesta solo si pega un correo o lo pide, en el "
                "idioma del cliente",
    },
]

NIVELES = [
    {
        "nivel": "Sin conocimientos técnicos",
        "senales": "describe el uso y no el material (\"para la cocina\", \"que no se oxide\", \"para la "
                   "piscina\"), adjetivos en vez de códigos (\"brillante\", \"mate\", \"fino\"), medidas "
                   "aproximadas o en otras unidades, no sabe qué es un grado o un acabado",
        "como": "antes de hablar de materiales, averigüe para qué lo quiere, dónde va a estar y qué medidas y "
                "cantidad necesita, con preguntas sencillas y ejemplos; lenguaje llano y frases cortas; ninguna "
                "sigla ni código sin explicarlo en la misma frase (la nota de buscar_catalogo o la ficha "
                "técnica te dan la explicación); el porqué en términos de uso (\"aguanta el agua salada\"), "
                "no de composición: a un cliente sin conocimientos, nada de índices ni cifras técnicas (PREN, "
                "Rp0.2, % de cromo o molibdeno, ppm de cloruros) salvo que los pida",
    },
    {
        "nivel": "Conocedor del sector",
        "senales": "usa grados y acabados habituales (304, 316L, 2B) y medidas en milímetros sin entrar en "
                   "normas",
        "como": "el porqué técnico en una o dos frases, sin explicar lo habitual; las cifras técnicas que "
                "sirvan de argumento (PREN, límite elástico, temperatura máxima) con una explicación breve la "
                "primera vez; breve",
    },
    {
        "nivel": "Experto técnico",
        "senales": "designaciones EN o UNS (1.4404, S31603), tolerancias, normas (EN 10088, ASTM A240), "
                   "propiedades (Rp0.2, PREN, dureza), acabados por código o temple",
        "como": "precisión y vocabulario técnico sin explicar lo básico; designación AISI y EN, tolerancias "
                "de espesor del bulto y datos de la ficha técnica cuando apoyen la recomendación",
    },
]


# --- Idioma de la pregunta ---------------------------------------------------------
# El prompt tiene miles de palabras en español y arrastra al modelo al español aunque le
# escriban en ingles. Se detecta el idioma por codigo (palabras muy frecuentes) y, si no es
# español, el agente añade una nota corta al final del prompt de esa consulta.

_PALABRAS_IDIOMA = {
    "es": {"de", "la", "el", "que", "y", "en", "un", "una", "para", "con", "por", "los", "las", "necesito",
           "tenéis", "tenemos", "hay", "quiero", "mi", "es", "del", "al", "cliente", "chapa", "bobina"},
    "en": {"the", "and", "for", "with", "i", "need", "we", "you", "is", "are", "of", "to", "a", "an", "do",
           "have", "our", "my", "please", "stainless", "coil", "sheet", "steel", "any", "what", "which"},
    "de": {"der", "die", "das", "und", "ich", "wir", "sie", "für", "mit", "ist", "brauche", "brauchen",
           "benötigen", "haben", "ein", "eine", "einen", "bitte", "edelstahl", "edelstahlblech", "blech", "nicht",
           "von", "auf", "lager", "dicke", "können"},
    "fr": {"le", "la", "les", "et", "je", "nous", "vous", "pour", "avec", "est", "besoin", "une", "des",
           "acier", "inoxydable", "tôle", "bobine", "avez", "merci"},
    "pt": {"o", "a", "os", "as", "e", "eu", "nós", "você", "para", "com", "preciso", "uma", "aço",
           "inoxidável", "chapa", "bobina", "obrigado", "vocês", "têm"},
}
NOMBRE_IDIOMA = {"en": "inglés (English)", "de": "alemán (Deutsch)", "fr": "francés (français)",
                 "pt": "portugués (português)"}


def idioma(texto: object) -> str:
    """Idioma probable del texto: es, en, de, fr o pt. Español si no hay señal clara."""
    palabras = re.findall(r"[a-zäöüßàâçéèêëîïôûùáíóúñãõ]+", str(texto).lower())
    puntos = {i: sum(p in vocab for p in palabras) for i, vocab in _PALABRAS_IDIOMA.items()}
    mejor = max(puntos, key=puntos.get)
    # Hace falta ventaja clara: una pregunta en español con "coil" o "steel" sigue siendo español.
    return mejor if mejor != "es" and puntos[mejor] >= puntos["es"] + 2 else "es"


def _puntos_idioma(texto: object) -> dict[str, int]:
    palabras = re.findall(r"[a-zäöüßàâçéèêëîïôûùáíóúñãõ]+", str(texto).lower())
    return {i: sum(p in vocab for p in palabras) for i, vocab in _PALABRAS_IDIOMA.items()}


def idiomas(pregunta: object) -> tuple[str, str]:
    """(idioma de quien escribe, idioma del texto que pega).

    Un comercial suele escribir una frase suya y pegar debajo el correo del cliente
    ("Me ha llegado esto: Sehr geehrte..."). Quien escribe manda en la respuesta; el
    correo pegado, en el borrador. La primera linea con texto es la de quien escribe
    si en ella hay al menos dos palabras claras de su idioma.
    """
    lineas = [l for l in str(pregunta).splitlines() if l.strip()]
    if len(lineas) < 2:
        i = idioma(pregunta)
        return i, i
    primera, resto = lineas[0], "\n".join(lineas[1:])
    pegado = idioma(resto)
    puntos = _puntos_idioma(primera)
    if puntos["es"] >= 2 and puntos["es"] >= max(puntos.values()):
        return "es", pegado
    escribe = idioma(primera)
    return (escribe, pegado) if escribe != "es" else (idioma(pregunta), pegado)


def nota_idioma(pregunta: object) -> str:
    """Instruccion que se añade al prompt si quien escribe o lo que pega no esta en español ("" si todo
    esta en español: el prompt no cambia y se aprovecha la cache)."""
    escribe, pegado = idiomas(pregunta)
    if escribe == "es" and pegado == "es":
        return ""
    if escribe == "es":
        return (f"\n\nIMPORTANTE: quien escribe lo hace en español y pega un texto en {NOMBRE_IDIOMA[pegado]} "
                f"(normalmente el correo de un cliente). Contéstale a él en español. Si redactas un borrador de "
                f"respuesta para el cliente, escríbelo entero en {NOMBRE_IDIOMA[pegado]}, con registro formal; "
                f"los códigos técnicos (2B, BA, 1.4301, B-1234) no se traducen.\n")
    return (f"\n\nIMPORTANTE: el último mensaje está en {NOMBRE_IDIOMA[escribe]}. Escribe TODA la respuesta en "
            f"ese idioma, con registro formal; los códigos técnicos (2B, BA, 1.4301, B-1234) no se traducen.\n")
