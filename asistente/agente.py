"""El agente: el bucle que une modelo, herramientas y validador.

    pregunta -> modelo -> (herramientas -> modelo)* -> texto -> validador -> respuesta

El agente no guarda estado. La conversacion viaja en un objeto Conversacion que
guarda quien llama (la interfaz, el script de evaluacion o un test).
"""

import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Callable

from . import config, dominio, herramientas
from .datos import Inventario
from .proveedor import ErrorProveedor, ProveedorLLM, msg_asistente, msg_herramientas, msg_usuario
from .roles import COMERCIAL, Rol
from .validador import Validacion, ids_en_resultado, validar

# Prompt del comercial. Se mantiene el nombre para quien ya lo importaba.
SISTEMA = COMERCIAL.sistema

_AVISO_VERIFICADOR = (
    "[Verificador automático] Tu respuesta cita ids que no puedo dar por buenos: {detalle}. "
    "Reescribe la respuesta usando solo productos devueltos por las herramientas. "
    "Si necesitas comprobar algo, vuelve a buscar.")


# Mensajes de pura cortesia. Se contestan por codigo, sin modelo: si el modelo
# recibe "hola" con las herramientas delante, a veces busca stock sin filtros y
# acaba recomendando productos que nadie ha pedido.
_SALUDOS = frozenset("""hola holi buenas buenos buen dia dias tardes noches hey hi hello saludos que tal
    como estas esta va todo bien muy""".split())
_GRACIAS = frozenset("gracias muchas mil muchisimas perfecto genial thanks thank you".split())

TEXTO_SALUDO = (
    "¡Hola! Soy el asistente de inventario de Acerinox. Busco en el stock real y solo le "
    "propongo material que existe y está disponible.\n\n"
    "Puede preguntarme, por ejemplo:\n\n"
    "- Planchas de 2 por 1 en ocho décimas, inox A2, con papel.\n"
    "- Chapa brillante de 2 mm para una barandilla junto al mar.\n"
    "- Pegue un correo o adjunte la foto de un pedido y le digo qué hay disponible.")
TEXTO_SOLO_ADJUNTO = ("Lee el documento o la imagen adjunta (un pedido, un correo, una etiqueta o un plano) "
                      "y responde según lo que pide: busca en el inventario el material que se menciona.")
TEXTO_GRACIAS = "De nada. Si necesita algo más del inventario, aquí estoy."


def cortesia(pregunta: str) -> str | None:
    """Respuesta fija si el mensaje es solo un saludo o un agradecimiento; None si es una consulta."""
    plano = unicodedata.normalize("NFKD", pregunta.lower()).encode("ascii", "ignore").decode()
    palabras = re.findall(r"[a-z]+", plano)
    if not palabras or len(palabras) > 6 or re.search(r"\d", plano):
        return None
    if all(p in _SALUDOS for p in palabras):
        return TEXTO_SALUDO
    if all(p in _GRACIAS | _SALUDOS for p in palabras):
        return TEXTO_GRACIAS
    return None


# Quien quiera enseñar el progreso (la PWA) pasa una funcion que recibe
# (tipo, datos). El agente solo la llama: no sabe si detras hay HTTP o un test.
#   ("modelo", {"vuelta": n})                      antes de cada llamada al modelo
#   ("herramienta", {"nombre", "argumentos"})      antes de ejecutar una herramienta
#   ("resultado", {"nombre", "productos", "error"}) al terminar, con cuantos productos devolvio
#   ("verificando", {"citados": n})                al pasar el texto por el validador
#   ("rechazo", {"ids": n})                        el validador rechazo ids y el modelo reescribe
AlEvento = Callable[[str, dict], None]


def _sin_aviso(tipo: str, datos: dict) -> None:
    pass


@dataclass
class Conversacion:
    """Estado de una conversacion: los mensajes y los ids que las herramientas han devuelto."""
    mensajes: list[dict] = field(default_factory=list)
    evidencia: set[str] = field(default_factory=set)


@dataclass
class Paso:
    """Una llamada a herramienta, para enseñar el razonamiento en la interfaz."""
    herramienta: str
    argumentos: dict
    resultado: dict
    error: bool
    ms: int


@dataclass
class Respuesta:
    texto: str
    productos: list[dict]       # filas del inventario de los productos citados, leidas de la base de datos
    traza: list[Paso]
    validacion: Validacion
    verificada: bool            # False = se sustituyo el texto del modelo por uno seguro
    rechazados: list[str] = field(default_factory=list)  # ids que el verificador no dio por buenos
    reintentada: bool = False   # True = el modelo tuvo que reescribir su respuesta
    llamadas_llm: int = 0
    tokens_entrada: int = 0
    tokens_salida: int = 0
    ms: int = 0


class Asistente:
    def __init__(self, proveedor: ProveedorLLM, inventario: Inventario, max_pasos: int = config.MAX_PASOS,
                 rol: Rol = COMERCIAL):
        self._llm = proveedor
        self._inv = inventario
        self._max_pasos = max_pasos
        self.rol = rol

    @property
    def inventario(self) -> Inventario:
        return self._inv

    def con_rol(self, rol: Rol) -> "Asistente":
        """El mismo asistente (mismo modelo y mismos datos) atendiendo a otro rol."""
        return Asistente(self._llm, self._inv, self._max_pasos, rol)

    def responder(self, pregunta: str, conversacion: Conversacion | None = None,
                  al_evento: AlEvento | None = None, adjuntos: list[dict] | None = None) -> Respuesta:
        """`adjuntos`: imagenes o PDF que el modelo lee directamente (ver msg_usuario)."""
        conv = conversacion if conversacion is not None else Conversacion()
        # Copia del estado: si el proveedor falla a medias, la conversacion vuelve a
        # como estaba y la pregunta se puede reintentar sin quedar duplicada.
        n_mensajes, evidencia = len(conv.mensajes), set(conv.evidencia)
        try:
            return self._responder(pregunta, conv, al_evento or _sin_aviso, adjuntos or [])
        except ErrorProveedor:
            del conv.mensajes[n_mensajes:]
            conv.evidencia = evidencia
            raise

    def _responder(self, pregunta: str, conv: Conversacion, avisar: AlEvento, adjuntos: list[dict]) -> Respuesta:
        # Sin texto, la pregunta es el propio adjunto: que lo lea y responda segun lo que pone.
        if adjuntos and not pregunta.strip():
            pregunta = TEXTO_SOLO_ADJUNTO
        conv.mensajes.append(msg_usuario(pregunta, adjuntos))
        fija = None if adjuntos else cortesia(pregunta)
        if fija is not None:
            conv.mensajes.append(msg_asistente(fija))
            return Respuesta(texto=fija, productos=[], traza=[], validacion=Validacion(), verificada=True)
        inicio = time.perf_counter()
        traza: list[Paso] = []
        llamadas_llm = tokens_in = tokens_out = 0
        texto, validacion, reintentado = "", Validacion(), False
        rechazados: list[str] = []
        # Si la pregunta no esta en español, una nota al final del prompt para que no conteste en
        # español por inercia (el prompt es largo y esta en español). Vacia en español: misma cache.
        sistema = self.rol.sistema + dominio.nota_idioma(pregunta)

        for vuelta in range(self._max_pasos):
            avisar("modelo", {"vuelta": vuelta + 1})
            r = self._llm.completar(sistema, conv.mensajes, herramientas.esquemas(self.rol))
            llamadas_llm += 1
            tokens_in += r.tokens_entrada
            tokens_out += r.tokens_salida

            # Caso 1: el modelo pide herramientas. Se ejecutan y se le devuelven los resultados.
            if r.fin == "herramientas" and r.llamadas:
                conv.mensajes.append(msg_asistente(r.texto, r.crudo))
                resultados = []
                for llamada in r.llamadas:
                    avisar("herramienta", {"nombre": llamada.nombre, "argumentos": llamada.argumentos})
                    t0 = time.perf_counter()
                    resultado, error = herramientas.ejecutar(self._inv, llamada.nombre, llamada.argumentos, self.rol)
                    avisar("resultado", {"nombre": llamada.nombre, "productos": _contar(resultado), "error": error})
                    traza.append(Paso(llamada.nombre, llamada.argumentos, resultado, error,
                                      round((time.perf_counter() - t0) * 1000)))
                    conv.evidencia |= ids_en_resultado(resultado)
                    resultados.append({"id": llamada.id, "contenido": resultado, "error": error})
                conv.mensajes.append(msg_herramientas(resultados))
                continue

            # Caso 2: respuesta cortada o rechazada. Se guarda solo como texto y se termina.
            if r.fin in ("max_tokens", "rechazo"):
                texto = r.texto or "No he podido completar la respuesta. ¿Puede reformular la pregunta, por favor?"
                conv.mensajes.append(msg_asistente(texto))
                validacion = validar(texto, conv.evidencia, self._inv)
                break

            # Caso 3: respuesta final. Pasa por el validador antes de darla por buena.
            texto = r.texto
            conv.mensajes.append(msg_asistente(texto, r.crudo))
            validacion = validar(texto, conv.evidencia, self._inv)
            avisar("verificando", {"citados": len(validacion.citados)})
            if validacion.ok or reintentado:
                break
            reintentado = True  # una sola oportunidad de corregirse
            rechazados += validacion.inventados + validacion.sin_evidencia
            detalle = ", ".join(validacion.inventados + validacion.sin_evidencia)
            avisar("rechazo", {"ids": len(validacion.inventados + validacion.sin_evidencia)})
            conv.mensajes.append(msg_usuario(_AVISO_VERIFICADOR.format(detalle=detalle)))
        else:
            # Se agotaron las vueltas sin respuesta final.
            validacion = Validacion(inventados=["(sin respuesta)"])

        verificada = validacion.ok
        if not verificada:
            rechazados += [i for i in validacion.inventados + validacion.sin_evidencia
                           if i not in rechazados and i != "(sin respuesta)"]
            texto = self._respuesta_segura(traza)
            conv.mensajes.append(msg_asistente(texto))
            validacion = validar(texto, conv.evidencia, self._inv)

        return Respuesta(
            texto=texto, productos=self.rol.filtrar(self._inv.por_ids(validacion.citados)), traza=traza,
            validacion=validacion, verificada=verificada, rechazados=rechazados,
            reintentada=reintentado, llamadas_llm=llamadas_llm,
            tokens_entrada=tokens_in, tokens_salida=tokens_out,
            ms=round((time.perf_counter() - inicio) * 1000))

    def _respuesta_segura(self, traza: list[Paso]) -> str:
        """Texto construido por codigo, sin modelo, a partir de lo que devolvieron las herramientas."""
        # Un producto de cada busqueda por turnos, para que un correo con varias
        # lineas no enseñe solo los productos de la primera.
        por_paso = [_ids_en_orden(paso.resultado) for paso in traza]
        vistos = []
        for ronda in range(max(map(len, por_paso), default=0)):
            vistos += [ids[ronda] for ids in por_paso if ronda < len(ids) and ids[ronda] not in vistos]
        productos = [p for p in self._inv.por_ids(vistos) if p["stock_kg"] > 0][:5]
        if not productos:
            return ("No he podido generar una respuesta verificada y la búsqueda no ha devuelto "
                    "productos con stock. ¿Puede reformular la consulta, por favor?")
        lineas = [f"- {p['id']}: {p['grado']} {p['formato']} {p['acabado'] or ''}, {p['espesor_mm']:g} x "
                  f"{p['ancho_mm']:g} mm, {p['stock_kg']:g} kg" for p in productos]
        return ("No he podido verificar la respuesta redactada, así que le muestro directamente los "
                "productos encontrados en el inventario:\n" + "\n".join(lineas))


def _contar(resultado) -> int:
    """Productos con stock que devolvio una herramienta (para el progreso, no para decidir nada)."""
    if not isinstance(resultado, dict):
        return 0
    if "total_con_stock" in resultado:
        return resultado["total_con_stock"]
    if "terminos" in resultado:   # buscar_catalogo: terminos reconocidos y grados propuestos por uso
        return len(resultado["terminos"]) + len(resultado.get("candidatos_por_uso") or [])
    return len(resultado.get("productos") or resultado.get("alternativas") or resultado.get("propuestas") or [])


def _ids_en_orden(resultado) -> list[str]:
    """Como ids_en_resultado, pero conservando el orden en que la herramienta los devolvio."""
    if isinstance(resultado, dict):
        ids = [resultado["id"]] if isinstance(resultado.get("id"), str) else []
        return ids + [i for v in resultado.values() for i in _ids_en_orden(v)]
    if isinstance(resultado, list):
        return [i for v in resultado for i in _ids_en_orden(v)]
    return []
