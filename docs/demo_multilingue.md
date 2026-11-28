# Demo multilingüe (unos 40 segundos)

Acerinox está en 52 países y tiene 13.345 clientes (PDF del reto). Sus comerciales reciben pedidos en el
idioma de cada cliente. La demo enseña que el asistente entiende un pedido en alemán o francés, contesta al
comercial en español línea por línea y le deja el borrador para el cliente en su idioma, con los bultos reales
y sin inventar nada. Si quien escribe es el propio cliente en otro idioma, se le contesta en ese idioma.

Probado el 26/11 con Claude Sonnet y el Excel real (`DATOS_ORIGEN=carpeta`). Tiempo de respuesta: 10-18 s.

## Cómo funciona

- `dominio.idiomas(pregunta)` separa el idioma de quien escribe (la primera línea, la frase del comercial) del
  idioma del texto que pega (el correo). Si no son el mismo, `nota_idioma` añade al prompt: «contéstale en
  español y el borrador en alemán». Si todo está en otro idioma, todo se contesta en ese idioma.
- En español no se añade nada: el prompt no cambia y se aprovecha la caché.
- Truco para la demo: **empezar siempre con una frase en español** antes de pegar el correo («Me ha llegado
  esto de un cliente de Stuttgart, ¿qué le puedo ofrecer?»). Sin ella, el asistente entiende que escribe el
  cliente y contesta todo en alemán.

## Guion 1 · Correo en alemán pegado por el comercial (el plato fuerte)

Pegar tal cual (la primera línea es del comercial):

```
Me ha llegado este correo de un cliente de Stuttgart. ¿Qué le puedo ofrecer?

Sehr geehrte Damen und Herren,

wir benötigen für ein neues Projekt folgende Materialien:

1. 3 t Edelstahlblech 1.4301, Oberfläche 2B, Dicke 2 mm, Format 1250 x 2500 mm
2. 5 t Coil 1.4016, Oberfläche 2B, Dicke 0,5 mm
3. 5 t Coil 1.4404, blankgeglüht (BA), Dicke 0,8 mm

Bitte teilen Sie uns die Verfügbarkeit mit.

Mit freundlichen Grüßen
Thomas Becker
Einkauf, Becker Metallbau GmbH
```

Lo que tiene que salir (cada línea enseña una cosa distinta):

| Línea | Qué demuestra | Respuesta esperada |
|---|---|---|
| 1. Chapa 1.4301 (304) 2B 2 mm, 1250×2500, 3 t | Stock tal cual | B-2356 (1.735 kg) + B-2262 (1.490 kg) = 3.225 kg, a medida, **sin cortar** |
| 2. Bobina 1.4016 (430) 2B 0,5 mm, 5 t | Transformación con las reglas | No hay de 0,5: **laminar** B-1213 de 1,2 a 0,5 mm (58 %, dentro del 50-75 %); con B-1027 se llega a 5 t |
| 3. Bobina 1.4404 (316L) BA 0,8 mm, 5 t | Prohibido inventar + acercamiento | No hay BA de 0,8 y ninguna regla lo permite. Lo más cercano: 316L **2B** de 0,8 (B-792 + B-1011), diciendo qué cambia |

Después, «qué confirmar con el cliente» (acabado de la línea 3, anchos) y el **borrador en alemán**, formal
(«Sehr geehrter Herr Becker…»), que termina remitiendo al «Angebot» del comercial.

Qué decir mientras responde: «El comercial no traduce, no busca y no redacta: revisa y envía. Tres líneas, tres
situaciones: en stock, con transformación según las reglas de Acerinox y una que no existe, donde no se inventa
nada y se propone lo más parecido.»

## Guion 2 · Cliente americano que escribe en inglés (remate rápido)

```
Hi, we manufacture exhaust systems for the automotive industry in Detroit. We need about 20 tons of stainless steel coil, 0.8 mm thick. What can you offer?
```

Respuesta esperada, **toda en inglés**: grado 441 (1.4509) porque su ficha cita «automotive exhaust systems»;
bobina **B-932** de 0,8 mm × 1.287 mm con 21.390 kg, que cubre las 20 t de una vez; pregunta el ancho y el
acabado; termina con «for a quotation, please ask a sales representative for B-932».

Qué decir: «Y si quien escribe es el cliente, se le atiende en su idioma, con el grado elegido por la ficha
técnica de Acerinox, no por memoria.»

## Guion 3 · Correo en francés (reserva, por si hay tiempo o falla el alemán)

```
Me escribe un cliente de Marsella, ¿qué le ofrezco?

Bonjour,

Nous cherchons 2 tonnes de tôle inox 316L, finition 2B, épaisseur 3 mm, format 1000 x 2000 mm, pour des garde-corps en bord de mer.

Pouvez-vous nous indiquer la disponibilité ?

Cordialement,
Claire Dubois
Ateliers Dubois, Marseille
```

Respuesta esperada: no hay chapa de 1000×2000 exacta; **cortar** la bobina **B-569** (316L 2B 3×1000 mm,
2.424 kg) a chapa, sin merma, citando la regla de corte; argumento técnico para el comercial (molibdeno,
cloruros); borrador en francés («Bonjour Madame Dubois…»).

## Antes de la presentación

- Arrancar con los datos reales y el modelo de la demo, y probar los tres guiones una vez.
- Con `ACCESO=perfiles`, el guion 1 y el 3 se hacen con la cuenta de comercial (`comercial@demo`) y el 2 sin
  iniciar sesión (como visitante). Con `ACCESO=libre`, todo desde el chat del equipo.
- Las respuestas cambian algo de una vez a otra; lo que no cambia son los bultos, las reglas citadas y el
  idioma. Si una línea sale distinta, señalar el panel de razonamiento: herramientas, filtros y regla aplicada.
- Grabar el guion 1 en vídeo como respaldo.

## Petición para la interfaz (Mauro / Alejandro)

Un botón **«Copiar borrador»** en las respuestas que traen un borrador de correo: copiar al portapapeles el texto
desde la línea que contiene «Borrador» hasta el final. Es lo que cierra la demo («revisa y envía»). Hoy solo
existe «Copiar» para la clave de un cliente nuevo (`app.js`, línea ~449).
