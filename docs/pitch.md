# Guion de la demo (3 minutos)

Regla general: **enseñar antes de explicar**. La demo empieza en el segundo 15.
Los botones de ejemplo de la barra lateral de Streamlit están en el orden de este guion (1 a 4).
Todas las cifras salen de los datos reales de Acerinox y de mediciones nuestras (ver «De dónde sale cada cifra»).

## 0:00 – 0:15 · El problema

«Un comercial recibe "planchas de 2 por 1 en ocho décimas, inox A2, con papel" y tiene que traducirlo a
grado, espesor y formato, y buscarlo entre 2.411 bultos. Nuestro asistente lo hace en segundos, con el
inventario y las reglas reales de Acerinox, y sin inventarse nada.»

En pantalla: la aplicación abierta, el panel de razonamiento visible a la derecha.

## 0:15 – 0:45 · Demo 1: del lenguaje del cliente al dato (botón 1)

«Planchas de 2 por 1 en ocho décimas, inox A2, con papel.»

- «Planchas es chapa; 2 por 1 es 1000 × 2000; ocho décimas, 0,8 mm; inox A2, el 304; con papel, protegida.»
- Señalar el panel: «cada traducción sale de un diccionario de 505 expresiones del sector, con su fuente,
  no de la imaginación del modelo». Respuesta: 2 chapas exactas, con su peso real.

## 0:45 – 1:15 · Demo 2: el cliente habla de un uso, no de un grado (botón 2)

«Es para una barandilla en un paseo marítimo, junto al mar. Chapa brillante de 2 mm.»

- «No dice el grado. El asistente busca por significado en las 41 fichas técnicas de Acerinox y elige
  316L citando su ficha: resistencia a las picaduras por cloruros.»
- «No hay 316L brillante: lo dice, y ofrece el 316L 2B real explicando qué cambia para el cliente.»

## 1:15 – 1:45 · Demo 3: transformaciones con las reglas de Acerinox (botón 3)

«Necesito una bobina de 430 2B de cinco décimas, unas 5 toneladas.»

- «No hay ninguna de 0,5 mm. Pero las reglas de Acerinox permiten laminar una bobina 2B reduciendo el
  espesor entre un 50 y un 75 %: propone laminar dos bobinas reales y cita la regla literal del documento.»
- «Las reglas no las aplica el modelo: las aplica código, y un test vigila que coincidan con el Word de
  Acerinox. Una transformación imposible, como laminar un BA o reducir un 80 %, nunca se propone.»

## 1:45 – 2:05 · Demo 4: prohibido inventar (botón 4)

«¿Tenéis tubo de 316 de 2 pulgadas?»

- «"No tenemos tubo: el inventario solo tiene productos planos." No se inventa un tubo ni lo cambia por
  otra cosa sin preguntar.» (Si sobra tiempo: botón 5, «Necesito acero inoxidable»: pregunta lo que falta.)

## 2:05 – 2:30 · Por qué es fiable

- «El modelo entiende y redacta; el código busca y valida. El modelo nunca escribe SQL ni da cifras.»
- «Cada bulto citado se comprueba contra el inventario: si el modelo citara uno que no ha salido de una
  búsqueda, la respuesta se reescribe o se descarta.»
- «Y todo queda a la vista: el panel enseña cada herramienta, sus filtros y la regla aplicada.»

## 2:30 – 3:00 · Cifras y cierre

- «Lo hemos medido con 31 casos nuestros, sobre el inventario real, en 10 categorías: **31 de 31** en las dos
  pasadas de hoy, **0 bultos inventados** (82 citados en la última) y **6 segundos** de media.»
- «Y somos claros: son casos escritos por nosotros y ajustados al ver fallos. Falta probarlo con frases de
  comerciales de verdad.»
- «La búsqueda por uso acierta a la primera el 96 % de las veces, sobre 25 frases coloquiales.»
- «Y está preparado para crecer: el inventario se lee del Excel de Databricks, las reglas son datos y el
  diccionario se amplía con frases reales de los comerciales.»

Frase final: **«Un asesor que habla como el comercial, responde con el inventario y las reglas reales de
Acerinox, y nunca se inventa nada.»**

## Si algo falla en directo

- Sin red o sin modelo: la aplicación muestra el error y sigue viva. Tener capturas o un vídeo corto de las
  4 demos como respaldo.
- Respuesta lenta (la media son 6 s; 9 de cada 10 bajan de 9 s, y la primera tras arrancar descarga los datos):
  haced una consulta antes de salir y, mientras tanto, explicad el panel de la demo anterior.
- Respuesta distinta a la ensayada: no importa; señalar el panel (herramientas, filtros, regla citada) y el
  verificador, que siempre están.

## Preguntas probables del jurado

- **¿Cómo sabéis que no se inventa productos?** Por construcción: cada id citado se comprueba por código
  contra lo que devolvieron las herramientas. Medido: 0 de 82 en la última evaluación.
- **¿Y transformaciones imposibles?** Las decide un motor de reglas, no el modelo. Tests con los 4 ejemplos
  del Word y con cada caso imposible; otro test avisa si el Word de Acerinox cambia.
- **¿Por qué vectores y no solo el modelo?** Para que la elección de grado se apoye en las fichas de
  Acerinox (con la frase como evidencia), no en lo que el modelo recuerde. Medido: 96 % a la primera.
- **¿Por qué no un umbral de similitud?** Lo medimos: las similitudes reales van de 0,25 a 0,65 y una frase
  absurda («acero 999») puntúa más que una buena. Por eso devolvemos candidatos con evidencia y decide el
  modelo; los códigos inexistentes los detecta la capa exacta.
- **¿Qué falta?** Probarlo con frases reales de comerciales y confirmar con Acerinox la frontera bobina/fleje y el
  significado de `Quantity`. Laminar y después cortar, y cortar una bobina a otra más estrecha, no están en el
  documento: los tratamos como confirmados con el mentor (26/11).
- **¿Latencia y coste?** 6,2 s de media con Claude Sonnet 5.5, unas 2,5 llamadas al modelo por consulta. El coste
  con este modelo no lo tenemos calculado: no deis una cifra.

## De dónde sale cada cifra

| Cifra | Fuente |
|---|---|
| 2.411 bultos, 5.032 t, 41 fichas | inventario y catálogo reales (`python -m asistente` → estado) |
| 505 expresiones | `data/diccionario.yaml` |
| 31/31, 0/82 inventados, 6,2 s de media, p90 8,7 s | `python -m eval.evaluar` (26/11 19:10, `claude-sonnet-5-5`); detalle en `eval/resultados/` (fuera de git) |
| 96 % top-1 por uso | `python -m eval.evaluar_catalogo` (25 frases) |

## Antes de presentar

- Si cambia el código o el modelo, repetir `python -m eval.evaluar` y actualizar las cifras.
- Ensayar las 4 demos al menos cinco veces con el modelo que se vaya a usar, entrando como comercial.
- Grabar el vídeo de respaldo.
