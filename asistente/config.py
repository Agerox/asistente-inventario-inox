"""Configuracion: rutas y variables de entorno. Ningun otro modulo lee os.environ."""

import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")
# La clave y la URL de Claude del .env mandan sobre las del sistema: si la terminal
# ya trae otras (por ejemplo las de api.anthropic.com), no deben pisar las de Azure.
_ENV_PROYECTO = dotenv_values(RAIZ / ".env")

# --- Datos del reto ---------------------------------------------------------------
# Carpeta con los datos reales de Acerinox, la misma estructura en los dos sitios:
#   local:      data/raw/Dataset-acerinox   (descomprimido del zip, fuera de git)
#   Databricks: /Volumes/dat_hack_ac04/raw_sch/raw_vol/uploads/dataset-acerinox
# Dentro: el Excel del inventario y la carpeta "Catálogo de productos Acerinox".
# Vacio en .env = valor por defecto (no la carpeta actual).
DATOS_DIR = Path(os.getenv("DATOS_DIR") or RAIZ / "data" / "raw" / "Dataset-acerinox")
# DATOS_ORIGEN=databricks: al arrancar se descarga la carpeta del reto de Databricks
# (Workspace o volumen) a RUTA_CACHE_DATOS y se lee de ahi; DATOS_DIR no se usa.
# Vacio o "carpeta": se lee DATOS_DIR tal cual.
ORIGEN_DATOS = os.getenv("DATOS_ORIGEN", "carpeta").strip().lower()
DBX_HOST = os.getenv("DATABRICKS_HOST", "")     # sin https://, p. ej. adb-123.azuredatabricks.net
DBX_TOKEN = os.getenv("DATABRICKS_TOKEN", "")
DBX_RUTA_DATOS = os.getenv("DATABRICKS_RUTA_DATOS", "/Workspace/Shared/Dataset-acerinox")
RUTA_CACHE_DATOS = RAIZ / "data" / "cache" / "Dataset-acerinox"
# Indice vectorial del catalogo en el volumen del equipo (no en la carpeta compartida de la organizacion).
DBX_RUTA_VECTORES = os.getenv("DATABRICKS_RUTA_VECTORES",
                              "/Volumes/dat_hack_ac04/raw_sch/raw_vol/uploads/vectores-catalogo")
RUTA_CACHE_VECTORES = RAIZ / "data" / "cache" / "vectores-catalogo"
HOJA_INVENTARIO = os.getenv("HOJA_INVENTARIO", "DATA")
# Los vectores del catalogo se generan una vez y se guardan junto a los datos.
VECTORES_DIR = Path(os.getenv("VECTORES_DIR") or DATOS_DIR / "vectores")
VECTORES_DIR_FIJADO = bool(os.getenv("VECTORES_DIR"))   # si se fija a mano, no se descarga de Databricks

# Forma de un id de bulto en el texto. El ID del Excel es un numero; se cita como
# "B-1234" para que no se confunda con kilos o milimetros. El validador lo usa para
# encontrar los ids que cita el modelo.
PATRON_ID = os.getenv("PATRON_ID", r"\bB-\d{1,7}\b")

# --- LLM --------------------------------------------------------------------------
PROVEEDOR = os.getenv("LLM_PROVIDER", "foundry")
MODELO = os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")
# LLM_PROVIDER=anthropic: API de Anthropic o un endpoint compatible, como Claude en
# Azure (ANTHROPIC_BASE_URL=https://<recurso>.services.ai.azure.com/anthropic).
ANTHROPIC_CLAVE = _ENV_PROYECTO.get("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_URL = _ENV_PROYECTO.get("ANTHROPIC_BASE_URL") or os.getenv("ANTHROPIC_BASE_URL") or None
ESFUERZO = os.getenv("LLM_EFFORT", "medium")  # low | medium | high
MAX_TOKENS = 16000

# Servidor local o cualquier API compatible con OpenAI (LLM_PROVIDER=local)
LOCAL_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:8080/v1")
LOCAL_MODELO = os.getenv("LLM_MODEL", "")      # vacio = el primero que anuncie el servidor
LOCAL_CLAVE = os.getenv("LLM_API_KEY", "")     # los servidores locales no suelen pedirla
LOCAL_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "2048"))
LOCAL_TIMEOUT_S = int(os.getenv("LLM_TIMEOUT_S", "600"))

# Embeddings (Azure OpenAI): vectorizacion del catalogo (fase 2)
AZURE_OPENAI_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "")
AZURE_OPENAI_API_KEY = os.getenv("AZURE_OPENAI_API_KEY", "")
AZURE_OPENAI_API_VERSION = os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21")
AZURE_OPENAI_EMBEDDING_DEPLOYMENT = os.getenv("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-3-large")

# Tope de vueltas del bucle del agente por pregunta (evita bucles infinitos y costes)
MAX_PASOS = 8

# --- Servidor HTTP y PWA (paquete servidor/) ---------------------------------------
# Datos propios de la aplicacion (usuarios, peticiones de oferta, avisos): base aparte,
# el inventario sigue de solo lectura.
RUTA_APP_DB = Path(os.getenv("APP_DB", RAIZ / "data" / "app.db"))
# Comerciales de demo, "correo:clave:Nombre" separados por ";" (la clave no puede llevar ":" ni ";").
# Sustituye a la antigua DEMO_USUARIOS (sin uso desde que no hay usuarios fijos). Vacio = ninguno.
# Al arrancar el servidor se crean (o se actualizan) como cuentas de rol comercial.
def parsear_comerciales(texto: str) -> list[tuple[str, str, str]]:
    """Lista de (correo, clave, nombre) de un texto "correo:clave:Nombre;...". Ignora entradas incompletas."""
    cuentas = []
    for entrada in texto.split(";"):
        partes = [p.strip() for p in entrada.split(":", 2)]
        if len(partes) == 3 and "@" in partes[0] and partes[1] and partes[2]:
            cuentas.append((partes[0].lower(), partes[1], partes[2]))
    return cuentas


# Cuenta comercial de demo del equipo: entra en cualquier portatil sin tocar el .env (vacio = esta cuenta).
# Con "ninguno" no se crea ninguna. Clave debil a proposito para la demo: no publicar el servidor con ella.
CUENTA_DEMO = "comercial@demo:comercial:Comercial Demo"


def comerciales_de_demo(texto: str | None) -> list[tuple[str, str, str]]:
    texto = (texto or "").strip()
    if texto.lower() == "ninguno":
        return []
    return parsear_comerciales(texto or CUENTA_DEMO)


DEMO_COMERCIALES = comerciales_de_demo(os.getenv("DEMO_COMERCIALES"))
SERVIDOR_HOST = os.getenv("SERVIDOR_HOST", "127.0.0.1")
SERVIDOR_PUERTO = int(os.getenv("SERVIDOR_PUERTO", "8000"))
# Perfil de una sesion nueva sin login: visitante | cliente | comercial. "comercial" devuelve el
# comportamiento anterior (un chat comun para todo el equipo) mientras no exista inicio de sesion.
PERFIL_POR_DEFECTO = os.getenv("PERFIL_POR_DEFECTO", "visitante").strip().lower() or "visitante"
# Interruptor del acceso por perfiles: "perfiles" (por defecto) o "libre". En modo libre (pensado para
# la demo) todos entran al chat comun del equipo, sin limite de consultas ni inicio de sesion, y las rutas
# que piden o enseñan datos personales (registro, contactos, alta de clientes) quedan apagadas.
ACCESO = os.getenv("ACCESO", "perfiles").strip().lower() or "perfiles"
# Consultas al modelo por usuario y dia (los saludos no cuentan). Vacio = sin limite; el comercial nunca tiene.
# Vacio = 5 por defecto; 0 = ninguna consulta (no es lo mismo que vacio).
LIMITE_VISITANTE_DIA = int(os.getenv("LIMITE_VISITANTE_DIA", "").strip() or 2)
LIMITE_CLIENTE_DIA = int(os.getenv("LIMITE_CLIENTE_DIA") or 0) or None
# Solo True detras de HTTPS: con True el navegador no envia la cookie por http.
COOKIE_SEGURA = os.getenv("COOKIE_SEGURA", "0") == "1"
