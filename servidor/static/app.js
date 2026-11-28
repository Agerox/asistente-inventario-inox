// PWA del asistente. Un solo chat para todo el equipo, sin inicio de sesion ni roles.
"use strict";

// Ejemplos iguales para todos (la app la usan comerciales y clientes), sobre el
// inventario real: los mismos casos que el guion del pitch.
const EJEMPLOS = [
  ["mensaje", "Del lenguaje coloquial al dato", "Planchas de 2 por 1 en ocho décimas, inox A2, con papel."],
  ["olas", "Barandilla junto al mar", "Es para una barandilla en un paseo marítimo, junto al mar. Chapa brillante de 2 mm."],
  ["tijeras", "Con transformación", "Necesito una bobina de 430 2B de cinco décimas, unas 5 toneladas."],
  ["coche", "Fleje para escapes", "Fabrico tubos de escape y necesito fleje de 0,8 mm. ¿Qué tenéis?"],
  ["prohibido", "Lo que no existe", "¿Tenéis tubo de 316 de 2 pulgadas?"],
];

// Icono de linea del sprite de index.html (#i-<nombre>): mismo trazo y color que el texto.
const ico = (nombre) => `<svg class="ico" aria-hidden="true"><use href="#i-${nombre}"/></svg>`;

const PESTANAS = [["chat", "Chat"], ["avisos", "Demanda sin stock"], ["notificaciones", "Notificaciones"],
                  ["contactos", "Contactos"]];
const SOLO_COMERCIAL = new Set(["contactos"]);
// Ocultas por decision del equipo: sin stock se ofrece que llame un comercial, no un aviso.
// El codigo de avisos y notificaciones se conserva por si se recupera.
const PESTANAS_OCULTAS = new Set(["avisos", "notificaciones", "contactos"]);   // solo queda el chat: sin barra de pestañas
const MOTIVOS = {registro: "Registro", llamada: "Llamada", precio: "Precio"};

const NOMBRES_HERRAMIENTA = {
  buscar_stock: "Buscar stock", ficha_tecnica: "Ficha técnica",
  buscar_catalogo: "Interpretar la petición",
  proponer_transformaciones: "Reglas de transformación",
  alternativas: "Alternativas",
};

const TIPOS_ALTERNATIVA = {espesor_cercano: "espesor cercano", otro_acabado: "otro acabado", otra_medida: "otra medida"};

// Columnas de la tabla del panel: [campo, titulo, decimales]. Solo se pintan las que
// llegan del servidor (el inventario real no tiene almacen, precio ni rotacion).
const COLUMNAS = [
  ["id", "Bulto"], ["grado", "Grado"], ["norma", "Euronorma"], ["formato", "Formato"], ["acabado", "Acabado"],
  ["espesor_mm", "Espesor (mm)", 2], ["ancho_mm", "Ancho (mm)", 1], ["largo_mm", "Largo (mm)", 0],
  ["stock_kg", "Peso (kg)", 0], ["temple", "Temple"],
];

const $ = (s) => document.querySelector(s);

// Pegado abajo: si el usuario está al final de la conversación, lo que crezca después (sello de
// verificación, tarjetas, imágenes) no queda tapado. Si ha subido para leer, no se le mueve.
const MARGEN_ABAJO = 80;
let pegadoAbajo = true;
const listaMensajes = $("#mensajes");
listaMensajes.addEventListener("scroll", () => {
  pegadoAbajo = listaMensajes.scrollHeight - listaMensajes.scrollTop - listaMensajes.clientHeight < MARGEN_ABAJO;
}, {passive: true});
const vigilaAltura = new ResizeObserver(() => {
  if (pegadoAbajo) listaMensajes.scrollTop = listaMensajes.scrollHeight;
});

let perfil = null;
let conversacionActual = null;   // id de la conversacion abierta; null = nueva
let respuestasConversacion = [];  // respuestas pintadas: el panel junta los detalles de toda la conversacion
let ultimaNotificacion = 0;
let sondeo = null;
let preguntando = false;   // mientras responde el modelo no se puede cambiar de sesión

// --- Utilidades -----------------------------------------------------------------

function escapar(t) {
  return String(t ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}

// Markdown minimo y seguro: se escapa todo y luego se reconocen **negrita**, listas y parrafos.
// Tabla Markdown (| a | b |) ya escapada: el modelo las usa a menudo y sin esto
// se veian las barras tal cual, ilegible sobre todo en el movil.
function tablaMarkdown(lineas) {
  const celdas = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
  const cuerpo = lineas.slice(2).map((l) => `<tr>${celdas(l).map((c) => `<td>${c}</td>`).join("")}</tr>`).join("");
  return `<div class="tabla-envoltorio"><table class="tabla"><thead><tr>${celdas(lineas[0]).map((c) => `<th>${c}</th>`).join("")}` +
    `</tr></thead><tbody>${cuerpo}</tbody></table></div>`;
}

function formatear(texto) {
  const bloques = escapar(texto).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").split(/\n{2,}/);
  return bloques.map((b) => {
    const lineas = b.split("\n");
    if (lineas.length >= 2 && lineas.every((l) => /^\s*\|.*\|\s*$/.test(l)) && /^[\s|:-]+$/.test(lineas[1])) {
      return tablaMarkdown(lineas);
    }
    if (lineas.length === 1 && /^#{1,4}\s+/.test(lineas[0])) return `<h4>${lineas[0].replace(/^#{1,4}\s+/, "")}</h4>`;
    // Un bloque puede mezclar texto y lista ("He interpretado lo siguiente:\n- Planchas = chapa"):
    // cada tramo seguido de lineas del mismo tipo se pinta por separado.
    const ITEM = /^\s*([-*•]|\d+\.)\s+/;
    const tramos = [];
    for (const l of lineas) {
      const esItem = ITEM.test(l);
      if (tramos.length && tramos.at(-1).lista === esItem) tramos.at(-1).lineas.push(l);
      else tramos.push({lista: esItem, lineas: [l]});
    }
    return tramos.map((t) => t.lista
      ? "<ul>" + t.lineas.map((l) => `<li>${l.replace(ITEM, "")}</li>`).join("") + "</ul>"
      : `<p>${t.lineas.join("<br>")}</p>`).join("");
  }).join("");
}

// useGrouping "always": en es-ES el navegador no separa los miles de 4 cifras (2400 kg).
const numero = (v, d = 0) => Number(v).toLocaleString("es-ES", {maximumFractionDigits: d, useGrouping: "always"});

function avisar(texto) {
  const caja = $("#aviso-flotante");
  caja.textContent = texto;
  caja.hidden = false;
  clearTimeout(avisar.t);
  avisar.t = setTimeout(() => (caja.hidden = true), 3500);
}

// Texto de error para el usuario con la causa real. FastAPI devuelve los errores de
// validacion (422) como lista; antes se perdian tras un mensaje generico.
function mensajeError(datos, estado) {
  const d = datos?.detail;
  if (typeof d === "string") return d;
  // Errores con datos (402 de limite, 422 de bultos): el texto para la persona va en "mensaje".
  if (d && !Array.isArray(d) && typeof d === "object" && d.mensaje) return String(d.mensaje);
  if (Array.isArray(d) && d.length) {
    // Un servidor arrancado antes de poder adjuntar archivos exige texto y no conoce "adjuntos".
    if (d.some((e) => e.type === "missing" && e.loc?.at(-1) === "pregunta")) {
      return "El servidor es de una versión anterior y no admite adjuntos sin texto: reinícielo (Ctrl+C y .venv/bin/python -m servidor).";
    }
    return d.map((e) => String(e.msg || "").replace(/^Value error, /, "")).filter(Boolean).join(" ") || "Datos no válidos.";
  }
  if (estado === 413) return "El archivo es demasiado grande para enviarlo.";
  if (estado >= 500) return `Error del servidor (${estado}). Consulte la terminal donde está arrancado.`;
  return `No se ha podido completar la operación (error ${estado}).`;
}

// Error con el estado HTTP y el detalle original, para reaccionar al 402 de limite.
function errorApi(mensaje, estado, detalle) {
  const e = new Error(mensaje);
  e.estado = estado;
  e.detalle = detalle;
  return e;
}

async function api(ruta, opciones = {}) {
  const r = await fetch(ruta, {
    credentials: "same-origin",
    headers: opciones.cuerpo ? {"content-type": "application/json"} : {},
    method: opciones.metodo || (opciones.cuerpo ? "POST" : "GET"),
    body: opciones.cuerpo ? JSON.stringify(opciones.cuerpo) : undefined,
  });
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw errorApi(mensajeError(datos, r.status), r.status, datos?.detail);
  return datos;
}

function guardar(clave, valor) { try { localStorage.setItem(clave, valor); } catch (_) {} }
function leer(clave) { try { return localStorage.getItem(clave); } catch (_) { return null; } }

// --- Sesion ---------------------------------------------------------------------

function entrar(p) {
  perfil = p;
  // Nada de la sesión anterior debe quedar a la vista (contactos, clave temporal).
  $("#lista-contactos").replaceChildren();
  $("#alta-cliente form")?.reset();
  limpiarClaveTemporal();
  verTodosContactos = false;
  pintarContador(p.consultas_restantes);
  $("#pantalla-app").hidden = false;
  pintarSesion();
  aplicarLateral();
  pintarPestanas();
  // Sin preguntas de ejemplo en la bienvenida (decision del equipo): pintarEjemplos() se conserva.
  nuevaConversacion(false);
  cargarHistorial();
  ultimaNotificacion = Number(leer(claveNotificacion()) || 0);
  revisarNotificaciones(true);
  clearInterval(sondeo);
  sondeo = setInterval(() => revisarNotificaciones(false), 15000);
}


// Contador de consultas: solo si hay limite (null = sin limite, oculto).
function pintarContador(n) {
  const c = $("#contador-consultas");
  c.replaceChildren();
  c.classList.remove("agotado");
  if (typeof n !== "number") { c.hidden = true; return; }
  c.hidden = false;
  if (n > 0 || perfil?.rol !== "visitante") {
    c.textContent = n === 1 ? "Le queda 1 consulta hoy" : `Le quedan ${n} consultas hoy`;
    return;
  }
  // Agotadas: el registro queda a mano junto a la caja, no solo en la tarjeta del chat (que se pierde al subir).
  c.classList.add("agotado");
  const texto = document.createElement("span");
  texto.textContent = "Ha usado sus consultas gratuitas de hoy.";
  const b = document.createElement("button");
  b.type = "button"; b.className = "primario estrecho"; b.textContent = "Registrarse para seguir";
  b.addEventListener("click", abrirRegistro);
  c.append(texto, b);
}

// Abre la tarjeta de límite con el formulario de registro ya desplegado.
function abrirRegistro() {
  const div = tarjetaLimite("Regístrese gratis para seguir preguntando sin límite.");
  [...div.querySelectorAll(".tarjeta-limite button")].find((x) => x.textContent === "Registrarse")?.click();
}

const esVisitanteOCliente = () => perfil && (perfil.rol === "visitante" || perfil.rol === "cliente");

// Campos de un mini formulario de contacto. Devuelve {form, valores()}.
// Aviso que acompaña a todo formulario que pide datos personales (no al de iniciar sesión).
const AVISO_PRIVACIDAD = "Sus datos solo se usan para que un comercial le atienda en esta consulta. " +
  "Se guardan en el servidor de esta demostración, junto con un resumen de la conversación, y no se ceden a nadie.";

function formularioContacto(campos, textoBoton, alEnviar, {privacidad = false} = {}) {
  const form = document.createElement("form");
  form.className = "form-contacto";
  for (const [nombre, etiqueta, tipo, requerido, extra] of campos) {
    const l = document.createElement("label");
    l.textContent = etiqueta;
    const i = document.createElement("input");
    i.name = nombre; i.type = tipo; i.required = requerido;
    if (extra) Object.assign(i, extra);
    l.append(i);
    form.append(l);
  }
  const error = document.createElement("p");
  error.className = "alerta-caja fallo";
  error.hidden = true;
  const enviar = document.createElement("button");
  enviar.type = "submit";
  enviar.className = "primario";
  enviar.textContent = textoBoton;
  form.append(error, enviar);
  if (privacidad) {
    const aviso = document.createElement("p");
    aviso.className = "nota-privacidad";
    aviso.textContent = AVISO_PRIVACIDAD;
    form.append(aviso);
  }
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    enviar.disabled = true;
    error.hidden = true;
    const valores = Object.fromEntries(new FormData(form).entries());
    try { await alEnviar(valores, form); }
    catch (err) { error.textContent = err.message; error.hidden = false; }
    finally { enviar.disabled = false; }
  });
  return form;
}

const CAMPOS_VISITANTE = [
  ["nombre", "Su nombre", "text", true, {maxLength: 200, autocomplete: "name"}],
  ["telefono", "Teléfono (o correo)", "tel", false, {maxLength: 40, autocomplete: "tel"}],
  ["correo", "Correo (o teléfono)", "email", false, {maxLength: 200, autocomplete: "email"}],
];

function pedirContacto(cuerpo) {
  return api("/api/contacto", {cuerpo: {...cuerpo, conversacion_id: conversacionActual}});
}

// Tarjeta del chat al agotar las consultas: registrarse o pedir que llame un comercial.
function tarjetaLimite(mensaje) {
  // Una sola tarjeta de limite a la vez: se quita la anterior.
  for (const vieja of document.querySelectorAll(".tarjeta-limite")) vieja.closest(".mensaje")?.remove();
  const div = anadir("asistente", `<p>${escapar(mensaje)}</p>`);
  const caja = document.createElement("div");
  caja.className = "tarjeta-limite";
  const opciones = document.createElement("div");
  opciones.className = "opciones-limite";
  const bReg = document.createElement("button");
  bReg.type = "button"; bReg.className = "primario"; bReg.textContent = "Registrarse";
  const bLlamada = document.createElement("button");
  bLlamada.type = "button"; bLlamada.className = "secundario"; bLlamada.textContent = "Que me llame un comercial";
  // El cliente ya tiene cuenta: solo puede pedir la llamada (el servidor usa sus datos).
  if (perfil?.rol === "cliente") opciones.append(bLlamada); else opciones.append(bReg, bLlamada);
  const zona = document.createElement("div");
  caja.append(opciones, zona);
  div.append(caja);

  const abrir = (form) => { zona.replaceChildren(form); form.querySelector("input")?.focus(); };
  bReg.addEventListener("click", () => abrir(formularioContacto([
    ["nombre", "Su nombre", "text", true, {maxLength: 200, autocomplete: "name"}],
    ["empresa", "Empresa (opcional)", "text", false, {maxLength: 200, autocomplete: "organization"}],
    ["correo", "Correo", "email", true, {maxLength: 200, autocomplete: "email"}],
    ["telefono", "Teléfono (opcional)", "tel", false, {maxLength: 40, autocomplete: "tel"}],
    ["clave", "Clave (mínimo 8 caracteres)", "password", true, {minLength: 8, maxLength: 200, autocomplete: "new-password"}],
  ], "Crear mi cuenta", async (v) => {
    const nuevo = await api("/api/registro", {cuerpo: v});
    perfil = nuevo;
    pintarContador(nuevo.consultas_restantes);
    pintarSesion();
    caja.remove();
    cargarHistorial();
    revisarNotificaciones(true);
    anadir("asistente", `<p>Bienvenido, ${escapar(v.nombre)}. Su cuenta está creada y ya puede seguir preguntando.</p>`);
  }, {privacidad: true})));
  const confirmarLlamada = () => {
    zona.replaceChildren();
    opciones.hidden = true;
    zona.innerHTML = '<p class="alerta-caja ok">Un comercial le llamará.</p>';
  };
  if (perfil?.rol === "cliente") bLlamada.addEventListener("click", async () => {
    bLlamada.disabled = true;
    try { await pedirContacto({motivo: "llamada"}); confirmarLlamada(); }
    catch (err) { bLlamada.disabled = false; avisar(err.message); }
  });
  else bLlamada.addEventListener("click", () => abrir(formularioContacto(CAMPOS_VISITANTE, "Solicitar llamada", async (v) => {
    await pedirContacto({motivo: "llamada", nombre: v.nombre, telefono: v.telefono || "", correo: v.correo || ""});
    confirmarLlamada();
  }, {privacidad: true})));
  return div;
}

// --- Sesion: iniciar y cerrar -----------------------------------------------------

// Zona de la barra superior: "Iniciar sesion" (visitante) o nombre + "Cerrar sesion".
function pintarSesion() {
  const zona = $("#zona-sesion");
  zona.replaceChildren();
  $("#panel-login").hidden = true;
  if (perfil?.acceso === "libre") {
    // Modo libre (demo): chat comun sin cuentas; no hay sesion que iniciar ni cerrar.
  } else if (!perfil || perfil.rol === "visitante") {
    const b = document.createElement("button");
    b.type = "button"; b.className = "secundario"; b.textContent = "Iniciar sesión";
    b.id = "btn-iniciar-sesion";
    b.setAttribute("aria-expanded", "false");
    b.addEventListener("click", () => abrirLogin($("#panel-login").hidden));
    zona.append(b);
  } else if (perfil) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = perfil.nombre || perfil.correo || "Sesión iniciada";
    const b = document.createElement("button");
    b.type = "button"; b.className = "secundario"; b.textContent = "Cerrar sesión";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { entrar(await api("/api/salir", {metodo: "POST"})); }
      catch (err) { b.disabled = false; avisar(err.message); }
    });
    zona.append(chip, b);
  }
  bloquearSesion();
}

function bloquearSesion() {
  for (const b of document.querySelectorAll("#zona-sesion button")) b.disabled = preguntando;
}

// Panel pequeño anclado al boton (como el de ayuda): no empuja la pagina hacia abajo.
function abrirLogin(abrir) {
  const panel = $("#panel-login");
  panel.hidden = !abrir;
  $("#btn-iniciar-sesion")?.setAttribute("aria-expanded", String(abrir));
  if (abrir) panel.querySelector("input")?.focus();
}

document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#panel-login").hidden) abrirLogin(false); });
document.addEventListener("click", (e) => {
  if (!$("#panel-login").hidden && !e.target.closest("#panel-login, #btn-iniciar-sesion")) abrirLogin(false);
});

function prepararLogin() {
  const panel = $("#panel-login");
  const cabecera = document.createElement("div");
  cabecera.className = "ayuda-cabecera";
  cabecera.innerHTML = `<h2>Iniciar sesión</h2><button type="button" class="icono" aria-label="Cerrar">${ico("cerrar")}</button>`;
  cabecera.querySelector("button").addEventListener("click", () => abrirLogin(false));
  panel.replaceChildren(cabecera, formularioContacto([
    ["correo", "Correo", "email", true, {maxLength: 200, autocomplete: "email"}],
    ["clave", "Clave", "password", true, {maxLength: 200, autocomplete: "current-password"}],
  ], "Entrar", async (v, form) => {
    const nuevo = await api("/api/entrar", {cuerpo: {correo: v.correo, clave: v.clave}});
    form.reset();
    entrar(nuevo);   // refresca contador, pestañas, historial y notificaciones; chat limpio
  }));
}

// --- Contactos y alta de clientes (solo comercial) ---------------------------------

let verTodosContactos = false;

function limpiarClaveTemporal() {
  const c = $("#clave-temporal");
  if (c) { c.hidden = true; c.replaceChildren(); }
}

// Tarjeta de contacto: quién es, cómo localizarle, qué buscaba y si ya se le atendió.
function filaContacto(c) {
  const motivo = MOTIVOS[c.motivo] ? c.motivo : "otro";
  const nombre = c.nombre || "Sin nombre";
  const div = document.createElement("article");
  div.className = `fila contacto${c.atendido ? " atendido" : ""}`;
  div.innerHTML = `
    <header class="contacto-cab">
      <span class="avatar" aria-hidden="true">${escapar(nombre.trim().charAt(0).toUpperCase() || "?")}</span>
      <div class="contacto-quien">
        <b>${escapar(nombre)}</b>
        ${c.empresa ? `<span class="tenue">${escapar(c.empresa)}</span>` : ""}
      </div>
      <span class="chip motivo motivo-${motivo}">${escapar(MOTIVOS[c.motivo] || c.motivo || "Contacto")}</span>
    </header>`;

  const medios = document.createElement("div");
  medios.className = "contacto-medios";
  if (c.correo) {
    const a = document.createElement("a");
    a.href = `mailto:${encodeURIComponent(c.correo)}`;
    a.innerHTML = `${ico("correo")} ${escapar(c.correo)}`;
    medios.append(a);
  }
  if (c.telefono) {
    const a = document.createElement("a");
    a.href = `tel:${String(c.telefono).replace(/[^\d+]/g, "")}`;
    a.innerHTML = `${ico("telefono")} ${escapar(c.telefono)}`;
    medios.append(a);
  }
  if (medios.childNodes.length) div.append(medios);

  if (c.bultos?.length) {
    const b = document.createElement("div");
    b.className = "contacto-bultos";
    b.innerHTML = c.bultos.map((id) => `<span class="chip">${escapar(id)}</span>`).join("");
    div.append(b);
  }
  if (c.resumen) {
    const q = document.createElement("blockquote");
    q.className = "contacto-resumen";
    q.textContent = c.resumen;
    div.append(q);
  }

  const pie = document.createElement("footer");
  pie.className = "contacto-pie";
  const estado = document.createElement("span");
  estado.className = `estado ${c.atendido ? "ok" : "pendiente"}`;
  estado.innerHTML = c.atendido
    ? `${ico("check")} Atendido ${escapar(fecha(c.atendido))}`
    : `<span class="punto" aria-hidden="true"></span> Pendiente · ${escapar(fecha(c.creado))}`;
  pie.append(estado);
  if (!c.atendido) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "primario estrecho"; b.textContent = "Marcar atendido";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await api(`/api/contactos/${encodeURIComponent(c.id)}/atendido`, {metodo: "POST"}); cargarContactos(); }
      catch (err) { b.disabled = false; avisar(err.message); }
    });
    pie.append(b);
  }
  div.append(pie);
  return div;
}

async function cargarContactos() {
  const lista = $("#lista-contactos");
  $("#btn-ver-todos").textContent = verTodosContactos ? "Ver solo pendientes" : "Ver todos";
  const quien = perfil;
  try {
    const contactos = await api(`/api/contactos?pendientes=${verTodosContactos ? "false" : "true"}`);
    if (perfil !== quien) return;
    lista.replaceChildren(...(contactos.length ? contactos.map(filaContacto) : [Object.assign(
      document.createElement("p"), {className: "tenue", textContent: verTodosContactos ? "No hay contactos." : "No hay contactos pendientes."})]));
  } catch (err) { lista.replaceChildren(Object.assign(document.createElement("p"), {className: "error", textContent: err.message})); }
}

$("#btn-ver-todos").addEventListener("click", () => { verTodosContactos = !verTodosContactos; cargarContactos(); });

function mostrarClaveTemporal(clave, nombre) {
  const caja = $("#clave-temporal");
  caja.replaceChildren();
  const aviso = document.createElement("p");
  aviso.textContent = `Cuenta creada para ${nombre}. Cópiela ahora: no se volverá a mostrar.`;
  const codigo = document.createElement("code");
  codigo.textContent = clave;
  const b = document.createElement("button");
  b.type = "button"; b.className = "secundario"; b.textContent = "Copiar";
  b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(clave); b.textContent = "Copiada"; }
    catch (_) { avisar("No se ha podido copiar: selecciónela a mano."); }
  });
  caja.append(aviso, codigo, b);
  caja.hidden = false;
}

function prepararAltaCliente() {
  if (!$("#alta-cliente")) return;   // el formulario de alta esta oculto en la interfaz
  $("#alta-cliente").append(formularioContacto([
    ["nombre", "Nombre", "text", true, {maxLength: 200}],
    ["empresa", "Empresa (opcional)", "text", false, {maxLength: 200}],
    ["correo", "Correo", "email", true, {maxLength: 200}],
    ["telefono", "Teléfono (opcional)", "tel", false, {maxLength: 40}],
  ], "Dar de alta", async (v, form) => {
    const cuerpo = {nombre: v.nombre, correo: v.correo};
    if (v.empresa) cuerpo.empresa = v.empresa;
    if (v.telefono) cuerpo.telefono = v.telefono;
    limpiarClaveTemporal();
    const r = await api("/api/clientes", {cuerpo});
    form.reset();
    mostrarClaveTemporal(r.clave_temporal, v.nombre);
  }, {privacidad: true}));
}

prepararLogin();
pintarSesion();   // el botón de entrar existe aunque /api/yo aún no haya respondido
prepararAltaCliente();

// --- Pestanas -------------------------------------------------------------------

function pintarPestanas() {
  const nav = $("#pestanas");
  nav.innerHTML = "";
  for (const [id, nombre] of PESTANAS) {
    if (PESTANAS_OCULTAS.has(id)) continue;
    if (SOLO_COMERCIAL.has(id) && perfil?.rol !== "comercial") continue;
    if (id === "contactos" && perfil?.acceso === "libre") continue;   // modo libre: sin contactos
    const b = document.createElement("button");
    // «Demanda sin stock» es lenguaje interno: el visitante y el cliente ven solo sus propios avisos.
    b.textContent = id === "avisos" && perfil?.rol !== "comercial" ? "Mis avisos" : nombre;
    b.dataset.vista = id;
    // Las notificaciones nuevas se cuentan en su pestaña (ya no hay campana en la cabecera).
    if (id === "notificaciones") b.insertAdjacentHTML("beforeend", ' <span id="contador" class="contador" hidden>0</span>');
    b.setAttribute("role", "tab");
    b.addEventListener("click", () => abrirVista(id));
    nav.append(b);
  }
  // Con una sola pestaña (visitante y cliente: solo el chat) la barra no aporta nada.
  nav.hidden = nav.children.length < 2;
  abrirVista("chat");
}

function abrirVista(id) {
  for (const b of document.querySelectorAll("#pestanas button")) b.setAttribute("aria-selected", b.dataset.vista === id);
  for (const v of document.querySelectorAll(".vista")) v.hidden = v.id !== `vista-${id}`;
  if (id !== "contactos") limpiarClaveTemporal();
  if (id === "avisos") cargarAvisos();
  if (id === "contactos") cargarContactos();
  if (id === "notificaciones") { $("#contador").hidden = true; pedirPermisoNotificaciones(); cargarNotificaciones(); }
}

// --- Chat -----------------------------------------------------------------------

// Los ejemplos son tarjetas en la pantalla de bienvenida: titulo y el principio de la consulta.
function pintarEjemplos() {
  const caja = $("#ejemplos");
  caja.innerHTML = "";
  for (const [icono, titulo, texto] of EJEMPLOS) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ejemplo";
    b.title = texto;
    b.innerHTML = `<i aria-hidden="true">${ico(icono)}</i><b>${escapar(titulo)}</b><span>${escapar(texto.split("\n")[0])}</span>`;
    b.addEventListener("click", () => { cerrarHistorial(); preguntar(texto); });
    caja.append(b);
  }
}

// --- Historial de conversaciones ------------------------------------------------
// El servidor guarda cada conversacion; aqui solo se lista, se abre y se borra.

function mostrarChatVacio(vacio) {
  $("#chat-vacio").hidden = !vacio;
  $("#mensajes").hidden = vacio;
}

function marcarActual() {
  for (const fila of document.querySelectorAll(".conversacion")) {
    fila.setAttribute("aria-current", Number(fila.dataset.id) === conversacionActual);
  }
}

async function nuevaConversacion(avisarServidor = true) {
  pararVoz();
  conversacionActual = null;
  respuestasConversacion = [];
  cerrarCajon();
  vigilaAltura.disconnect();
  $("#mensajes").innerHTML = "";
  $("#titulo-conversacion").textContent = "Nueva conversación";
  mostrarChatVacio(true);
  marcarActual();
  cerrarHistorial();
  if (avisarServidor) await api("/api/conversacion/nueva", {metodo: "POST"}).catch(() => {});
  $("#pregunta").focus();
}

function grupoFecha(iso) {
  const dias = Math.floor((Date.now() - new Date(iso)) / 86400000);
  if (dias < 1) return "Hoy";
  if (dias < 2) return "Ayer";
  if (dias < 7) return "Últimos 7 días";
  if (dias < 30) return "Últimos 30 días";
  return "Anteriores";
}

async function cargarHistorial() {
  const lista = $("#lista-conversaciones");
  const quien = perfil;
  let conversaciones;
  try { conversaciones = await api("/api/conversaciones"); }
  catch (err) { lista.innerHTML = `<p class="error pequeno">${escapar(err.message)}</p>`; return; }
  if (perfil !== quien) return;
  lista.innerHTML = conversaciones.length ? "" : '<p class="tenue pequeno">Sus conversaciones aparecerán aquí.</p>';
  let grupo = null;
  for (const c of conversaciones) {
    const g = grupoFecha(c.actualizada);
    if (g !== grupo) {
      grupo = g;
      const cab = document.createElement("div");
      cab.className = "grupo-fecha";
      cab.textContent = g;
      lista.append(cab);
    }
    lista.append(filaConversacion(c));
  }
  marcarActual();
}

function filaConversacion(c) {
  const fila = document.createElement("div");
  fila.className = "conversacion";
  fila.dataset.id = c.id;
  const abrir = document.createElement("button");
  abrir.type = "button";
  abrir.className = "abrir";
  abrir.textContent = c.titulo;
  abrir.title = c.titulo;
  abrir.addEventListener("click", () => abrirConversacion(c.id));
  // Borrar pide un segundo toque en vez de un dialogo del navegador.
  const borrar = document.createElement("button");
  borrar.type = "button";
  borrar.className = "borrar";
  borrar.innerHTML = ico("cerrar");
  borrar.setAttribute("aria-label", `Borrar «${c.titulo}»`);
  borrar.addEventListener("click", async () => {
    if (!borrar.classList.contains("confirmar")) {
      borrar.classList.add("confirmar");
      borrar.textContent = "¿Borrar?";
      setTimeout(() => { borrar.classList.remove("confirmar"); borrar.innerHTML = ico("cerrar"); }, 3000);
      return;
    }
    try {
      await api(`/api/conversaciones/${c.id}`, {metodo: "DELETE"});
      if (conversacionActual === c.id) nuevaConversacion(false);
      cargarHistorial();
    } catch (err) { avisar(err.message); }
  });
  fila.append(abrir, borrar);
  return fila;
}

async function abrirConversacion(id) {
  cerrarHistorial();
  pararVoz();
  if ($("#btn-enviar").disabled) { avisar("Espere a que termine la respuesta anterior."); return; }
  try {
    const c = await api(`/api/conversaciones/${id}`);
    conversacionActual = c.id;
    $("#titulo-conversacion").textContent = c.titulo;
    vigilaAltura.disconnect();
    $("#mensajes").innerHTML = "";
    respuestasConversacion = [];
    cerrarCajon();
    for (const t of c.turnos) {
      anadir("usuario", escapar(t.pregunta));
      pintarRespuesta(t.respuesta);
    }
    mostrarChatVacio(!c.turnos.length);
    marcarActual();
  } catch (err) {
    avisar(err.message);
    cargarHistorial();
  }
}

function abrirHistorial() {
  $("#historial").classList.add("abierto");
  $("#velo").hidden = false;
  $("#btn-historial").setAttribute("aria-expanded", "true");
}

function cerrarHistorial() {
  $("#historial").classList.remove("abierto");
  $("#velo").hidden = true;
  $("#btn-historial").setAttribute("aria-expanded", "false");
}

$("#btn-nueva").addEventListener("click", () => nuevaConversacion());
// En escritorio la barra lateral se pliega y despliega (como la de Claude) y se
// recuerda; en el movil es un panel que se abre por encima.
const esMovil = () => window.matchMedia("(max-width: 760px)").matches;

function aplicarLateral() {
  const plegada = leer("lateral-plegada") === "1";
  $("#vista-chat").classList.toggle("plegada", plegada);
  $("#btn-historial").setAttribute("aria-expanded", String(esMovil() ? false : !plegada));
}

$("#btn-historial").addEventListener("click", () => {
  if (esMovil()) { abrirHistorial(); return; }
  guardar("lateral-plegada", leer("lateral-plegada") === "1" ? "0" : "1");
  aplicarLateral();
});
$("#btn-nueva-mini").addEventListener("click", () => nuevaConversacion());
$("#velo").addEventListener("click", cerrarHistorial);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { cerrarHistorial(); cerrarCajon(); } });

// Cada mensaje es una fila con avatar y contenido (como st.chat_message).
// Devuelve el contenido, que es donde se van añadiendo sello, productos y botones.
const AVATARES = {usuario: "👤", asistente: '<img src="/iconos/logo-redondo.svg" alt="">'};

function anadir(clase, html) {
  const tipo = clase.startsWith("usuario") ? "usuario" : "asistente";
  const fila = document.createElement("div");
  fila.className = `mensaje ${clase === "error" ? "asistente" : clase}`;
  fila.innerHTML = `<div class="avatar" aria-hidden="true">${AVATARES[tipo]}</div><div class="contenido"></div>`;
  const contenido = fila.lastElementChild;
  contenido.innerHTML = clase === "error" ? `<p class="alerta-caja fallo">${html}</p>` : html;
  $("#mensajes").append(fila);
  pegadoAbajo = true;          // un mensaje nuevo siempre se enseña entero
  vigilaAltura.observe(fila);
  fila.scrollIntoView({behavior: "smooth", block: "end"});
  return contenido;
}

async function preguntar(texto, {porVoz = false, adjuntos = []} = {}) {
  texto = texto.trim();
  if (!texto && !adjuntos.length) return;
  // El permiso de notificaciones solo se puede pedir tras un clic: se pide al preguntar.
  pedirPermisoNotificaciones();
  const boton = $("#btn-enviar");
  const quien = perfil;
  boton.disabled = true;
  preguntando = true;
  bloquearSesion();
  mostrarChatVacio(false);
  anadir("usuario", htmlAdjuntos(adjuntos) + escapar(texto));
  const pensando = anadir("asistente pensando", '<ol class="pasos-vivo" aria-live="polite"></ol>');
  const progreso = new Progreso(pensando.querySelector(".pasos-vivo"));
  progreso.empezar(adjuntos.length ? "Leyendo el adjunto" : "Entendiendo la consulta");
  try {
    const cuerpo = {pregunta: texto, conversacion: conversacionActual,
                    adjuntos: adjuntos.map(({nombre, media_type, datos}) => ({nombre, media_type, datos}))};
    const r = await preguntarEnVivo(cuerpo, (e) => progreso.evento(e));
    pensando.parentElement.remove();
    if (perfil !== quien) return;
    if ("consultas_restantes" in r) pintarContador(r.consultas_restantes);
    const div = pintarRespuesta(r);
    // Si se pregunto hablando, se contesta hablando (manos libres en el almacen),
    // pero solo el resumen: las tablas y las listas largas se leen en pantalla.
    if (porVoz) hablar(resumenHablado(r), div.querySelector(".leer"), "Leyendo el resumen");
    avisarRespuesta(texto, r);
    conversacionActual = r.conversacion;
    cargarHistorial().then(() => {
      const fila = document.querySelector(`.conversacion[data-id="${r.conversacion}"] .abrir`);
      if (fila) $("#titulo-conversacion").textContent = fila.textContent;
    });
  } catch (err) {
    pensando.parentElement.remove();
    if (err.estado === 402 && err.detalle?.motivo === "limite") {
      pintarContador(0);
      if (!$("#pregunta").value.trim()) $("#pregunta").value = texto;   // no perder lo escrito
      tarjetaLimite(err.message);
    } else {
      anadir("error", escapar(err.message));
      avisarFallo(texto);
    }
  } finally {
    boton.disabled = false;
    preguntando = false;
    bloquearSesion();
  }
}

// Lee la respuesta en vivo (una linea JSON por evento) y devuelve la respuesta final.
async function preguntarEnVivo(cuerpo, alPaso) {
  const r = await fetch("/api/preguntar/vivo", {
    method: "POST", credentials: "same-origin",
    headers: {"content-type": "application/json"}, body: JSON.stringify(cuerpo),
  });
  if (!r.ok || !r.body) {
    const datos = await r.json().catch(() => ({}));
    throw errorApi(mensajeError(datos, r.status), r.status, datos?.detail);
  }
  const lector = r.body.pipeThrough(new TextDecoderStream()).getReader();
  let resto = "";
  for (;;) {
    const {value, done} = await lector.read();
    if (done) break;
    resto += value;
    const lineas = resto.split("\n");
    resto = lineas.pop();
    for (const linea of lineas) {
      if (!linea.trim()) continue;
      const e = JSON.parse(linea);
      if (e.tipo === "paso") alPaso(e);
      else if (e.tipo === "respuesta") return e.datos;
      else if (e.tipo === "error") {
        throw errorApi(mensajeError({detail: e.detalle}, e.estado || 0), e.estado, e.detalle);
      }
    }
  }
  throw new Error("Se ha cortado la conexión. Vuelva a intentarlo.");
}

// --- Pasos en vivo ----------------------------------------------------------------
// Cada evento del agente se convierte en una linea: lo que esta haciendo de verdad.
// Iguales para todos los roles: solo dicen que se busca y cuantos resultados salen.

function describirBusqueda(a) {
  const partes = [a.grado, a.formato, a.acabado];
  if (a.espesor_min != null && a.espesor_min === a.espesor_max) partes.push(`${numero(a.espesor_min, 2)} mm`);
  else if (a.espesor_min != null || a.espesor_max != null) {
    partes.push(`${a.espesor_min != null ? numero(a.espesor_min, 2) : "…"}–${a.espesor_max != null ? numero(a.espesor_max, 2) : "…"} mm`);
  }
  return partes.filter(Boolean).join(" ");
}

const TEXTOS_HERRAMIENTA = {
  buscar_stock: (a) => `Buscando ${describirBusqueda(a) || "en el inventario"}`,
  alternativas: (a) => `Buscando alternativas${a.producto_id ? " a " + a.producto_id : ""}`,
  ficha_tecnica: (a) => `Consultando la ficha técnica${a.grado ? " del " + a.grado : ""}`,
  buscar_catalogo: (a) => `Interpretando «${String(a.consulta || "la petición").slice(0, 60)}»`,
  proponer_transformaciones: () => "Buscando transformaciones posibles (corte o laminación)",
};

class Progreso {
  constructor(lista) { this.lista = lista; this.actual = null; this.corrigiendo = false; this.provisional = false; }

  empezar(texto) {
    // Un paso provisional ("Analizando los resultados") se sustituye por el siguiente
    // en vez de quedarse en la lista: asi no se repite entre busqueda y busqueda.
    if (this.provisional) { this.actual.remove(); this.actual = null; this.provisional = false; }
    this.terminar();
    const li = document.createElement("li");
    li.className = "en-curso";
    li.innerHTML = `<span class="marca-paso" aria-hidden="true"></span><span class="texto-paso"></span>`;
    li.querySelector(".texto-paso").textContent = texto + "…";
    this.lista.append(li);
    this.actual = li;
    li.scrollIntoView({behavior: "smooth", block: "end"});
  }

  terminar(detalle, tipo = "hecho") {
    if (!this.actual) return;
    const t = this.actual.querySelector(".texto-paso");
    t.textContent = t.textContent.replace(/…$/, "") + (detalle ? ` · ${detalle}` : "");
    this.actual.className = tipo;
    this.actual = null;
  }

  evento(e) {
    if (e.paso === "modelo") {
      // La primera vuelta ya esta pintada ("Entendiendo la consulta").
      if (e.vuelta > 1) {
        this.empezar(this.corrigiendo ? "Corrigiendo la respuesta" : "Analizando los resultados");
        this.provisional = !this.corrigiendo;
      }
      this.corrigiendo = false;
    } else if (e.paso === "herramienta") {
      this.empezar((TEXTOS_HERRAMIENTA[e.herramienta] || (() => "Consultando el inventario"))(e.argumentos || {}));
    } else if (e.paso === "resultado") {
      if (e.error) this.terminar("filtro no válido, se corrige", "aviso");
      else if (e.herramienta === "buscar_stock") this.terminar(e.productos ? `${e.productos} con stock` : "sin stock");
      else if (e.herramienta === "alternativas") this.terminar(e.productos ? `${e.productos} encontradas` : "ninguna");
      else if (e.herramienta === "buscar_catalogo") this.terminar(e.productos ? `${e.productos} coincidencias en el diccionario y las fichas` : "");
      else if (e.herramienta === "proponer_transformaciones") this.terminar(e.productos ? `${e.productos} posibles` : "ninguna");
      else this.terminar();
    } else if (e.paso === "verificando") {
      // Si el modelo ha escrito la respuesta, el paso provisional pasa a ser "Redactando".
      if (this.provisional) {
        this.actual.querySelector(".texto-paso").textContent = "Redactando la respuesta…";
        this.provisional = false;
      }
      this.empezar(e.citados
        ? `Comprobando ${e.citados === 1 ? "1 producto" : e.citados + " productos"} contra el inventario`
        : "Comprobando la respuesta");
    } else if (e.paso === "rechazo") {
      this.terminar(`${e.ids === 1 ? "1 producto rechazado" : e.ids + " productos rechazados"}`, "aviso");
      this.corrigiendo = true;
    }
  }
}

function pintarRespuesta(r) {
  respuestasConversacion.push(r);
  const div = anadir("asistente", `<div class="texto">${formatear(r.texto)}</div>`);
  const pie = document.createElement("div");
  pie.className = "pie-respuesta";
  pie.append(etiquetaResumen(r));
  if ("speechSynthesis" in window) {
    const leer = document.createElement("button");
    leer.type = "button";
    leer.className = "leer";
    leer.innerHTML = `${ico("altavoz")} Escuchar`;
    leer.setAttribute("aria-pressed", "false");
    leer.addEventListener("click", () => hablar(textoHablado(r.texto), leer, "Leyendo la respuesta"));
    pie.append(leer);
  }

  if (r.productos.length) {
    const lista = document.createElement("div");
    lista.className = "productos";
    const transformaciones = transformacionesPorBulto(r);
    for (const p of r.productos) lista.append(tarjetaProducto(p, transformaciones.get(p.id)));
    div.append(lista);
  }

  // Sin stock: en vez de un aviso de reposicion, que le llame un comercial (decision del equipo).
  // El servidor adjunta el resumen de la conversacion, asi el comercial sabe que buscaba.
  // El comercial no se pide contacto a si mismo (el servidor responde 403) y en modo libre no hay ruta.
  if (r.sin_stock.length && esVisitanteOCliente() && perfil?.acceso !== "libre") {
    const caja = document.createElement("div");
    caja.className = "sin-stock";
    const que = [...new Set(r.sin_stock.map((s) => s.descripcion))].join(", ");
    caja.innerHTML = `<p class="tenue pequeno">Ahora no hay stock de ${escapar(que)}.</p>`;
    const b = document.createElement("button");
    b.type = "button"; b.className = "secundario"; b.textContent = "Que me llame un comercial";
    const hecho = () => { caja.innerHTML = '<p class="alerta-caja ok">Un comercial le llamará.</p>'; };
    b.addEventListener("click", async () => {
      if (perfil.rol === "cliente") {
        // El servidor usa los datos de su cuenta: no hace falta preguntar nada.
        b.disabled = true;
        try { await pedirContacto({motivo: "llamada"}); hecho(); }
        catch (err) { b.disabled = false; avisar(err.message); }
        return;
      }
      abrirContacto(div, {
        titulo: "Que le llame un comercial", textoBoton: "Solicitar llamada", confirmacion: "Un comercial le llamará.",
        enviar: (v) => pedirContacto({motivo: "llamada", nombre: v.nombre, telefono: v.telefono || "", correo: v.correo || ""}),
        alConfirmar: () => caja.remove(),
      });
    });
    caja.append(b);
    div.append(caja);
  }

  // El detalle solo llega del servidor si el rol puede verlo; va detras de un boton
  // para que la respuesta ocupe la pantalla.
  // Sin consultas ni rechazos (un saludo) no hay nada que enseñar.
  if (perfil?.ve_razonamiento !== false && r.razonamiento && (r.razonamiento.traza.length || r.razonamiento.rechazados.length)) {
    const ver = document.createElement("button");
    ver.type = "button";
    ver.className = "ver-detalle";
    ver.innerHTML = `Ver cómo se ha llegado ${ico("flecha")}`;
    ver.addEventListener("click", () => abrirCajon(r));
    pie.append(ver);
  }
  div.append(pie);
  return div;
}

// "✓ Verificado · 3 productos · 11,6 s": lo esencial del detalle en una linea.
function etiquetaResumen(r) {
  const e = document.createElement("span");
  e.className = `sello ${r.verificada ? "ok" : "alerta"}`;
  const partes = [r.verificada ? "Verificado" : "Sustituida por datos del inventario"];
  if (r.productos.length) partes.push(r.productos.length === 1 ? "1 producto" : `${r.productos.length} productos`);
  if (r.razonamiento?.ms) partes.push(`${numero(r.razonamiento.ms / 1000, 1)} s`);
  e.innerHTML = `${ico(r.verificada ? "check" : "aviso")} ${escapar(partes.join(" · "))}`;
  e.title = r.verificada
    ? "Todos los productos citados existen en el inventario y los devolvió una búsqueda."
    : "El texto del modelo no pasó la comprobación y se ha sustituido por los datos del inventario.";
  return e;
}

const FORMATOS = {chapa: "Chapa", bobina: "Bobina", tubo: "Tubo", barra: "Barra", fleje: "Fleje", perfil: "Perfil"};

// Transformacion propuesta para cada bulto citado, leida del razonamiento (proponer_transformaciones).
// El razonamiento solo llega a los roles que pueden verlo: sin el, las tarjetas salen como siempre.
function transformacionesPorBulto(r) {
  const mapa = new Map();
  for (const paso of r.razonamiento?.traza || []) {
    if (paso.herramienta !== "proponer_transformaciones" || paso.error) continue;
    const res = paso.resultado || {};
    for (const [lista, firme] of [[res.propuestas, true], [res.pendientes_de_confirmar, false]]) {
      for (const t of lista || []) {
        if (t.ruta !== "exacto" && !mapa.has(t.id)) mapa.set(t.id, {...t, firme});
      }
    }
  }
  return mapa;
}

const NOMBRES_RUTA = {corte: "Corte", laminacion: "Laminación", "laminacion+corte": "Laminación y corte",
                      sustitucion: "Sustitución de dimensiones"};

// "Laminación · 1,2 → 0,5 mm" / "Corte · 1.533 → 1.000 mm": de que bulto se parte y que se obtiene.
function lineaTransformacion(t) {
  const o = t.bulto || {}, d = t.resultado || {};
  const medidas = (x) => `${numero(x.ancho_mm)}${x.largo_mm ? " × " + numero(x.largo_mm) : ""}`;
  const cambios = [];
  if (o.espesor_mm && d.espesor_mm && o.espesor_mm !== d.espesor_mm) {
    cambios.push(`${numero(o.espesor_mm, 2)} → ${numero(d.espesor_mm, 2)} mm`);
  }
  if (d.ancho_mm && (o.ancho_mm !== d.ancho_mm || (d.largo_mm && o.largo_mm !== d.largo_mm))) {
    cambios.push(`${medidas(o)} → ${medidas(d)} mm`);
  }
  const extra = [];
  if (t.merma > 0) extra.push(`sobra ${numero(t.merma * 100)} %`);
  if (!t.firme) extra.push("pendiente de confirmar");
  return `
    <div class="transformacion${t.firme ? "" : " pendiente"}">
      <span class="ruta">${escapar(NOMBRES_RUTA[t.ruta] || t.ruta)}</span>
      ${cambios.length ? `<span class="cambio">${escapar(cambios.join(" · "))}</span>` : ""}
      ${extra.length ? `<span class="extra">${escapar(extra.join(" · "))}</span>` : ""}
    </div>`;
}

function tarjetaProducto(p, transformacion) {
  const t = document.createElement("div");
  const conStock = Number(p.stock_kg) > 0;
  t.className = `producto${conStock ? "" : " agotado"}${transformacion ? " transformado" : ""}`;
  let medidas = `${numero(p.espesor_mm, 2)} × ${numero(p.ancho_mm)}${p.largo_mm ? " × " + numero(p.largo_mm) : ""} mm`;
  if (p.norma) medidas += ` · ${p.norma}`;
  const chips = [];
  if (p.temple) chips.push(`temple ${p.temple}`);
  if (p.papel) chips.push("con papel");
  t.innerHTML = `
    <div class="producto-cab">
      <span class="grado">${escapar(p.grado)}</span>
      <span class="tipo">${escapar(FORMATOS[p.formato] || p.formato)}${p.acabado ? " · " + escapar(p.acabado) : ""}</span>
      <span class="id">${escapar(p.id)}</span>
    </div>
    <div class="medidas">${escapar(medidas)}</div>
    ${transformacion ? lineaTransformacion(transformacion) : ""}
    <div class="stock-linea">
      <span class="punto" aria-hidden="true"></span>
      <b>${conStock ? numero(p.stock_kg) + " kg" : "Sin stock"}</b>
      <span class="tenue pequeno">peso del bulto</span>
    </div>
    ${chips.length ? `<div class="chips">${chips.map((c) => `<span>${escapar(c)}</span>`).join("")}</div>` : ""}`;
  if (esVisitanteOCliente()) t.append(botonPrecio(p));
  return t;
}

// "Pedir precio a un comercial": nunca se muestra un precio; lo envia una persona.
function botonPrecio(p) {
  const caja = document.createElement("div");
  caja.className = "pedir-precio";
  const b = document.createElement("button");
  b.type = "button"; b.className = "secundario"; b.textContent = "Pedir precio a un comercial";
  caja.append(b);
  const confirmar = () => { caja.innerHTML = '<p class="alerta-caja ok">Un comercial le enviará el precio.</p>'; };
  b.addEventListener("click", async () => {
    if (perfil.rol === "cliente") {
      // El servidor usa los datos de su cuenta: no hace falta preguntar nada.
      b.disabled = true;
      try { await pedirContacto({motivo: "precio", bultos: [p.id]}); confirmar(); }
      catch (err) { b.disabled = false; avisar(err.message); }
      return;
    }
    abrirContacto(caja.closest(".contenido"), {
      titulo: `Pedir precio de ${p.id}`, textoBoton: "Enviar petición",
      confirmacion: `Un comercial le enviará el precio de ${p.id}.`,
      enviar: (v) => pedirContacto({motivo: "precio", nombre: v.nombre, telefono: v.telefono || "",
                                    correo: v.correo || "", bultos: [p.id]}),
      // La confirmacion sale en la zona del formulario; en la tarjeta solo cambia el boton.
      alConfirmar: () => { b.disabled = true; b.textContent = "Precio solicitado"; },
    });
  });
  return caja;
}

// Formulario de contacto a todo el ancho de la respuesta, bajo las tarjetas (uno a la vez).
// Dentro de una tarjeta de producto (~270 px) la estiraba y descolocaba las de al lado.
function abrirContacto(contenido, {titulo, textoBoton, confirmacion, enviar, alConfirmar}) {
  let zona = contenido.querySelector(":scope > .zona-contacto");
  if (!zona) {
    zona = document.createElement("section");
    zona.className = "zona-contacto";
    contenido.insertBefore(zona, contenido.querySelector(":scope > .pie-respuesta"));
  }
  const cabecera = document.createElement("div");
  cabecera.className = "cabecera-contacto";
  const h = document.createElement("h4");
  h.textContent = titulo;
  const cerrar = document.createElement("button");
  cerrar.type = "button"; cerrar.className = "icono"; cerrar.setAttribute("aria-label", "Cerrar");
  cerrar.innerHTML = ico("cerrar");
  cerrar.addEventListener("click", () => zona.remove());
  cabecera.append(h, cerrar);
  const form = formularioContacto(CAMPOS_VISITANTE, textoBoton, async (v) => {
    await enviar(v);
    zona.innerHTML = `<p class="alerta-caja ok">${escapar(confirmacion)}</p>`;
    alConfirmar?.();
  }, {privacidad: true});
  zona.replaceChildren(cabecera, form);
  zona.scrollIntoView({block: "nearest"});
  form.querySelector("input")?.focus();
}

// --- Ayuda: boton "?" con contacto y "Hablar con un comercial" -------
// Reutiliza la peticion de contacto de "Pedir precio" (motivo "llamada"): el servidor
// adjunta el resumen de la conversacion abierta. El comercial no la necesita y en
// modo libre (sin perfiles) la ruta esta apagada: entonces solo se ven los contactos.

function abrirAyuda(abrir) {
  $("#panel-ayuda").hidden = !abrir;
  $("#btn-ayuda").setAttribute("aria-expanded", String(abrir));
  if (abrir) { prepararAyudaComercial(); $("#btn-cerrar-ayuda").focus(); }
}

function prepararAyudaComercial() {
  const bloque = $("#ayuda-comercial");
  const zona = $("#ayuda-comercial-zona");
  bloque.hidden = !esVisitanteOCliente() || perfil?.acceso === "libre";
  if (bloque.hidden) return;
  zona.replaceChildren();
  const confirmar = () => { zona.innerHTML = '<p class="alerta-caja ok">Recibido. Un comercial se pondrá en contacto con usted.</p>'; };
  const b = document.createElement("button");
  b.type = "button"; b.className = "primario"; b.textContent = "Que me contacte un comercial";
  b.addEventListener("click", async () => {
    if (perfil.rol === "cliente") {
      // El servidor usa los datos de su cuenta: no hace falta preguntar nada.
      b.disabled = true;
      try { await pedirContacto({motivo: "llamada"}); confirmar(); }
      catch (err) { b.disabled = false; avisar(err.message); }
      return;
    }
    const form = formularioContacto(CAMPOS_VISITANTE, "Enviar", async (v) => {
      await pedirContacto({motivo: "llamada", nombre: v.nombre, telefono: v.telefono || "", correo: v.correo || ""});
      confirmar();
    }, {privacidad: true});
    zona.replaceChildren(form);
    form.querySelector("input").focus();
  });
  zona.append(b);
}

$("#btn-ayuda").hidden = false;
$("#btn-ayuda").addEventListener("click", () => abrirAyuda($("#panel-ayuda").hidden));
$("#btn-cerrar-ayuda").addEventListener("click", () => { abrirAyuda(false); $("#btn-ayuda").focus(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#panel-ayuda").hidden) abrirAyuda(false); });
document.addEventListener("click", (e) => {
  if (!$("#panel-ayuda").hidden && !e.target.closest("#panel-ayuda, #btn-ayuda")) abrirAyuda(false);
});

// --- Razonamiento: "Cómo se ha llegado a la respuesta" (igual que en Streamlit) ---
// Todo sale de la traza que manda el servidor; aqui solo se ordena y se formatea.

const numeroFijo = (v, d) => Number(v).toLocaleString("es-ES", {minimumFractionDigits: d, maximumFractionDigits: d});
const cajaAviso = (tipo, texto) => `<p class="alerta-caja ${tipo}">${escapar(texto)}</p>`;

function listaFiltros(filtros) {
  const partes = Object.entries(filtros || {}).map(([clave, valor]) =>
    `${escapar(clave)}: <b>${escapar(typeof valor === "object" ? JSON.stringify(valor) : valor)}</b>`);
  return partes.join(" · ") || "sin filtros";
}

function resumenResultado(p) {
  const r = p.resultado;
  if (p.herramienta === "buscar_stock") return `${r.total_con_stock} productos con stock (${numero(r.stock_total_kg)} kg en total)`;
  if (p.herramienta === "alternativas") {
    const alternativas = r.alternativas || [];
    const tipos = [...new Set(alternativas.map((a) => TIPOS_ALTERNATIVA[a.tipo] || a.tipo))];
    return `${alternativas.length} alternativas con stock${tipos.length ? ": " + tipos.join(", ") : ""}`;
  }
  if (p.herramienta === "ficha_tecnica") return `Ficha técnica del grado ${r.grado}`;
  if (p.herramienta === "buscar_catalogo") {
    const partes = [];
    if (r.terminos?.length) partes.push("entiende " + r.terminos.map((t) => `«${t.expresion}» → ${(t.valores || []).join("/") || t.tipo}`).join(", "));
    if (r.candidatos_por_uso?.length) partes.push("grados por uso: " + r.candidatos_por_uso.map((c) => c.grado || c.en).join(", "));
    if (r.no_disponible?.length) partes.push("no disponible: " + r.no_disponible.map((t) => t.expresion).join(", "));
    return partes.join(" · ") || "sin términos reconocidos";
  }
  if (p.herramienta === "proponer_transformaciones") {
    const n = (r.propuestas || []).length;
    return n ? `${n} propuestas (${[...new Set(r.propuestas.map((x) => x.ruta))].join(", ")})` : "ninguna transformación posible";
  }
  return "";
}

// Lo que las herramientas dijeron de cada producto (ajuste, tipo de alternativa, prioridad).
// Se mira toda la conversacion: una repregunta puede citar un producto buscado antes.
function detallesPorProducto() {
  const detalles = {};
  for (const r of respuestasConversacion) {
    for (const paso of r.razonamiento?.traza || []) {
      if (paso.error) continue;
      for (const fila of [...(paso.resultado.productos || []), ...(paso.resultado.alternativas || [])]) {
        const d = (detalles[fila.id] ||= {});
        for (const c of ["ajuste", "notas", "tipo", "nota"]) if (c in fila) d[c] = fila[c];
      }
    }
  }
  return detalles;
}

function lineasDetalle(d) {
  const lineas = [];
  if ("tipo" in d) lineas.push(`Alternativa (${TIPOS_ALTERNATIVA[d.tipo] || d.tipo}): ${d.nota}`);
  if ("ajuste" in d) lineas.push(`Ajuste a lo pedido ${d.ajuste}/100: ${(d.notas || []).join("; ")}`);
  return lineas;
}

function htmlVerificador(r) {
  const z = r.razonamiento;
  const ids = z.citados.join(", ");
  let html;
  if (!r.verificada) {
    html = cajaAviso("alerta", "Texto sustituido: la respuesta del modelo citaba productos que el verificador no pudo " +
      "dar por buenos, así que se muestra un texto construido solo con los resultados de las herramientas. " +
      `Ids citados: ${ids || "ninguno"}.`);
  } else if (z.citados.length) {
    html = cajaAviso("ok", `Respuesta verificada: los ids citados (${ids}) existen en el inventario ` +
      "y los devolvió una herramienta en esta conversación.");
  } else {
    html = cajaAviso("ok", "Respuesta verificada: no cita ningún producto.");
  }
  // El momento mas vistoso del verificador: enseñar que cazo algo.
  if (z.rechazados.length) {
    const rechazados = z.rechazados.join(", ");
    html += cajaAviso("info", r.verificada
      ? `El verificador rechazó un primer borrador que citaba ${rechazados}; el modelo lo reescribió y la versión final pasó la comprobación.`
      : `Ids rechazados por el verificador: ${rechazados}.`);
  }
  return html;
}

function htmlProductos(r) {
  if (!r.productos.length) return '<p class="tenue pequeno">La respuesta no recomienda ningún producto.</p>';
  const columnas = COLUMNAS.filter(([c]) => r.productos.some((p) => p[c] !== undefined && p[c] !== null));
  const cabecera = columnas.map(([, titulo, d]) => `<th${d !== undefined ? ' class="num"' : ""}>${titulo}</th>`).join("");
  const filas = r.productos.map((p) => "<tr>" + columnas.map(([c, , d]) => d !== undefined
    ? `<td class="num">${p[c] == null ? "" : numeroFijo(p[c], d)}</td>`
    : `<td>${escapar(p[c])}</td>`).join("") + "</tr>").join("");
  const detalles = detallesPorProducto();
  const notas = r.productos.map((p) => {
    const lineas = lineasDetalle(detalles[p.id] || {});
    return lineas.length
      ? `<div class="detalle-producto"><b>${escapar(p.id)}</b><ul>${lineas.map((l) => `<li>${escapar(l)}</li>`).join("")}</ul></div>`
      : "";
  }).join("");
  return `<div class="tabla-envoltorio"><table class="tabla"><thead><tr>${cabecera}</tr></thead><tbody>${filas}</tbody></table></div>${notas}`;
}

function htmlPaso(p, i) {
  const nombre = NOMBRES_HERRAMIENTA[p.herramienta] || p.herramienta;
  const cabecera = `<div class="cabecera-paso">${i + 1}. ${escapar(nombre)} · <code>${escapar(p.herramienta)}</code> <span class="ms">· ${p.ms} ms</span></div>`;
  if (p.error) {
    return `<div class="paso">${cabecera}<div>Argumentos: ${listaFiltros(p.argumentos)}</div>` +
      cajaAviso("alerta", `Llamada rechazada: ${p.resultado?.error || "error desconocido"} El error se devolvió al modelo para que se corrigiera.`) +
      "</div>";
  }
  // Se enseñan los filtros ya normalizados (1.4404 pasa a 316L), no lo que escribio el modelo.
  const filtros = p.resultado.filtros_aplicados || p.resultado.referencia || p.argumentos;
  return `<div class="paso">${cabecera}
    <div>Filtros: ${listaFiltros(filtros)}</div>
    <div>Resultado: ${escapar(resumenResultado(p))}</div>
    ${p.resultado.aviso ? `<div class="aviso-paso">${escapar(p.resultado.aviso)}</div>` : ""}
    <details><summary>Ver la llamada completa</summary><pre>${escapar(JSON.stringify({argumentos: p.argumentos, resultado: p.resultado}, null, 2))}</pre></details>
  </div>`;
}

function cuerpoRazonamiento(r) {
  const z = r.razonamiento;
  const metricas = `${numero(z.ms / 1000, 1)} s · ${z.llamadas_llm} llamadas al modelo · ` +
    `${numero(z.tokens_entrada)} tokens de entrada + ${numero(z.tokens_salida)} de salida` +
    (z.modelo ? ` · ${escapar(z.modelo)}` : "");
  const pasos = z.traza.length ? z.traza.map(htmlPaso).join("") : '<p class="tenue pequeno">El modelo respondió sin consultar el inventario.</p>';
  return `<p class="metricas">${metricas}</p>
    <h4>Verificador</h4>${htmlVerificador(r)}
    <h4>Productos recomendados</h4><p class="leyenda">Datos leídos del inventario, no del texto del modelo.</p>${htmlProductos(r)}
    <h4>Pasos</h4>${pasos}`;
}

// Cajon lateral con el detalle de una respuesta. Se abre a peticion: la pantalla
// principal es para la respuesta.
function abrirCajon(r) {
  $("#contenido-razonamiento").innerHTML = cuerpoRazonamiento(r);
  $("#panel-razonamiento").hidden = false;
  $("#velo-cajon").hidden = false;
  $("#btn-cerrar-cajon").focus();
}

function cerrarCajon() {
  $("#panel-razonamiento").hidden = true;
  $("#velo-cajon").hidden = true;
}

$("#btn-cerrar-cajon").addEventListener("click", cerrarCajon);
$("#velo-cajon").addEventListener("click", cerrarCajon);

const caja = $("#pregunta");
// En el movil el texto de ayuda largo no cabe junto a los botones: se acorta.
if (matchMedia("(max-width: 760px)").matches) caja.placeholder = "Su consulta…";
const placeholderCaja = caja.placeholder;
let dictado = false;   // el texto de la caja viene del microfono y nadie lo ha retocado

$("#form-pregunta").addEventListener("submit", (e) => {
  e.preventDefault();
  detenerDictado();
  const texto = caja.value;
  const porVoz = dictado;
  if (lecturasPendientes) { avisar("Espere a que se prepare el adjunto."); return; }
  const adjuntos = pendientes.splice(0);
  if (!texto.trim() && !adjuntos.length) return;
  caja.value = "";
  caja.style.height = "";
  dictado = false;
  pintarPendientes();
  preguntar(texto, {porVoz, adjuntos});
});
caja.addEventListener("keydown", (e) => {
  // Enter envia; Mayus+Enter hace salto de linea (para pegar correos).
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#form-pregunta").requestSubmit(); }
});
caja.addEventListener("input", () => { dictado = false; ajustarCaja(); });

function ajustarCaja() { caja.style.height = "auto"; caja.style.height = caja.scrollHeight + "px"; }

// --- Adjuntos: imagenes y PDF que lee el modelo -------------------------------------
// El archivo va con la pregunta y lo lee Claude directamente (entiende fotos, tablas,
// planos y PDF). En la caja no aparece ningun texto extraido: se ve el adjunto y,
// si se quiere, una pregunta. Sin pregunta, responde segun lo que pone el archivo.
// Las fotos se reducen antes de enviarlas: con 1.568 px de lado el modelo lee igual
// y la peticion pesa diez veces menos que la foto original del movil.

const LADO_MAX = 1568;
const MAX_ADJUNTOS = 5;
const MAX_PDF = 10e6;
const pendientes = [];      // adjuntos listos para la proxima pregunta
let lecturasPendientes = 0; // archivos que aun se estan preparando

function base64DeBlob(blob) {
  return new Promise((ok, mal) => {
    const lector = new FileReader();
    lector.onload = () => ok(String(lector.result).split(",")[1]);
    lector.onerror = () => mal(new Error("No se ha podido leer el archivo."));
    lector.readAsDataURL(blob);
  });
}

// El navegador abre la foto (JPG, PNG, WebP y, en Safari, HEIC) y la redibuja como JPG.
async function fotoReducida(archivo) {
  let mapa;
  try {
    mapa = await createImageBitmap(archivo);
  } catch (_) {
    const heic = /heic|heif/i.test(archivo.type) || /\.(heic|heif)$/i.test(archivo.name);
    throw new Error(heic
      ? "Este navegador no abre fotos HEIC del iPhone. Haga una captura de pantalla o guárdela como JPG."
      : "No he podido abrir esta imagen. Pruebe con un JPG o PNG.");
  }
  const escala = Math.min(1, LADO_MAX / Math.max(mapa.width, mapa.height));
  const lienzo = document.createElement("canvas");
  lienzo.width = Math.round(mapa.width * escala);
  lienzo.height = Math.round(mapa.height * escala);
  const g = lienzo.getContext("2d");
  g.fillStyle = "#fff";   // fondo blanco: un PNG transparente se veria negro
  g.fillRect(0, 0, lienzo.width, lienzo.height);
  g.drawImage(mapa, 0, 0, lienzo.width, lienzo.height);
  mapa.close?.();
  return new Promise((ok) => lienzo.toBlob(ok, "image/jpeg", 0.88));
}

async function anadirAdjunto(archivo) {
  if (!archivo) return;
  if (pendientes.length + lecturasPendientes >= MAX_ADJUNTOS) { avisar(`Como mucho ${MAX_ADJUNTOS} archivos por pregunta.`); return; }
  const esPdf = archivo.type === "application/pdf" || /\.pdf$/i.test(archivo.name);
  const esImagen = archivo.type.startsWith("image/") || /\.(heic|heif)$/i.test(archivo.name);
  if (!esPdf && !esImagen) { avisar("Puedo leer fotos, capturas e imágenes, o documentos PDF."); return; }
  if (esPdf && archivo.size > MAX_PDF) { avisar("El PDF es demasiado grande (máximo 10 MB)."); return; }
  lecturasPendientes++;
  pintarPendientes();
  try {
    const blob = esPdf ? archivo : await fotoReducida(archivo);
    pendientes.push({
      nombre: archivo.name || (esPdf ? "documento.pdf" : "foto.jpg"),
      media_type: esPdf ? "application/pdf" : "image/jpeg",
      datos: await base64DeBlob(blob),
      miniatura: esPdf ? null : URL.createObjectURL(blob),
    });
  } catch (err) {
    avisar(err.message);
  } finally {
    lecturasPendientes--;
    pintarPendientes();
    caja.focus();
  }
}

// Fila de adjuntos encima de la caja: miniatura o icono, nombre y ✕ para quitarlo.
function pintarPendientes() {
  const zona = $("#adjunto");
  zona.innerHTML = "";
  pendientes.forEach((a, i) => {
    const chip = document.createElement("div");
    chip.className = "chip-adjunto";
    chip.innerHTML = (a.miniatura ? `<img src="${a.miniatura}" alt="">` : `<span class="adjunto-icono" aria-hidden="true">${ico("documento")}</span>`) +
      `<span class="nombre-adjunto">${escapar(a.nombre)}</span>`;
    const quitar = document.createElement("button");
    quitar.type = "button";
    quitar.className = "enlace";
    quitar.innerHTML = ico("cerrar");
    quitar.setAttribute("aria-label", `Quitar ${a.nombre}`);
    quitar.addEventListener("click", () => { pendientes.splice(i, 1); pintarPendientes(); });
    chip.append(quitar);
    zona.append(chip);
  });
  if (lecturasPendientes) zona.insertAdjacentHTML("beforeend", '<span class="tenue pequeno">Preparando el archivo…</span>');
  zona.hidden = !pendientes.length && !lecturasPendientes;
  caja.placeholder = pendientes.length ? "Añada una pregunta (opcional) o pulse Enviar" : placeholderCaja;
}

// En la burbuja del usuario: miniaturas de las fotos y el nombre de los PDF.
function htmlAdjuntos(adjuntos) {
  if (!adjuntos.length) return "";
  return '<div class="adjuntos-mensaje">' + adjuntos.map((a) => a.miniatura
    ? `<img src="${a.miniatura}" alt="${escapar(a.nombre)}">`
    : `<span class="chip-pdf">${ico("documento")} ${escapar(a.nombre)}</span>`).join("") + "</div>";
}

// --- Menu "+" -------------------------------------------------------------------
// En el movil "Hacer foto" abre la camara (capture) y "Elegir de la fototeca" la
// galeria. En el ordenador no hay camara trasera: "Hacer foto" usa la webcam.
const esTactil = window.matchMedia("(pointer: coarse)").matches;
document.body.classList.toggle("tactil", esTactil);

function abrirMenuMas(abrir) {
  $("#menu-mas").hidden = !abrir;
  $("#btn-mas").setAttribute("aria-expanded", String(abrir));
  if (abrir) $("#menu-mas button:not([hidden])").focus();
}

$("#btn-mas").addEventListener("click", () => abrirMenuMas($("#menu-mas").hidden));
document.addEventListener("click", (e) => { if (!e.target.closest(".mas")) abrirMenuMas(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") abrirMenuMas(false); });

for (const b of document.querySelectorAll("#menu-mas [data-entrada]")) {
  b.addEventListener("click", () => {
    abrirMenuMas(false);
    if (b.dataset.entrada === "archivo-foto" && !esTactil && navigator.mediaDevices?.getUserMedia) abrirWebcam();
    else $("#" + b.dataset.entrada).click();
  });
}
for (const id of ["archivo-foto", "archivo-galeria", "archivo-subir"]) {
  $("#" + id).addEventListener("change", (e) => {
    for (const archivo of e.target.files) anadirAdjunto(archivo);
    e.target.value = "";   // permite volver a elegir el mismo archivo
  });
}

// Foto con la webcam (ordenador): vista previa, "Hacer foto" y la imagen va al OCR.
async function abrirWebcam() {
  let flujo;
  try {
    flujo = await navigator.mediaDevices.getUserMedia({video: {facingMode: "environment", width: {ideal: 1920}}});
  } catch (_) {
    $("#archivo-subir").click();   // sin permiso o sin camara: se elige un archivo
    return;
  }
  const capa = document.createElement("div");
  capa.className = "webcam";
  capa.setAttribute("role", "dialog");
  capa.setAttribute("aria-label", "Hacer foto");
  capa.innerHTML = `<video autoplay playsinline muted></video>
    <div class="webcam-botones">
      <button type="button" class="secundario" data-accion="cancelar">Cancelar</button>
      <button type="button" class="primario" data-accion="foto">${ico("camara")} Hacer foto</button>
    </div>`;
  const video = capa.querySelector("video");
  video.srcObject = flujo;
  const cerrar = () => { flujo.getTracks().forEach((t) => t.stop()); capa.remove(); };
  capa.querySelector('[data-accion="cancelar"]').addEventListener("click", cerrar);
  capa.querySelector('[data-accion="foto"]').addEventListener("click", () => {
    const lienzo = document.createElement("canvas");
    lienzo.width = video.videoWidth;
    lienzo.height = video.videoHeight;
    lienzo.getContext("2d").drawImage(video, 0, 0);
    lienzo.toBlob((blob) => { cerrar(); if (blob) anadirAdjunto(new File([blob], "foto.jpg", {type: "image/jpeg"})); }, "image/jpeg", 0.92);
  });
  capa.addEventListener("keydown", (e) => { if (e.key === "Escape") cerrar(); });
  document.body.append(capa);
  capa.querySelector('[data-accion="foto"]').focus();
}

// Pegar una captura o un archivo (Cmd+V) en la caja tambien sirve.
caja.addEventListener("paste", (e) => {
  const archivo = e.clipboardData?.files?.[0];
  if (archivo) { e.preventDefault(); anadirAdjunto(archivo); }
});
// Arrastrar una imagen o un documento sobre cualquier parte del chat: se ve un
// aviso de "Suelta aquí" y el archivo pasa por el mismo lector que el boton "+".
const zonaChat = $(".chat-principal");
let arrastres = 0;   // dragenter/dragleave saltan en cada hijo: se cuentan para saber cuando sale de verdad
const llevaArchivo = (e) => [...(e.dataTransfer?.types || [])].includes("Files");

zonaChat.addEventListener("dragenter", (e) => {
  if (!llevaArchivo(e)) return;
  e.preventDefault();
  if (arrastres++ === 0) zonaChat.classList.add("soltando");
});
zonaChat.addEventListener("dragover", (e) => { if (llevaArchivo(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } });
zonaChat.addEventListener("dragleave", (e) => {
  if (llevaArchivo(e) && --arrastres <= 0) { arrastres = 0; zonaChat.classList.remove("soltando"); }
});
zonaChat.addEventListener("drop", (e) => {
  arrastres = 0;
  zonaChat.classList.remove("soltando");
  if (e.dataTransfer.files.length) { e.preventDefault(); for (const f of e.dataTransfer.files) anadirAdjunto(f); }
});
// Fuera del chat, soltar un archivo no debe abrirlo en la pestaña y perder la conversacion.
for (const tipo of ["dragover", "drop"]) {
  window.addEventListener(tipo, (e) => { if (llevaArchivo(e) && !e.defaultPrevented) e.preventDefault(); });
}

// --- Voz ------------------------------------------------------------------------
// Todo en el navegador: la API de voz del sistema dicta y lee. El servidor solo
// recibe texto, el mismo que si se hubiera escrito. El dictado se deja en la caja
// para revisarlo antes de enviar: un "316L" mal oido no debe convertirse en otra consulta.

const Reconocimiento = window.SpeechRecognition || window.webkitSpeechRecognition;
let reconocimiento = null;

// El microfono solo funciona en https o localhost; si no, el boton no se enseña.
if (Reconocimiento && window.isSecureContext) $("#btn-microfono").hidden = false;

function detenerDictado() { if (reconocimiento) reconocimiento.stop(); }

$("#btn-microfono").addEventListener("click", () => {
  if (reconocimiento) { detenerDictado(); return; }
  pararVoz();   // que no se oiga a si mismo
  const boton = $("#btn-microfono");
  const base = caja.value.trim() ? caja.value.trim() + " " : "";
  let final = "";
  reconocimiento = new Reconocimiento();
  reconocimiento.lang = "es-ES";
  reconocimiento.interimResults = true;
  reconocimiento.continuous = true;
  reconocimiento.onresult = (e) => {
    let provisional = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      if (e.results[i].isFinal) final += e.results[i][0].transcript;
      else provisional += e.results[i][0].transcript;
    }
    caja.value = base + final + provisional;
    dictado = true;
    ajustarCaja();
  };
  reconocimiento.onerror = (e) => {
    const motivos = {
      "not-allowed": "Permita el uso del micrófono para dictar.",
      "service-not-allowed": "Este navegador no permite dictar aquí.",
      "no-speech": "No se ha oído nada. Vuelva a intentarlo.",
      "audio-capture": "No se encuentra ningún micrófono.",
      "network": "El dictado necesita conexión a internet en este navegador.",
    };
    if (e.error !== "aborted") avisar(motivos[e.error] || `Error de dictado: ${e.error}`);
  };
  reconocimiento.onend = () => {
    reconocimiento = null;
    boton.classList.remove("escuchando");
    boton.setAttribute("aria-pressed", "false");
    boton.title = "Dictar la consulta";
    caja.focus();
  };
  reconocimiento.start();
  boton.classList.add("escuchando");
  boton.setAttribute("aria-pressed", "true");
  boton.title = "Dejar de escuchar";
});

// Texto para leer: sin marcas de formato ni tablas y con los ids dichos de forma natural.
function textoHablado(texto) {
  return texto
    .split("\n").filter((l) => !/^\s*\|/.test(l)).join("\n")   // las tablas no se leen
    .replace(/\*\*/g, "")
    .replace(/^\s*#+\s*/gm, "")
    .replace(/^\s*([-*•]|\d+\.)\s+/gm, "")
    .replace(/\b([A-Z]{1,})-0*(\d+)\b/g, "$1 $2")    // B-0472 -> B 472, para leerlo en voz alta
    .replace(/(\d)\.(?=\d{3}\b)/g, "$1")           // 2.400 kg -> 2400 (no "dos coma cuatro")
    .replace(/(\d)\.(\d)/g, "$1,$2");               // decimales a la española
}

// Resumen para leer cuando se pregunto por voz: las primeras frases (el prompt pide
// empezar por la recomendacion), sin tablas ni el borrador de correo.
function resumenHablado(r) {
  const lineas = [];
  for (let l of r.texto.split("\n")) {
    l = l.trim();
    if (/borrador|draft|asunto:|subject:|^dear|^estimad/i.test(l)) break;
    if (!l || l.startsWith("|") || /^#+\s/.test(l) || /^\*\*[^*]+\*\*:?$/.test(l)) continue;
    lineas.push(l.replace(/^([-*•]|\d+\.)\s+/, ""));
  }
  // Separar en frases sin partir decimales como 0.8 o 2.000.
  const frases = lineas.join(" ").match(/(?:[^.!?]|\.(?=\d))+[.!?]*\s*/g) || [];
  // Dos frases como mucho y unos 300 caracteres: lo que se retiene de oido.
  let resumen = "";
  for (const f of frases.slice(0, 2)) {
    if (resumen && resumen.length + f.length > 320) break;
    resumen += f;
  }
  const n = r.productos.length;
  if (n) resumen += n === 1 ? " Tiene la ficha del producto en pantalla." : ` Tiene los ${n} productos en pantalla.`;
  return textoHablado(resumen.trim());
}

// Un solo lector para toda la app. Mientras habla se ve la barra de voz con
// Pausar y Parar, tambien cuando la lectura empezo sola tras preguntar por voz.
const voz = {boton: null, frase: null, pausada: false};

function vozEspanola() {
  const voces = window.speechSynthesis.getVoices();
  return voces.find((v) => v.lang === "es-ES") || voces.find((v) => v.lang.startsWith("es"));
}

function marcarLeyendo(boton, leyendo) {
  if (!boton) return;
  boton.setAttribute("aria-pressed", leyendo);
  boton.innerHTML = leyendo ? `${ico("parar")} Parar` : `${ico("altavoz")} Escuchar`;
}

function pintarBarraVoz(activa, estado) {
  $("#barra-voz").hidden = !activa;
  if (estado) $("#estado-voz").textContent = estado;
  $("#btn-pausa-voz").innerHTML = voz.pausada ? `${ico("seguir")} Seguir` : `${ico("pausa")} Pausar`;
  $("#barra-voz").classList.toggle("pausada", voz.pausada);
}

function pararVoz() {
  if (!("speechSynthesis" in window)) return;
  voz.frase = null;
  window.speechSynthesis.cancel();
  marcarLeyendo(voz.boton, false);
  voz.boton = null;
  voz.pausada = false;
  pintarBarraVoz(false);
}

function hablar(texto, boton, estado) {
  if (!("speechSynthesis" in window) || !texto) return;
  const eraEste = boton && voz.boton === boton && window.speechSynthesis.speaking;
  pararVoz();
  if (eraEste) return;   // segundo toque en el mismo boton = parar
  const frase = new SpeechSynthesisUtterance(texto);
  frase.lang = "es-ES";
  const v = vozEspanola();
  if (v) frase.voice = v;
  frase.onend = frase.onerror = () => { if (voz.frase === frase) pararVoz(); };
  voz.frase = frase;
  voz.boton = boton;
  marcarLeyendo(boton, true);
  pintarBarraVoz(true, estado);
  window.speechSynthesis.speak(frase);
}

$("#btn-pausa-voz").addEventListener("click", () => {
  const s = window.speechSynthesis;
  voz.pausada = !voz.pausada;
  if (voz.pausada) s.pause(); else s.resume();
  pintarBarraVoz(true, voz.pausada ? "Lectura en pausa" : "Leyendo");
});
$("#btn-parar-voz").addEventListener("click", pararVoz);

// Algunas voces cargan despues: pedirlas una vez para que esten listas.
window.speechSynthesis?.getVoices();

// --- Ofertas y avisos -----------------------------------------------------------

const fecha = (iso) => new Date(iso).toLocaleString("es-ES", {dateStyle: "short", timeStyle: "short"});

async function cargarAvisos() {
  $("#btn-comprobar").hidden = false;
  const comercial = perfil?.rol === "comercial";
  $("#titulo-avisos").textContent = comercial ? "Demanda sin stock" : "Sus avisos de reposición";
  $("#nota-avisos").textContent = comercial
    ? "Materiales que alguien pidió y no había. Cada aviso es demanda no atendida."
    : "Cuando pida algo que no hay, puede dejar un aviso en el chat y le avisaremos cuando llegue.";
  const lista = $("#lista-avisos");
  try {
    const avisos = await api("/api/avisos");
    lista.innerHTML = avisos.length ? avisos.map((a) => `
      <div class="fila">
        <div><b>${escapar(a.descripcion)}</b></div>
        <div class="meta">${fecha(a.creado)} ·
          ${a.cumplido ? "con stock desde " + fecha(a.cumplido) : "pendiente"}</div>
      </div>`).join("") : '<p class="tenue">No hay avisos.</p>';
  } catch (err) { lista.innerHTML = `<p class="error">${escapar(err.message)}</p>`; }
}

$("#btn-comprobar").addEventListener("click", async (e) => {
  e.target.disabled = true;
  try {
    const r = await api("/api/avisos/comprobar", {metodo: "POST"});
    avisar(r.cumplidos.length ? `${r.cumplidos.length} avisos con stock: se ha notificado a sus usuarios.` : "Ningún aviso tiene stock todavía.");
    cargarAvisos();
  } catch (err) { avisar(err.message); } finally { e.target.disabled = false; }
});

// --- Notificaciones -------------------------------------------------------------
// La app pregunta cada 15 s si hay notificaciones nuevas y las enseña como
// notificacion del sistema. Con la app cerrada haria falta Web Push (pendiente).

function pedirPermisoNotificaciones() {
  if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
}


// --- Aviso de respuesta lista ---------------------------------------------------
// Una respuesta tarda unos segundos: si mientras tanto el comercial se ha ido a otra
// pestana o app, se le avisa con una notificacion del sistema (si dio permiso; hace
// falta HTTPS o localhost) y siempre con el titulo de la pestana.

const TITULO_PAGINA = document.title;
const REMITENTE = "Asistente de inventario";   // como en un chat: quien te escribe

// Corta en un limite de palabra y marca el corte con "…".
function recortar(texto, largo) {
  const t = String(texto).replace(/\s+/g, " ").trim();
  return t.length <= largo ? t : t.slice(0, largo).replace(/\s+\S*$/, "") + "…";
}

// Primeras frases de la respuesta tal como se leen en pantalla: sin tablas, titulos
// ni marcas de formato (el resumen de voz no vale: cambia "17.822" por "17822").
function resumenEscrito(texto) {
  const lineas = [];
  for (let l of texto.split("\n")) {
    l = l.trim();
    if (!l || l.startsWith("|") || /^#+\s/.test(l)) continue;
    lineas.push(l.replace(/^([-*•]|\d+\.)\s+/, "").replace(/\*\*/g, ""));
  }
  const frases = lineas.join(" ").match(/(?:[^.!?]|\.(?=\d))+[.!?]*\s*/g) || [];
  return frases.slice(0, 2).join("").trim();
}

// Como WhatsApp: titulo = quien responde; cuerpo = sobre que y lo que dijo.
function avisarRespuesta(pregunta, r) {
  const resumen = resumenEscrito(r.texto);
  avisarSiNoMira({
    pestana: "Le ha respondido",
    cuerpo: `Le ha respondido sobre «${recortar(pregunta, 50)}»: ${recortar(resumen, 120)}`,
    etiqueta: `respuesta-${r.conversacion}`,   // una por conversacion: la nueva sustituye a la anterior
  });
}

function avisarFallo(pregunta) {
  avisarSiNoMira({
    pestana: "No ha podido responder",
    cuerpo: `No he podido responder a «${recortar(pregunta, 50)}». Abra la app para volver a intentarlo.`,
    etiqueta: "respuesta-error",
  });
}

function avisarSiNoMira({pestana, cuerpo, etiqueta}) {
  if (!document.hidden && document.hasFocus()) return;
  document.title = `● ${pestana} · ${TITULO_PAGINA}`;
  mostrarSistema({titulo: REMITENTE, texto: cuerpo, id: etiqueta});
}

function restaurarTitulo() { if (!document.hidden) document.title = TITULO_PAGINA; }
document.addEventListener("visibilitychange", restaurarTitulo);
window.addEventListener("focus", restaurarTitulo);

async function mostrarSistema(n) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const reg = await navigator.serviceWorker?.getRegistration();
  // renotify: aunque sustituya a otra con la misma etiqueta, vuelve a sonar y vibrar.
  if (reg) reg.showNotification(n.titulo, {body: n.texto, icon: "/iconos/icono-192.png", badge: "/iconos/icono-192.png",
                                           tag: `n${n.id}`, renotify: true});
  else new Notification(n.titulo, {body: n.texto});
}

const claveNotificacion = () => `ultima-notificacion:${perfil?.usuario ?? ""}`;

async function revisarNotificaciones(primera) {
  if (!perfil) return;
  const quien = perfil;
  try {
    const nuevas = await api(`/api/notificaciones?desde=${ultimaNotificacion}`);
    if (perfil !== quien || !nuevas.length) return;
    ultimaNotificacion = nuevas[nuevas.length - 1].id;
    guardar(claveNotificacion(), ultimaNotificacion);
    // El contador vive en la pestaña de notificaciones, que puede estar oculta.
    const contador = $("#contador");
    if (contador) {
      contador.textContent = Number(contador.hidden ? 0 : contador.textContent) + nuevas.length;
      contador.hidden = false;
    }
    if (!primera) for (const n of nuevas) { mostrarSistema(n); avisar(`${n.titulo}: ${n.texto}`); }
  } catch (_) { /* sin red: se reintenta en el siguiente sondeo */ }
}

async function cargarNotificaciones() {
  const lista = $("#lista-notificaciones");
  try {
    const todas = await api("/api/notificaciones?desde=0");
    lista.innerHTML = todas.length ? todas.reverse().map((n) => `
      <div class="fila"><div><b>${escapar(n.titulo)}</b></div><div>${escapar(n.texto)}</div>
      <div class="meta">${fecha(n.creada)}</div></div>`).join("") : '<p class="tenue">Sin notificaciones.</p>';
  } catch (err) { lista.innerHTML = `<p class="error">${escapar(err.message)}</p>`; }
}

// --- Arranque -------------------------------------------------------------------

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

// Sin inicio de sesion: el servidor abre una sesion anonima en la primera peticion.
api("/api/yo").then(entrar).catch((err) => avisar(`No se puede conectar con el servidor: ${err.message}`));
