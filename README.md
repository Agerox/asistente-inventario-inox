# Asistente inteligente de inventario comercial

Asistente conversacional, por **texto y por voz**, que traduce peticiones coloquiales de clientes de acero
inoxidable («planchas de 2 por 1 en ocho décimas, inox A2, con papel») a especificaciones técnicas, busca
**bultos reales** en el inventario y, si ninguno encaja, propone **transformaciones permitidas** (corte,
laminación, cambio de medidas) según unas reglas de negocio. Si falta información, pregunta. Si algo no
existe, lo dice: no inventa.

> 🏆 **Proyecto ganador del reto de Acerinox en el IndesIAhack 2026.**

Prototipo desarrollado en **48 horas** durante el hackathon **IndesIAhack 2026**.

---

## Por qué se hizo

El equipo comercial de una gran siderúrgica recibe a diario peticiones escritas con el lenguaje del cliente,
no con el del sistema: «chapa brillante de 2 mm», «algo que aguante junto al mar», «una bobina de 304 pero
más fina». Para contestar, el comercial tiene que traducir mentalmente esa frase a grado, acabado, espesor y
formato, buscar entre miles de bultos y, si no hay uno exacto, pensar qué bulto se podría cortar o laminar
para servir el pedido. Es lento y depende de la experiencia de cada persona.

El reto planteado fue construir un asistente que hiciera ese trabajo de traducción y búsqueda en segundos,
con dos condiciones: **entender lo que pide el cliente** (incluido preguntar cuando falta información) y
**dar respuestas de calidad**: bultos que existen de verdad y transformaciones que las reglas permiten.

## Dónde y cuándo

| | |
|---|---|
| **Evento** | IndesIAhack 2026, hackathon de inteligencia artificial aplicada a la industria |
| **Organiza** | [IndesIA](https://www.indesia.org/), Asociación Industrial para el Impulso de la Economía del Dato y la IA |
| **Lugar y fecha** | ETSIT, Universidad Politécnica de Madrid. 25 a 27 de noviembre de 2026 |
| **Reto** | «Asistente inteligente de inventario comercial», propuesto por Acerinox |
| **Equipo** | `hack-ac04` (Agerox) |
| **Resultado** | 🏆 Ganador del reto |
| **Plataforma** | La que el organizador puso a disposición de los equipos: Azure, Databricks y modelos Claude en Microsoft Foundry |

### Equipo

| Nombre | GitHub |
|---|---|
| Adrián Martín Martínez | [@adridata](https://github.com/adridata) |
| Alejandro De Jesús Ramírez | [@zacdejesus](https://github.com/zacdejesus) |
| David García | [@davidgrca](https://github.com/davidgrca) |
| Diego Miguel Navarro | [@diegomn16](https://github.com/diegomn16) |
| Luis Redrejo Santiago | | [@luisredrejo](https://github.com/luisredrejo) |
| Mauro San Agustín Alonso | [@msanagustin](https://github.com/msanagustin) |

## Qué hace

- **Del lenguaje del cliente al dato.** Un diccionario de unas 500 expresiones del sector («ocho décimas» →
  0,8 mm, «inox A2» → 304, «brillante» → BA, «con papel» → protegido) traduce la petición antes de buscar.
- **Del uso al grado.** Si el cliente describe un uso («barandilla en un paseo marítimo») en vez de un
  grado, el asistente busca por significado en las fichas técnicas y calcula qué grados cumplen (por
  ejemplo, PREN mínimo para ambiente marino), citando la ficha como evidencia.
- **Búsqueda de bultos.** Filtra por grado, formato, acabado y medidas, y combina bultos para cubrir una
  cantidad con los menos posibles.
- **Transformaciones.** Si no hay bulto exacto, aplica por código las reglas de corte, laminación y
  sustitución de medidas, y devuelve las operaciones, el material sobrante y la regla aplicada.
- **Sin inventar.** Un verificador comprueba que cada bulto citado existe y ha salido de una búsqueda. Si
  el modelo citara uno que no, la respuesta se marca.
- **Preguntas con sentido común.** Si falta un dato que cambia la recomendación (espesor, cantidad,
  acabado), lo pregunta antes de recomendar.
- **Voz, fotos y PDF.** La aplicación web es instalable (PWA), admite dictado por voz y adjuntar una foto o
  un PDF de un pedido.
- **Perfiles.** Visitante (consultas limitadas), cliente (historial, petición de precio) y comercial
  (razonamiento completo).
- **Multilingüe.** Atiende al cliente en su idioma y prepara el borrador para el comercial en español.

## Idea central

El modelo entiende y redacta. **El código busca, transforma y valida.**

```
Navegador (voz, texto, foto o PDF) ─► API (FastAPI) ─► Agente ◄─► Claude
                                                         │
                                                         ▼
                         herramientas ─► inventario · diccionario · fichas · reglas
                                                         │
                                                         ▼
                         verificador: cada bulto citado tiene que haber salido de una búsqueda
```

| Herramienta | Qué hace |
|---|---|
| `buscar_catalogo` | Traduce lo coloquial con el diccionario, busca en las fichas y calcula qué grados sirven para un uso |
| `buscar_stock` | Filtra bultos por grado, formato, acabado y medidas; calcula combinaciones para cubrir una cantidad |
| `proponer_transformaciones` | Aplica las reglas de transformación y devuelve operaciones, merma y regla usada |
| `ficha_tecnica` | Texto de las fichas de producto |

**Criterio para elegir bulto:** primero, el que no hay que transformar. Si hay que transformar, el que
necesita menos operaciones y deja menos sobrante. Para cubrir una cantidad, los menos bultos posibles.

### Resultados durante el hackathon

Con el inventario real del reto (2.411 bultos y 41 fichas de producto):

- **31 de 31** casos de evaluación superados (`eval/preguntas.yaml`), comprobados por código, sin que
  ningún modelo haga de juez.
- **0 bultos inventados** de 82 citados.
- **6,2 s** de tiempo medio de respuesta.
- Búsqueda por uso: **96 %** de acierto a la primera sobre 25 frases.

Los casos los escribió el propio equipo: miden lo que se probó, no cómo responde a frases nuevas.

## Presentación

Las diapositivas con las que se presentó el proyecto al jurado: [docs/Agerox-presentacion.pdf](docs/Agerox-presentacion.pdf).
En esta versión pública se ha quitado el vídeo de la demo y se han tapado los datos del inventario y los
logotipos de empresa, como en el resto del repositorio.

## Estructura

```
asistente/   núcleo: agente, herramientas, reglas, lectura de datos, verificador y conexión con el modelo
servidor/    API (FastAPI) y aplicación web instalable, con voz y adjuntos
app.py       interfaz alternativa en Streamlit (sin voz)
data/        diccionario, reglas de transformación, criterios por uso y casos de uso
eval/        casos de evaluación y su ejecución
tests/       pruebas con un modelo simulado (no necesitan claves ni red)
docs/        presentación (PDF), guion del pitch y de la demo multilingüe
```

## Ejecutarlo

Requiere Python 3.12 o posterior.

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt      # macOS/Linux: .venv/bin/pip
cp .env.example .env                               # y rellenar las claves
.venv/Scripts/python -m pytest                     # 396 pruebas, sin claves ni datos
.venv/Scripts/python -m servidor                   # http://127.0.0.1:8000
```

> **Los datos del reto no están en este repositorio** y no se pueden publicar (ver «Aviso legal»). Sin
> inventario no hay bultos que consultar. Para probarla con datos propios,
> use `DATOS_ORIGEN=carpeta` y `DATOS_DIR` apuntando a una carpeta con un inventario en Excel y fichas en
> PDF con el mismo formato (ver `asistente/datos_reto.py`). Los tests que necesitan los datos reales se
> omiten automáticamente.

Las variables de configuración (modelo, claves, origen de datos, perfiles de acceso) están explicadas en
`.env.example`. El fichero `.env` nunca se sube al repositorio.

**Antes de publicar el servidor:** defina cuentas propias en `DEMO_COMERCIALES` (o `ninguno`), porque si se
deja vacía se crea una cuenta de demostración cuya clave está en el código. Publíquelo solo tras HTTPS
(`COOKIE_SEGURA=1`).

## Limitaciones

- Las respuestas las redacta un modelo de inteligencia artificial y **pueden contener errores**. El verificador comprueba los
  bultos citados, no cada afirmación técnica del texto.
- El inventario del reto no tenía precio, almacén ni rotación: el asistente no da precios ni plazos.
- Es un prototipo de 48 horas, no un producto en producción.

## Aviso legal

- **Proyecto independiente.** Esta es una copia publicada a título personal por un miembro del equipo, con
  fines de portfolio. No es un producto oficial de Acerinox ni de IndesIA, y no está respaldado por ellas.
- **Sin datos de la empresa.** El inventario, las fichas técnicas y el documento de reglas que se usaron en
  el hackathon **no se incluyen**. Las bases del IndesIAhack 2026 obligan a no revelar a terceros la
  información confidencial del evento (cláusula 7) y a dejar de usar los datos al terminar (cláusula 10).
  Las reglas de `data/reglas_transformacion.yaml` son un resumen propio del equipo, no el documento original.
- **Marcas.** Acerinox, IndesIA y el resto de nombres comerciales pertenecen a sus titulares. Se citan solo
  para explicar el contexto del reto. En esta versión pública se han quitado los logotipos y los datos de
  contacto de la empresa; la interfaz usa un logotipo genérico y datos de contacto de ejemplo.
- **Licencia.** Las bases del hackathon establecen que las soluciones siguen un modelo de innovación abierta
  con licencias permisivas de tipo open source (cláusula 6.4). Por eso el código se publica con licencia
  [MIT](LICENSE).
