"""API HTTP del asistente y servidor de la PWA.

Capa fina: traduce peticiones HTTP a llamadas al nucleo (asistente/) y al
almacen de la aplicacion, y las respuestas a JSON. No decide que se recomienda.

Cada sesion tiene su perfil (visitante, cliente o comercial) y su usuario: el
historial, los avisos y las notificaciones son de ese usuario. Sin login, la
cookie crea un visitante con usuario propio (anon-...). Con
PERFIL_POR_DEFECTO=comercial se vuelve al chat comun del equipo.

Arranque:  python -m servidor   (o uvicorn --factory servidor.api:crear_app)
"""

import base64
import binascii
import json
import queue
import re
import secrets
import threading
import time
from datetime import date
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from asistente import config
from asistente.agente import Asistente, Conversacion, Respuesta, cortesia
from asistente.datos import ErrorDatos, Inventario, crear_inventario
from asistente.proveedor import NOMBRES, ErrorProveedor, ProveedorLLM, crear_proveedor, msg_asistente, msg_usuario
from asistente.roles import CLIENTE, COMERCIAL, VISITANTE, Rol, perfil as obtener_perfil

from . import avisos
from .almacen import AlmacenApp, CorreoRepetido

ESTATICOS = Path(__file__).resolve().parent / "static"
COOKIE = "sesion"
EQUIPO = "equipo"   # usuario comun del modo heredado (PERFIL_POR_DEFECTO=comercial)


# --- Cuotas ---------------------------------------------------------------------

def limite_del_perfil(rol: Rol, limites: dict[str, int | None]) -> int | None:
    """Consultas al modelo por dia de un perfil; None = sin limite (el comercial nunca lo tiene)."""
    if rol is VISITANTE:
        return limites.get("visitante")
    if rol is CLIENTE:
        return limites.get("cliente")
    return None


def restantes(limite: int | None, consumidas: int) -> int | None:
    return None if limite is None else max(limite - consumidas, 0)


def hoy_local() -> str:
    return date.today().isoformat()


# --- Sesiones -------------------------------------------------------------------

@dataclass
class Sesion:
    usuario: str = EQUIPO                # dueño de conversaciones, avisos y notificaciones
    rol: Rol = COMERCIAL
    proveedor: str = config.PROVEEDOR    # modelo elegido en este navegador
    activa: int | None = None            # conversacion abierta; None = la proxima pregunta empieza una nueva
    # Contexto del modelo de cada conversacion usada en esta sesion. Mientras vive
    # la sesion se conserva entero (con las consultas a herramientas); si no esta,
    # se reconstruye desde el historial guardado.
    contextos: dict[int, Conversacion] = field(default_factory=dict)
    sin_stock: list[dict] = field(default_factory=list)   # criterios ofrecibles como aviso
    # Una pregunta a la vez por sesion: dos pestañas no pueden mezclar la conversacion.
    cerrojo: threading.Lock = field(default_factory=threading.Lock)
    correo: str | None = None            # correo de la cuenta, si la sesion es de un cliente o comercial

    def asignar(self, usuario: str, rol: Rol, correo: str | None = None) -> None:
        """Pasa la sesion a otra cuenta (login o registro). Vacia el estado de la anterior.
        Quien llama debe tener `cerrojo`."""
        self.usuario, self.rol, self.correo = usuario, rol, correo
        self.activa, self.sin_stock = None, []
        self.contextos.clear()


class Sesiones:
    """En memoria: un reinicio del servidor cierra todas las sesiones (suficiente para la demo)."""

    def __init__(self, perfil_por_defecto: Rol):
        self._sesiones: dict[str, Sesion] = {}
        self._perfil = perfil_por_defecto

    def abrir(self) -> str:
        token = secrets.token_urlsafe(32)
        # El usuario no es el token de la cookie (secreto): es un id aparte. Solo el modo
        # heredado de comercial comparte usuario, para seguir con un historial comun.
        usuario = EQUIPO if self._perfil is COMERCIAL else "anon-" + secrets.token_hex(8)
        self._sesiones[token] = Sesion(usuario=usuario, rol=self._perfil)
        return token

    def obtener(self, token: str | None) -> Sesion | None:
        return self._sesiones.get(token) if token else None

    def token_de(self, sesion: Sesion) -> str | None:
        return next((t for t, s in self._sesiones.items() if s is sesion), None)

    def cerrar(self, token: str) -> None:
        self._sesiones.pop(token, None)

    def rotar(self, token_viejo: str | None, sesion: Sesion) -> str:
        """Da a la sesion un token nuevo (al cambiar de identidad, contra la fijacion de sesion).
        El token viejo deja de valer; si ya estaba cerrado (salir en paralelo), la sesion se reinscribe."""
        if token_viejo:
            self._sesiones.pop(token_viejo, None)
        token = secrets.token_urlsafe(32)
        self._sesiones[token] = sesion
        return token


# --- Cuerpos de las peticiones --------------------------------------------------

# Imagenes y PDF que lee el modelo. Limites del proveedor: 5 MB por imagen; los PDF
# se limitan a 10 MB para que la peticion no se dispare.
TIPOS_ADJUNTO = {"image/jpeg": "imagen", "image/png": "imagen", "image/gif": "imagen", "image/webp": "imagen",
                 "application/pdf": "pdf"}
MAX_BYTES_ADJUNTO = {"imagen": 5_000_000, "pdf": 10_000_000}


class Adjunto(BaseModel):
    nombre: str = Field(default="adjunto", max_length=200)
    media_type: str
    datos: str = Field(max_length=14_000_000)   # base64

    @model_validator(mode="after")
    def comprobar(self):
        tipo = TIPOS_ADJUNTO.get(self.media_type)
        if tipo is None:
            raise ValueError("Solo se pueden adjuntar imágenes (JPG, PNG, GIF, WebP) o PDF.")
        try:
            tamano = len(base64.b64decode(self.datos, validate=True))
        except (binascii.Error, ValueError):
            raise ValueError("El adjunto no está bien codificado.") from None
        if tamano > MAX_BYTES_ADJUNTO[tipo]:
            raise ValueError(f"El adjunto es demasiado grande (máximo {MAX_BYTES_ADJUNTO[tipo] // 1_000_000} MB).")
        return self

    def para_el_modelo(self) -> dict:
        return {"tipo": TIPOS_ADJUNTO[self.media_type], "media_type": self.media_type, "datos": self.datos}


class Pregunta(BaseModel):
    pregunta: str = Field(default="", max_length=8000)
    conversacion: int | None = None   # None = la conversacion abierta en la sesion (o una nueva)
    adjuntos: list[Adjunto] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def algo_que_responder(self):
        if not self.pregunta.strip() and not self.adjuntos:
            raise ValueError("Escriba una pregunta o adjunte un archivo.")
        return self

    def para_historial(self) -> str:
        """Lo que se guarda y se enseña de la pregunta: el texto y los nombres de los adjuntos
        (el archivo no se guarda: solo lo lee el modelo en este turno)."""
        nombres = ", ".join(a.nombre for a in self.adjuntos)
        if not nombres:
            return self.pregunta
        return (self.pregunta.strip() + "\n\n" if self.pregunta.strip() else "") + f"📎 {nombres}"


_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _correo_valido(valor: str) -> str:
    valor = valor.strip().lower()
    if not _CORREO.match(valor):
        raise ValueError("El correo no es válido.")
    return valor


class Registro(BaseModel):
    nombre: str = Field(min_length=1, max_length=200)
    empresa: str = Field(default="", max_length=200)
    correo: str = Field(max_length=200)
    telefono: str = Field(default="", max_length=40)
    clave: str = Field(min_length=8, max_length=200)

    @model_validator(mode="after")
    def normalizar(self):
        self.correo = _correo_valido(self.correo)
        self.nombre = self.nombre.strip()
        if not self.nombre:
            raise ValueError("Escriba su nombre.")
        return self


class PeticionContacto(BaseModel):
    motivo: Literal["llamada", "precio"]
    nombre: str = Field(default="", max_length=200)
    empresa: str = Field(default="", max_length=200)
    correo: str = Field(default="", max_length=200)
    telefono: str = Field(default="", max_length=40)
    bultos: list[str] = Field(default_factory=list, max_length=50)
    conversacion_id: int | None = None

    @model_validator(mode="after")
    def normalizar(self):
        if self.correo.strip():
            self.correo = _correo_valido(self.correo)
        return self


class Credenciales(BaseModel):
    correo: str = Field(max_length=200)
    clave: str = Field(max_length=200)


class AltaCliente(BaseModel):
    nombre: str = Field(min_length=1, max_length=200)
    empresa: str = Field(default="", max_length=200)
    correo: str = Field(max_length=200)
    telefono: str = Field(default="", max_length=40)

    @model_validator(mode="after")
    def normalizar(self):
        self.correo = _correo_valido(self.correo)
        self.nombre = self.nombre.strip()
        if not self.nombre:
            raise ValueError("Escriba el nombre.")
        return self


class EleccionModelo(BaseModel):
    proveedor: str


class PeticionAviso(BaseModel):
    busqueda: int = Field(ge=0)   # posicion en la lista sin_stock de la ultima respuesta


# --- Aplicacion -----------------------------------------------------------------

def crear_app(asistente: Asistente | None = None, almacen: AlmacenApp | None = None,
              inventario: Inventario | None = None,
              fabrica: Callable[[str], ProveedorLLM] = crear_proveedor,
              perfil_por_defecto: str | None = None,
              limites: dict[str, int | None] | None = None,
              hoy: Callable[[], str] = hoy_local,
              comerciales: list[tuple[str, str, str]] | None = None,
              reloj: Callable[[], float] = time.monotonic,
              acceso: str | None = None) -> FastAPI:
    """Los tests pasan un asistente con el modelo guionizado, un almacen en memoria
    y, si cambian de modelo, una fabrica de proveedores falsos. `perfil_por_defecto`
    (por defecto config.PERFIL_POR_DEFECTO) es el perfil de una sesion nueva. `limites`
    ({"visitante": n, "cliente": n|None}) y `hoy` (dia local AAAA-MM-DD) se inyectan en los tests.
    `comerciales` ([(correo, clave, nombre)], por defecto config.DEMO_COMERCIALES) se siembran como cuentas comercial. `reloj` (segundos) se inyecta en los tests del bloqueo."""
    limites = limites if limites is not None else {"visitante": config.LIMITE_VISITANTE_DIA,
                                                   "cliente": config.LIMITE_CLIENTE_DIA}
    app = FastAPI(title="Asistente de inventario", docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.middleware("http")
    async def sin_copias_viejas(request: Request, llamar):
        # La PWA (index, js, css) se revalida en cada carga: si el fichero no ha
        # cambiado, el servidor responde 304 y no se descarga; si ha cambiado, se ve
        # la version nueva sin tener que borrar la cache del navegador.
        respuesta = await llamar(request)
        if not request.url.path.startswith("/api/"):
            respuesta.headers["Cache-Control"] = "no-cache"
        return respuesta
    acceso = (acceso or config.ACCESO).lower()
    if acceso not in ("perfiles", "libre"):
        raise ValueError(f"ACCESO no valido: {acceso!r}. Usa perfiles o libre.")
    # Modo libre: el chat comun del equipo para todos (perfil comercial, sin cuotas).
    perfil_inicial = "comercial" if acceso == "libre" else (perfil_por_defecto or config.PERFIL_POR_DEFECTO)
    sesiones = Sesiones(obtener_perfil(perfil_inicial))
    almacen = almacen or AlmacenApp(config.RUTA_APP_DB)
    for correo, clave, nombre in (config.DEMO_COMERCIALES if comerciales is None else comerciales):
        almacen.asegurar_comercial(correo, nombre, clave)
    fallos: dict[str, tuple[int, float]] = {}   # correo -> (fallos seguidos, instante del ultimo)

    # El asistente se crea en la primera pregunta: asi el servidor arranca aunque
    # falte la clave del modelo, y el fallo se ve en el chat, no en la consola.
    # Un asistente por proveedor, creado la primera vez que alguien lo usa.
    estado = {"asistentes": {config.PROVEEDOR: asistente} if asistente else {},
              "inventario": inventario or (asistente.inventario if asistente else None)}
    cerrojo_creacion = threading.Lock()

    def obtener_asistente(proveedor: str) -> Asistente:
        with cerrojo_creacion:
            if proveedor not in estado["asistentes"]:
                inv = estado["inventario"] or crear_inventario()
                estado["inventario"] = inv
                estado["asistentes"][proveedor] = Asistente(fabrica(proveedor), inv)
            return estado["asistentes"][proveedor]

    def obtener_inventario() -> Inventario:
        with cerrojo_creacion:
            if estado["inventario"] is None:
                estado["inventario"] = crear_inventario()
            return estado["inventario"]

    def poner_cookie(response: Response, token: str) -> None:
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=config.COOKIE_SEGURA)

    @app.exception_handler(RequestValidationError)
    async def validacion(request: Request, error: RequestValidationError) -> JSONResponse:
        # Como el de FastAPI, pero sin devolver lo que se envio (`input`): ahi viajaria la clave.
        detalle = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in error.errors()]
        return JSONResponse({"detail": detalle}, status_code=422)

    def sesion_actual(request: Request, response: Response) -> Sesion:
        """Sesion anonima del navegador: se crea sola la primera vez, sin pedir nada."""
        sesion = sesiones.obtener(request.cookies.get(COOKIE))
        if sesion is None:
            token = sesiones.abrir()
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=config.COOKIE_SEGURA)
            sesion = sesiones.obtener(token)
        return sesion

    def consultas_restantes(sesion: Sesion) -> int | None:
        limite = limite_del_perfil(sesion.rol, limites)
        return None if limite is None else restantes(limite, almacen.consumo(sesion.usuario, hoy()))

    def perfil(sesion: Sesion) -> dict:
        propia = almacen.cuenta(sesion.correo) if sesion.correo else None
        return {"nombre": propia["nombre"] if propia else None, "correo": sesion.correo, "consultas_restantes": consultas_restantes(sesion), "rol": sesion.rol.nombre, "usuario": sesion.usuario, "ve_razonamiento": sesion.rol.ve_razonamiento,
                "modelo": sesion.proveedor, "modelos": [{"id": k, "nombre": v} for k, v in NOMBRES.items()],
                "acceso": acceso}

    def con_perfiles() -> None:
        """En modo libre no hay cuentas ni contactos: estas rutas quedan apagadas."""
        if acceso == "libre":
            raise HTTPException(403, "El acceso por perfiles está apagado en esta instalación (ACCESO=libre).")

    # --- Sesion -----------------------------------------------------------------

    @app.get("/api/yo")
    def yo(sesion: Sesion = Depends(sesion_actual)) -> dict:
        return perfil(sesion)

    @app.post("/api/modelo")
    def elegir_modelo(datos: EleccionModelo, sesion: Sesion = Depends(sesion_actual)) -> dict:
        if datos.proveedor not in NOMBRES:
            raise HTTPException(400, f"Modelo desconocido: {datos.proveedor}.")
        if not sesion.cerrojo.acquire(blocking=False):
            raise HTTPException(409, "Espere a que termine la respuesta anterior.")
        try:
            if datos.proveedor != sesion.proveedor:
                sesion.proveedor = datos.proveedor
                # Cada proveedor guarda sus mensajes internos en su propio formato: al
                # cambiar, el contexto se reconstruye desde el historial en texto plano.
                sesion.contextos.clear()
        finally:
            sesion.cerrojo.release()
        return perfil(sesion)

    # --- Registro y contacto ------------------------------------------------------

    @app.post("/api/registro")
    def registro(datos: Registro, request: Request, response: Response,
                 sesion: Sesion = Depends(sesion_actual), _apagado: None = Depends(con_perfiles)) -> dict:
        """Un visitante se registra: se crea su cuenta de cliente, entra con ella y conserva su historial."""
        if not sesion.cerrojo.acquire(blocking=False):
            raise HTTPException(409, "Espere a que termine la respuesta anterior.")
        try:
            if sesion.rol is COMERCIAL:
                raise HTTPException(403, "Los comerciales no se registran como clientes.")
            if sesion.rol is not VISITANTE:
                raise HTTPException(409, "Ya ha iniciado sesión.")
            token_viejo = sesiones.token_de(sesion)   # antes de tocar la base
            try:
                cuenta_nueva = almacen.registrar_cliente(sesion.usuario, datos.correo, datos.nombre, datos.clave,
                                                         datos.empresa, datos.telefono)
            except CorreoRepetido:
                raise HTTPException(409, "Ya existe una cuenta con ese correo.") from None
            sesion.asignar(f"cliente-{cuenta_nueva['id']}", CLIENTE, datos.correo)
            # Nuevo token: el de antes (que pudo conocer otra persona) deja de valer.
            token = sesiones.rotar(token_viejo, sesion)
            poner_cookie(response, token)
        finally:
            sesion.cerrojo.release()
        return perfil(sesion)

    # --- Inicio y cierre de sesion ------------------------------------------------

    MAX_FALLOS, BLOQUEO_S = 5, 300

    @app.post("/api/entrar")
    def entrar(datos: Credenciales, response: Response, sesion: Sesion = Depends(sesion_actual),
               _apagado: None = Depends(con_perfiles)) -> dict:
        """Inicio de sesion de cliente o comercial. Mismo 401 con correo desconocido o clave mala."""
        correo = datos.correo.strip().lower()
        # Bloqueo antes de mirar la clave: tras MAX_FALLOS seguidos se rechaza cualquier intento,
        # tambien el bueno, durante BLOQUEO_S. Si la clave buena entrara siempre, probar claves sin
        # parar acabaria funcionando: el bloqueo no frenaria nada.
        ahora = reloj()
        n, ultimo = fallos.get(correo, (0, 0.0))
        if ahora - ultimo > BLOQUEO_S:   # el contador decae solo
            n = 0
        if n >= MAX_FALLOS:
            raise HTTPException(429, "Demasiados intentos. Espere unos minutos.")
        cuenta_ok = almacen.comprobar_clave(correo, datos.clave)
        if cuenta_ok is None:
            if len(fallos) > 10_000:   # tope de memoria: solo salen las entradas caducadas
                for c in [c for c, (_, u) in fallos.items() if ahora - u > BLOQUEO_S]:
                    del fallos[c]
            fallos[correo] = (n + 1, ahora)
            raise HTTPException(401, "Correo o clave incorrectos.")
        fallos.pop(correo, None)
        if not sesion.cerrojo.acquire(blocking=False):
            raise HTTPException(409, "Espere a que termine la respuesta anterior.")
        try:
            rol = obtener_perfil(cuenta_ok["rol"])
            nuevo = f"{cuenta_ok['rol']}-{cuenta_ok['id']}"
            # El historial del visitante pasa a la cuenta de un cliente (como al registrarse); al comercial no:
            # su trabajo no se mezcla con una conversacion anonima. El modo comun (EQUIPO) tampoco se traslada.
            if rol is CLIENTE and sesion.rol is VISITANTE and sesion.usuario.startswith("anon-"):
                almacen.reasignar_usuario(sesion.usuario, nuevo)
            sesion.asignar(nuevo, rol, cuenta_ok["correo"])
            token = sesiones.rotar(sesiones.token_de(sesion), sesion)
            poner_cookie(response, token)
        finally:
            sesion.cerrojo.release()
        return perfil(sesion)

    @app.post("/api/salir")
    def salir(request: Request, response: Response) -> dict:
        """Cierra la sesion: el token deja de valer y el navegador vuelve a ser un visitante nuevo."""
        sesiones.cerrar(request.cookies.get(COOKIE) or "")
        token = sesiones.abrir()
        poner_cookie(response, token)
        return perfil(sesiones.obtener(token))

    # --- Solo comercial -----------------------------------------------------------

    def comercial_actual(sesion: Sesion = Depends(sesion_actual)) -> Sesion:
        if sesion.rol is not COMERCIAL:
            raise HTTPException(403, "Solo para comerciales.")
        return sesion

    @app.get("/api/contactos")
    def ver_contactos(pendientes: bool = False, _: Sesion = Depends(comercial_actual),
                      _apagado: None = Depends(con_perfiles)) -> list[dict]:
        return almacen.contactos(pendientes=pendientes)

    @app.post("/api/contactos/{contacto_id}/atendido")
    def atender_contacto(contacto_id: int, _: Sesion = Depends(comercial_actual),
                         _apagado: None = Depends(con_perfiles)) -> dict:
        if not almacen.marcar_atendido(contacto_id):
            raise HTTPException(404, "No existe ese contacto.")
        return {"ok": True}

    @app.post("/api/clientes")
    def alta_cliente(datos: AltaCliente, sesion: Sesion = Depends(comercial_actual),
                     _apagado: None = Depends(con_perfiles)) -> dict:
        """El comercial da de alta a un cliente. La clave temporal se devuelve aqui y no se guarda en claro."""
        clave = secrets.token_urlsafe(9)
        try:
            nueva = almacen.crear_cuenta(datos.correo, datos.nombre, clave, "cliente", datos.empresa,
                                         datos.telefono, sesion.correo or sesion.usuario)
        except CorreoRepetido:
            raise HTTPException(409, "Ya existe una cuenta con ese correo.") from None
        return {"cuenta": nueva, "clave_temporal": clave}

    def resumen_de(conversacion: dict, preguntas: int = 3, largo: int = 200) -> str:
        """Las ultimas preguntas del usuario, recortadas: lo hace el codigo, no el modelo."""
        ultimas = [" ".join(t["pregunta"].split()) for t in conversacion["turnos"]][-preguntas:]
        return "\n".join("- " + (p if len(p) <= largo else p[:largo - 1].rstrip() + "…") for p in ultimas)

    @app.post("/api/contacto")
    def contacto(datos: PeticionContacto, sesion: Sesion = Depends(sesion_actual),
                 _apagado: None = Depends(con_perfiles)) -> dict:
        """Peticion de llamada o de precio a un comercial. No gasta cuota: es la salida del 402."""
        if sesion.rol is COMERCIAL:
            raise HTTPException(403, "Los comerciales no necesitan pedir contacto.")
        cuenta_propia = almacen.cuenta(sesion.correo) if sesion.correo else None
        nombre = datos.nombre.strip() or (cuenta_propia or {}).get("nombre", "")
        correo = datos.correo or (cuenta_propia or {}).get("correo", "")
        telefono = datos.telefono.strip() or (cuenta_propia or {}).get("telefono", "")
        empresa = datos.empresa.strip() or (cuenta_propia or {}).get("empresa", "")
        if not nombre or not (correo or telefono):
            raise HTTPException(422, "Indique su nombre y un teléfono o un correo para poder contactarle.")
        resumen, citables = "", set()
        # Sin conversacion explicita vale la abierta en la sesion; solo se aceptan bultos que se mostraron en ella.
        conv_id = datos.conversacion_id if datos.conversacion_id is not None else sesion.activa
        if conv_id is not None:
            guardada = almacen.conversacion(conv_id, sesion.usuario)
            if guardada is None and datos.conversacion_id is not None:
                raise HTTPException(404, "No existe esa conversación.")
            if guardada is not None:
                resumen, citables = resumen_de(guardada), guardada["evidencia"]
        bultos = list(dict.fromkeys(datos.bultos))
        existentes = {b["id"] for b in obtener_inventario().por_ids(bultos)}
        validos = [b for b in bultos if b in existentes and b in citables]
        if len(validos) != len(bultos):
            raise HTTPException(422, {"mensaje": "Hay bultos que no existen o que no se han mostrado en la conversación.",
                                      "no_validos": [b for b in bultos if b not in validos], "validos": validos})
        return {"id": almacen.crear_contacto(datos.motivo, nombre, sesion.usuario, empresa, correo, telefono,
                                             bultos, resumen)}

    # --- Chat -------------------------------------------------------------------

    @app.post("/api/conversacion/nueva")
    def nueva(sesion: Sesion = Depends(sesion_actual)) -> dict:
        with sesion.cerrojo:
            sesion.activa, sesion.sin_stock = None, []
        return {"ok": True}

    @app.get("/api/conversaciones")
    def ver_conversaciones(sesion: Sesion = Depends(sesion_actual)) -> list[dict]:
        return almacen.conversaciones(sesion.usuario)

    @app.get("/api/conversaciones/{conversacion_id}")
    def ver_conversacion(conversacion_id: int, sesion: Sesion = Depends(sesion_actual)) -> dict:
        guardada = almacen.conversacion(conversacion_id, sesion.usuario)
        if guardada is None:
            raise HTTPException(404, "No existe esa conversación.")
        # Los adjuntos se quedan en el servidor (solo los lee el modelo): al navegador va el nombre.
        turnos = [{k: v for k, v in t.items() if k != "adjuntos"} for t in guardada["turnos"]]
        return {"id": guardada["id"], "titulo": guardada["titulo"], "turnos": turnos}

    @app.delete("/api/conversaciones/{conversacion_id}")
    def borrar_conversacion(conversacion_id: int, sesion: Sesion = Depends(sesion_actual)) -> dict:
        if not almacen.borrar_conversacion(conversacion_id, sesion.usuario):
            raise HTTPException(404, "No existe esa conversación.")
        sesion.contextos.pop(conversacion_id, None)
        if sesion.activa == conversacion_id:
            sesion.activa, sesion.sin_stock = None, []
        return {"ok": True}

    def contexto(sesion: Sesion, conversacion_id: int) -> Conversacion:
        if conversacion_id not in sesion.contextos:
            guardada = almacen.conversacion(conversacion_id, sesion.usuario)
            if guardada is None:
                raise HTTPException(404, "No existe esa conversación.")
            sesion.contextos[conversacion_id] = _reconstruir(guardada)
        return sesion.contextos[conversacion_id]

    def cuenta(datos: Pregunta) -> bool:
        """Una consulta es una pregunta que llega al modelo: los saludos y gracias no."""
        return bool(datos.adjuntos) or cortesia(datos.pregunta) is None

    def comprobar_cuota(datos: Pregunta, sesion: Sesion) -> None:
        if cuenta(datos) and consultas_restantes(sesion) == 0:
            limite = limite_del_perfil(sesion.rol, limites)
            raise HTTPException(402, {"motivo": "limite", "consultas_restantes": 0,
                                      "mensaje": f"Ha agotado las {limite} consultas de hoy. "
                                                 "Vuelva mañana o hable con un comercial."})

    def responder(datos: Pregunta, sesion: Sesion, al_evento=None) -> dict:
        if not sesion.cerrojo.acquire(blocking=False):
            raise HTTPException(409, "Espere a que termine la respuesta anterior.")
        try:
            comprobar_cuota(datos, sesion)
            dia = hoy()
            try:
                asistente = obtener_asistente(sesion.proveedor).con_rol(sesion.rol)
            except (ErrorProveedor, ErrorDatos) as e:
                raise HTTPException(503, str(e)) from None
            conv_id = datos.conversacion if datos.conversacion is not None else sesion.activa
            conv = contexto(sesion, conv_id) if conv_id is not None else Conversacion()
            n_mensajes, evidencia = len(conv.mensajes), set(conv.evidencia)
            try:
                respuesta = asistente.responder(datos.pregunta, conv, al_evento,
                                                [a.para_el_modelo() for a in datos.adjuntos])
            except ErrorProveedor as e:
                raise HTTPException(502, str(e)) from None
            except Exception as e:
                # El asistente ya deshace la conversacion ante ErrorProveedor; aqui
                # se cubre cualquier otro fallo para que la pregunta se pueda repetir.
                del conv.mensajes[n_mensajes:]
                conv.evidencia = evidencia
                detalle = f"Error inesperado: {e}" if sesion.rol is COMERCIAL else \
                    "Ha ocurrido un error inesperado. Inténtelo de nuevo."
                raise HTTPException(500, detalle) from None
            # La conversacion se crea con la primera respuesta buena: un fallo no deja entradas vacias.
            if conv_id is None:
                conv_id = almacen.crear_conversacion(sesion.usuario, _titulo(datos.para_historial()))
                sesion.contextos[conv_id] = conv
            sesion.activa = conv_id
            sesion.sin_stock = avisos.busquedas_sin_stock(respuesta)
            resultado = _a_json(respuesta, sesion)
            # Los botones de aviso dependen de la sesion: en el historial no se guardan.
            almacen.guardar_turno(conv_id, datos.para_historial(), resultado | {"sin_stock": []}, conv.evidencia,
                                  [a.para_el_modelo() for a in datos.adjuntos])
            if cuenta(datos):
                almacen.sumar_consumo(sesion.usuario, dia)
            return resultado | {"conversacion": conv_id, "consultas_restantes": consultas_restantes(sesion)}
        finally:
            sesion.cerrojo.release()

    @app.post("/api/preguntar")
    def preguntar(datos: Pregunta, sesion: Sesion = Depends(sesion_actual)) -> dict:
        return responder(datos, sesion)

    @app.post("/api/preguntar/vivo")
    def preguntar_en_vivo(datos: Pregunta, sesion: Sesion = Depends(sesion_actual)) -> StreamingResponse:
        """Igual que /api/preguntar, pero va mandando los pasos del agente según ocurren.

        Una línea JSON por evento (NDJSON): {"tipo": "paso", ...} mientras trabaja y al
        final {"tipo": "respuesta", "datos": ...} o {"tipo": "error", ...}. El agente
        corre en un hilo y deja los eventos en una cola que esta respuesta va vaciando.
        """
        comprobar_cuota(datos, sesion)   # el 402 va antes de abrir el stream
        cola: queue.Queue = queue.Queue()

        def trabajar():
            try:
                al_evento = lambda tipo, d: cola.put({"tipo": "paso", "paso": tipo} | _paso_visible(tipo, d, sesion.rol))
                cola.put({"tipo": "respuesta", "datos": responder(datos, sesion, al_evento)})
            except HTTPException as e:
                cola.put({"tipo": "error", "estado": e.status_code, "detalle": e.detail})
            finally:
                cola.put(None)

        threading.Thread(target=trabajar, daemon=True).start()

        def flujo():
            while (evento := cola.get()) is not None:
                yield json.dumps(evento, ensure_ascii=False, default=str) + "\n"

        return StreamingResponse(flujo(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # --- Avisos de reposicion ---------------------------------------------------

    @app.post("/api/avisos")
    def crear_aviso(datos: PeticionAviso, sesion: Sesion = Depends(sesion_actual)) -> dict:
        # Los criterios salen de la sesion (lo que busco el asistente), no del navegador.
        if datos.busqueda >= len(sesion.sin_stock):
            raise HTTPException(404, "Esa búsqueda ya no está disponible. Vuelva a preguntar.")
        criterios = sesion.sin_stock[datos.busqueda]
        return {"id": almacen.crear_aviso(sesion.usuario, criterios), "descripcion": avisos.describir(criterios)}

    @app.get("/api/avisos")
    def ver_avisos(sesion: Sesion = Depends(sesion_actual)) -> list[dict]:
        # El comercial ve todos (demanda no atendida); los demas, solo los suyos.
        propios = None if sesion.rol is COMERCIAL else sesion.usuario
        return [a | {"descripcion": avisos.describir(a["criterios"])} for a in almacen.avisos(propios)]

    @app.post("/api/avisos/comprobar")
    def comprobar_avisos(sesion: Sesion = Depends(sesion_actual)) -> dict:
        cumplidos = avisos.comprobar(almacen, obtener_inventario())
        # Se comprueban y notifican todos, pero cada uno solo se entera de los suyos.
        if sesion.rol is not COMERCIAL:
            cumplidos = [a for a in cumplidos if a["usuario"] == sesion.usuario]
        return {"cumplidos": [a["id"] for a in cumplidos]}

    # --- Notificaciones ---------------------------------------------------------
    # La PWA las consulta cada pocos segundos y las enseña como notificacion del
    # sistema. Web Push con VAPID (avisar con la app cerrada) queda pendiente.

    @app.get("/api/notificaciones")
    def notificaciones(desde: int = 0, sesion: Sesion = Depends(sesion_actual)) -> list[dict]:
        return almacen.notificaciones(sesion.usuario, sesion.rol.nombre, desde)  # las suyas y, si es comercial, las dirigidas a comerciales

    # --- PWA --------------------------------------------------------------------

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> FileResponse:
        # En la raiz para que su alcance cubra toda la app; sin cache para que se actualice.
        return FileResponse(ESTATICOS / "sw.js", media_type="text/javascript",
                            headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=ESTATICOS, html=True), name="pwa")
    return app


def _titulo(pregunta: str, largo: int = 60) -> str:
    """Primera frase de la pregunta, sin modelo: gratis e instantaneo."""
    texto = " ".join(pregunta.split())
    return texto if len(texto) <= largo else texto[:largo - 1].rstrip() + "…"


def _reconstruir(guardada: dict) -> Conversacion:
    """Contexto del modelo a partir del historial: preguntas y respuestas en texto.

    Las consultas a herramientas de turnos anteriores no se guardan (su formato
    depende del proveedor); si el modelo necesita datos frescos, vuelve a buscar.
    La evidencia si se conserva, para que el validador acepte los ids ya vistos.
    """
    conv = Conversacion(evidencia=set(guardada["evidencia"]))
    for t in guardada["turnos"]:
        # Los adjuntos vuelven con su pregunta: "vuelve a leer el documento" sigue funcionando.
        conv.mensajes += [msg_usuario(t["pregunta"], t.get("adjuntos")), msg_asistente(t["respuesta"]["texto"])]
    return conv


def _paso_visible(tipo: str, datos: dict, rol: Rol) -> dict:
    """Lo que el navegador puede saber de un paso: herramienta, filtros pedidos y cuántos
    productos salieron. Nunca el resultado: eso solo va en el razonamiento, según el rol."""
    if tipo == "herramienta":
        return {"herramienta": datos["nombre"], "argumentos": rol.filtrar(datos["argumentos"])}
    if tipo == "resultado":
        return {"herramienta": datos["nombre"], "productos": datos["productos"], "error": datos["error"]}
    return {k: v for k, v in datos.items() if isinstance(v, (int, float, bool))}


def _a_json(respuesta: Respuesta, sesion: Sesion) -> dict:
    """Lo que viaja al navegador. Los productos ya vienen filtrados por el nucleo segun el rol."""
    datos = {
        "texto": respuesta.texto,
        "verificada": respuesta.verificada,
        "productos": respuesta.productos,
        "sin_stock": [{"busqueda": i, "descripcion": avisos.describir(c)} for i, c in enumerate(sesion.sin_stock)],
    }
    if sesion.rol.ve_razonamiento:
        datos["razonamiento"] = {
            "traza": [asdict(p) for p in respuesta.traza],
            "citados": respuesta.validacion.citados,
            "rechazados": respuesta.rechazados,
            "reintentada": respuesta.reintentada,
            "llamadas_llm": respuesta.llamadas_llm,
            "tokens_entrada": respuesta.tokens_entrada,
            "tokens_salida": respuesta.tokens_salida,
            "ms": respuesta.ms,
            "modelo": NOMBRES.get(sesion.proveedor, sesion.proveedor),
        }
    return datos
