"""Almacen de la aplicacion: conversaciones, avisos de reposicion y notificaciones.

Va en una base SQLite propia, separada del inventario. El inventario es de
solo lectura; esto es lo unico que la aplicacion escribe.
"""

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

_ESQUEMA = """
-- Cada aviso es tambien un registro de demanda no atendida: no se borra al cumplirse.
CREATE TABLE IF NOT EXISTS avisos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario    TEXT NOT NULL,
    criterios  TEXT NOT NULL,
    creado     TEXT NOT NULL,
    cumplido   TEXT
);
-- Destino: un usuario concreto o un rol entero ("rol:comercial").
CREATE TABLE IF NOT EXISTS notificaciones (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    destino TEXT NOT NULL,
    titulo  TEXT NOT NULL,
    texto   TEXT NOT NULL,
    creada  TEXT NOT NULL
);
-- Historial de chat. Se guarda lo que vio el usuario (pregunta y respuesta ya
-- filtrada por su rol), no los mensajes internos del proveedor: asi el historial
-- sirve aunque se cambie de modelo.
CREATE TABLE IF NOT EXISTS conversaciones (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario     TEXT NOT NULL,
    titulo      TEXT NOT NULL,
    creada      TEXT NOT NULL,
    actualizada TEXT NOT NULL,
    evidencia   TEXT NOT NULL DEFAULT '[]'   -- ids que devolvieron las herramientas
);
CREATE TABLE IF NOT EXISTS turnos (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversacion_id INTEGER NOT NULL,
    pregunta        TEXT NOT NULL,
    respuesta       TEXT NOT NULL,             -- JSON tal como se envio al navegador
    creado          TEXT NOT NULL,
    adjuntos        TEXT                       -- JSON: imagenes y PDF de la pregunta, para releerlos en los turnos siguientes
);
CREATE INDEX IF NOT EXISTS turnos_conversacion ON turnos (conversacion_id);
-- Consultas al modelo por usuario y dia local (cuotas por perfil).
CREATE TABLE IF NOT EXISTS consumos (
    usuario TEXT NOT NULL,
    dia     TEXT NOT NULL,
    n       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (usuario, dia)
);
-- Cuentas de cliente y comercial. La clave nunca se guarda: solo su scrypt con sal propia.
CREATE TABLE IF NOT EXISTS cuentas (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    correo     TEXT NOT NULL UNIQUE,           -- en minusculas
    nombre     TEXT NOT NULL,
    empresa    TEXT NOT NULL DEFAULT '',
    telefono   TEXT NOT NULL DEFAULT '',
    rol        TEXT NOT NULL CHECK (rol IN ('cliente', 'comercial')),
    clave_hash BLOB NOT NULL,
    sal        BLOB NOT NULL,
    creada_por TEXT NOT NULL,                  -- "registro" o el correo del comercial que la creo
    creada     TEXT NOT NULL
);
-- Peticiones de contacto para los comerciales (registro, llamada, precio). Nunca llevan precio.
CREATE TABLE IF NOT EXISTS contactos (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre   TEXT NOT NULL,
    empresa  TEXT NOT NULL DEFAULT '',
    correo   TEXT NOT NULL DEFAULT '',
    telefono TEXT NOT NULL DEFAULT '',
    motivo   TEXT NOT NULL CHECK (motivo IN ('registro', 'llamada', 'precio')),
    bultos   TEXT NOT NULL DEFAULT '[]',       -- JSON: lista de ids
    resumen  TEXT NOT NULL DEFAULT '',
    usuario  TEXT NOT NULL,                    -- sesion de origen
    creado   TEXT NOT NULL,
    atendido INTEGER NOT NULL DEFAULT 0
);
"""


class CorreoRepetido(ValueError):
    """Ya existe una cuenta con ese correo."""


def _scrypt(clave: str, sal: bytes) -> bytes:
    return hashlib.scrypt(clave.encode(), salt=sal, n=2**14, r=8, p=1, dklen=32)


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")



class AlmacenApp:
    def __init__(self, ruta: Path | str):
        if str(ruta) != ":memory:":
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(str(ruta), check_same_thread=False)
        self._con.row_factory = sqlite3.Row
        # FastAPI atiende en varios hilos: un cerrojo evita escrituras cruzadas.
        self._cerrojo = threading.Lock()
        with self._cerrojo, self._con:
            self._con.executescript(_ESQUEMA)
            # Bases creadas antes de poder adjuntar archivos: se añade la columna.
            columnas = {f[1] for f in self._con.execute("PRAGMA table_info(turnos)")}
            if "adjuntos" not in columnas:
                self._con.execute("ALTER TABLE turnos ADD COLUMN adjuntos TEXT")

    def _ejecutar(self, sql: str, params=()) -> sqlite3.Cursor:
        with self._cerrojo, self._con:
            return self._con.execute(sql, params)

    def _filas(self, sql: str, params=()) -> list[dict]:
        with self._cerrojo:
            return [dict(f) for f in self._con.execute(sql, params)]

    # --- Conversaciones ---------------------------------------------------------
    # Todas las consultas filtran por usuario: nadie puede leer ni borrar el
    # historial de otro aunque adivine el id.

    def crear_conversacion(self, usuario: str, titulo: str) -> int:
        ahora = _ahora()
        cur = self._ejecutar("INSERT INTO conversaciones (usuario, titulo, creada, actualizada) VALUES (?, ?, ?, ?)",
                             (usuario, titulo, ahora, ahora))
        return cur.lastrowid

    def guardar_turno(self, conversacion_id: int, pregunta: str, respuesta: dict, evidencia: set[str],
                      adjuntos: list[dict] | None = None) -> None:
        with self._cerrojo, self._con:
            cur = self._con.execute("UPDATE conversaciones SET actualizada = ?, evidencia = ? WHERE id = ?",
                                    (_ahora(), json.dumps(sorted(evidencia)), conversacion_id))
            if cur.rowcount:   # 0 = la borraron mientras se respondia: no se deja un turno huerfano
                self._con.execute(
                    "INSERT INTO turnos (conversacion_id, pregunta, respuesta, creado, adjuntos) VALUES (?, ?, ?, ?, ?)",
                    (conversacion_id, pregunta, json.dumps(respuesta, ensure_ascii=False), _ahora(),
                     json.dumps(adjuntos) if adjuntos else None))

    def conversaciones(self, usuario: str) -> list[dict]:
        # Orden por el ultimo turno y no por la hora: dos turnos en el mismo segundo no empatan.
        return self._filas(
            "SELECT c.id, c.titulo, c.creada, c.actualizada FROM conversaciones c WHERE c.usuario = ? "
            "ORDER BY (SELECT MAX(t.id) FROM turnos t WHERE t.conversacion_id = c.id) DESC, c.id DESC", (usuario,))

    def conversacion(self, conversacion_id: int, usuario: str) -> dict | None:
        filas = self._filas("SELECT * FROM conversaciones WHERE id = ? AND usuario = ?", (conversacion_id, usuario))
        if not filas:
            return None
        turnos = self._filas("SELECT pregunta, respuesta, creado, adjuntos FROM turnos WHERE conversacion_id = ? ORDER BY id",
                             (conversacion_id,))
        return filas[0] | {"evidencia": set(json.loads(filas[0]["evidencia"])),
                           "turnos": [t | {"respuesta": json.loads(t["respuesta"]), "adjuntos": json.loads(t["adjuntos"] or "[]")}
                                      for t in turnos]}

    def borrar_conversacion(self, conversacion_id: int, usuario: str) -> bool:
        with self._cerrojo, self._con:
            cur = self._con.execute("DELETE FROM conversaciones WHERE id = ? AND usuario = ?", (conversacion_id, usuario))
            if cur.rowcount:
                self._con.execute("DELETE FROM turnos WHERE conversacion_id = ?", (conversacion_id,))
            return bool(cur.rowcount)

    # --- Avisos de reposicion ---------------------------------------------------

    def crear_aviso(self, usuario: str, criterios: dict) -> int:
        cur = self._ejecutar("INSERT INTO avisos (usuario, criterios, creado) VALUES (?, ?, ?)",
                             (usuario, json.dumps(criterios, ensure_ascii=False), _ahora()))
        return cur.lastrowid

    def avisos(self, usuario: str | None = None, pendientes: bool = False) -> list[dict]:
        sql, params = "SELECT * FROM avisos WHERE 1=1", []
        if usuario is not None:
            sql += " AND usuario = ?"
            params.append(usuario)
        if pendientes:
            sql += " AND cumplido IS NULL"
        filas = self._filas(sql + " ORDER BY id DESC", params)
        return [f | {"criterios": json.loads(f["criterios"])} for f in filas]

    def cumplir_aviso(self, aviso_id: int) -> None:
        self._ejecutar("UPDATE avisos SET cumplido = ? WHERE id = ?", (_ahora(), aviso_id))

    # --- Notificaciones ---------------------------------------------------------

    def notificar(self, destino: str, titulo: str, texto: str) -> int:
        cur = self._ejecutar("INSERT INTO notificaciones (destino, titulo, texto, creada) VALUES (?, ?, ?, ?)",
                             (destino, titulo, texto, _ahora()))
        return cur.lastrowid

    def notificaciones(self, usuario: str, rol: str, desde: int = 0) -> list[dict]:
        return self._filas(
            "SELECT * FROM notificaciones WHERE destino IN (?, ?) AND id > ? ORDER BY id",
            (usuario, f"rol:{rol}", desde))

    # --- Cuotas -----------------------------------------------------------------
    # El dia (AAAA-MM-DD, hora local) lo pone quien llama: asi los tests lo controlan.

    def consumo(self, usuario: str, dia: str) -> int:
        filas = self._filas("SELECT n FROM consumos WHERE usuario = ? AND dia = ?", (usuario, dia))
        return filas[0]["n"] if filas else 0

    def sumar_consumo(self, usuario: str, dia: str) -> None:
        self._ejecutar("INSERT INTO consumos (usuario, dia, n) VALUES (?, ?, 1) "
                       "ON CONFLICT (usuario, dia) DO UPDATE SET n = n + 1", (usuario, dia))

    # --- Cuentas ----------------------------------------------------------------
    # Del almacen no sale nunca el hash ni la sal.

    _CAMPOS_CUENTA = "id, correo, nombre, empresa, telefono, rol, creada_por, creada"

    def crear_cuenta(self, correo: str, nombre: str, clave: str, rol: str = "cliente", empresa: str = "",
                     telefono: str = "", creada_por: str = "registro") -> dict:
        """Crea una cuenta. Lanza CorreoRepetido si el correo ya existe."""
        correo = correo.strip().lower()
        sal = secrets.token_bytes(16)
        try:
            self._ejecutar(
                "INSERT INTO cuentas (correo, nombre, empresa, telefono, rol, clave_hash, sal, creada_por, creada) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (correo, nombre, empresa, telefono, rol, _scrypt(clave, sal), sal, creada_por, _ahora()))
        except sqlite3.IntegrityError:
            raise CorreoRepetido(correo) from None
        return self.cuenta(correo)

    def cuenta(self, correo: str) -> dict | None:
        filas = self._filas(f"SELECT {self._CAMPOS_CUENTA} FROM cuentas WHERE correo = ?", (correo.strip().lower(),))
        return filas[0] if filas else None

    def comprobar_clave(self, correo: str, clave: str) -> dict | None:
        """La cuenta si la clave es correcta; None si no (misma respuesta con correo o clave malos)."""
        filas = self._filas("SELECT clave_hash, sal FROM cuentas WHERE correo = ?", (correo.strip().lower(),))
        if not filas:
            _scrypt(clave, b"\0" * 16)   # mismo coste que con cuenta: no delata si el correo existe
            return None
        if not hmac.compare_digest(_scrypt(clave, filas[0]["sal"]), filas[0]["clave_hash"]):
            return None
        return self.cuenta(correo)

    def asegurar_comercial(self, correo: str, nombre: str, clave: str) -> None:
        """Siembra una cuenta comercial (idempotente). Si ya existe, deja nombre, rol y clave como los del entorno."""
        try:
            self.crear_cuenta(correo, nombre, clave, "comercial", creada_por="entorno")
        except CorreoRepetido:
            sal = secrets.token_bytes(16)
            self._ejecutar("UPDATE cuentas SET nombre = ?, rol = 'comercial', clave_hash = ?, sal = ? WHERE correo = ?",
                           (nombre, _scrypt(clave, sal), sal, correo.strip().lower()))

    def registrar_cliente(self, anterior: str, correo: str, nombre: str, clave: str, empresa: str = "",
                          telefono: str = "") -> dict:
        """Alta por registro en una sola transaccion: cuenta de cliente, historial del visitante pasado a
        ella y contacto «registro» a nombre del usuario nuevo. Lanza CorreoRepetido sin tocar nada."""
        correo = correo.strip().lower()
        sal = secrets.token_bytes(16)
        clave_hash = _scrypt(clave, sal)   # lento: fuera del cerrojo para no parar al resto
        with self._cerrojo, self._con:
            try:
                cur = self._con.execute(
                    "INSERT INTO cuentas (correo, nombre, empresa, telefono, rol, clave_hash, sal, creada_por, creada) "
                    "VALUES (?, ?, ?, ?, 'cliente', ?, ?, 'registro', ?)",
                    (correo, nombre, empresa, telefono, clave_hash, sal, _ahora()))
            except sqlite3.IntegrityError:
                raise CorreoRepetido(correo) from None
            nuevo = f"cliente-{cur.lastrowid}"
            for tabla, columna in (("conversaciones", "usuario"), ("avisos", "usuario"),
                                   ("notificaciones", "destino")):
                self._con.execute(f"UPDATE {tabla} SET {columna} = ? WHERE {columna} = ?", (nuevo, anterior))
            self._con.execute(
                "INSERT INTO contactos (nombre, empresa, correo, telefono, motivo, bultos, resumen, usuario, creado) "
                "VALUES (?, ?, ?, ?, 'registro', '[]', 'Alta de cliente nuevo.', ?, ?)",
                (nombre, empresa, correo, telefono, nuevo, _ahora()))
        return self.cuenta(correo)

    def reasignar_usuario(self, antiguo: str, nuevo: str) -> None:
        """Pasa el historial, los avisos y las notificaciones de un usuario a otro (visitante que se registra)."""
        with self._cerrojo, self._con:
            for tabla, columna in (("conversaciones", "usuario"), ("avisos", "usuario"),
                                   ("notificaciones", "destino")):
                self._con.execute(f"UPDATE {tabla} SET {columna} = ? WHERE {columna} = ?", (nuevo, antiguo))

    # --- Contactos --------------------------------------------------------------

    def crear_contacto(self, motivo: str, nombre: str, usuario: str, empresa: str = "", correo: str = "",
                       telefono: str = "", bultos: list[str] | None = None, resumen: str = "") -> int:
        cur = self._ejecutar(
            "INSERT INTO contactos (nombre, empresa, correo, telefono, motivo, bultos, resumen, usuario, creado) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (nombre, empresa, correo, telefono, motivo, json.dumps(bultos or []), resumen, usuario, _ahora()))
        return cur.lastrowid

    def contactos(self, pendientes: bool = False) -> list[dict]:
        filas = self._filas("SELECT * FROM contactos" + (" WHERE atendido = 0" if pendientes else "")
                            + " ORDER BY id DESC")
        return [f | {"bultos": json.loads(f["bultos"]), "atendido": bool(f["atendido"])} for f in filas]

    def marcar_atendido(self, contacto_id: int) -> bool:
        return bool(self._ejecutar("UPDATE contactos SET atendido = 1 WHERE id = ?", (contacto_id,)).rowcount)
