Spl3d  ·  SPL3D Art  ·  V2.3
ejecutar en Powershell  
irm https://raw.githubusercontent.com/InsuarCorp/Spl3d/main/inicio.ps1 | iex
Sube una foto y la convierte en Sombra, Proyección, Litofanía o Bajorrelieve. Descarga un STL para imprimir.


Novedades de la V2.3
Bajorrelieve (cuarto tipo): foto con volumen real, sin luz detrás. Ver más abajo.
Tinte / canal de color (litofanía y bajorrelieve): convierte la foto a grises usando solo el canal rojo, verde o azul, en vez de la luminosidad. Cambia qué zonas quedan claras u oscuras y puede mejorar la definición.
Fotos distintas por cara / tramo (V2.2): cada cara del cubo y del cuadrado, y cada tramo de la bola o del tubo, puede llevar su propia foto.
Poste del LED hueco con canal para el cable, ranura de salida en la base y altura del LED configurable (V2.0).
Diámetro del cilindro configurable (V2.0).
Mover la foto (↔ ↕) sobre la foto original, girar (−180° a 180°) y tamaño de la foto respecto al cuerpo (V1.4 a V1.9).
Botón "Valores predeterminados" y columnas con scroll propio (configuración / vistas) (V2.1).
Visor 3D más robusto: si el navegador no tiene WebGL, la página avisa y el STL se genera igual (V1.7).
---
Lámpara de sombra (se cuelga de la pared)
Una caja con el LED en un poste central. La altura del borde de la pared cambia con el ángulo:
donde la pared es alta la sombra llega lejos (brazos, piernas), donde es baja llega poco. La sombra
sobre la pared del cuarto es la silueta de tu foto.
Para cada dirección: `altura = luz * (1 - R / distancia_silueta)`, con `R` = radio de la caja y
`luz` = altura del centro del LED sobre la pared.
Foto: figura oscura sobre fondo claro (umbral), PNG con fondo transparente, o GrabCut. Si la figura
es clara sobre fondo oscuro, la app lo detecta e invierte sola.
Calados (huecos en el cuerpo): las zonas claras internas de la foto (rostro, líneas, detalles)
se calan en la pared como conos con vértice en el LED, así dejan pasar luz y aparecen como
blanco dentro de la sombra. Se regulan con Nivel de detalle, Ensanchar calados y se pueden
apagar. Las partes sueltas se unen con puentes y la pieza sale siempre en un solo cuerpo.
Ajuste automático del tamaño: si la figura queda tapada por la caja, la app agranda la sombra
sola (hasta 1200 mm) y avisa en la página.
La silueta tiene que ser bastante más grande que la caja (si no, la sombra sale más gorda ahí).
La página avisa con el porcentaje del contorno afectado.
El centro del LED debe quedar a la altura indicada ("Altura de la luz"). El soporte termina más
abajo a propósito, para no tapar los rayos que pasan por encima de la pared.
Cerradura para colgar: cabeza de tornillo hasta ~8,5 mm, vástago hasta ~4 mm, y el tornillo
debe sobresalir de la pared más que el grosor de la base + 2 mm.
Se imprime con la base contra la cama, sin soportes.
El botón SVG descarga la silueta (útil para otros generadores).
Lámpara de proyección
Pantalla vertical (círculo, cuadrado, hexágono, triángulo, corazón, estrella, rectángulo redondeado)
con el dibujo calado en la pared. Un LED en el centro proyecta el dibujo con luz sobre las paredes
del cuarto. Se imprime parada, sin soportes.
Disposición del dibujo
Una sola imagen repartida por las caras (por defecto): la luz central proyecta el dibujo por
ángulo, así que cada cara lleva un pedazo y no se estira hacia las esquinas. "Ancho de la imagen"
en auto respeta la proporción de la foto; subirlo la estira alrededor de la lámpara.
Para cubrir toda la lámpara sin deformar, usá una foto panorámica (mucho más ancha que alta).
La misma imagen repetida en cada cara: el modo anterior.
Cerca de las esquinas marcadas queda una franja lisa sin dibujo (da resistencia); es más ancha
cuanto más aguda es la esquina.
---
Litofanía
Placa de espesor variable. Lo oscuro de la foto queda grueso (deja pasar poca luz) y lo claro queda
fino, así que con una luz LED detrás se ve la foto. Espesor por defecto de 0,8 mm (claro) a 3,2 mm
(oscuro), con marco de espesor máximo. Se imprime con capa de 0,1 mm o menos, relleno 100 %,
filamento blanco o natural, y luz fría (el PLA se ablanda con el calor).
Formatos (geometría de la placa)
Pared: placa plana con la forma elegida. Opcional: orejita con agujero para colgar y
soporte de luz (placa parada con el lado liso al frente y un poste con copa para el LED detrás,
a la distancia que elijas). Sin soporte queda plana para imprimir acostada.
Pantalla de lámpara (cilindro): arco de 60° a 360° (360° = tubo cerrado, sin costura). Se puede
fijar el diámetro o el alto; en auto toma la proporción de la foto.
Bola / esfera: arco de 60° a 360° y cobertura vertical de 40° a 170°. Con 360° hay tres
opciones para la entrada de la bola: abierta (por ahí entra el LED), cerrada con tapa aparte
(casquete liso con aro de centrado, sale en el mismo STL) o cerrada del todo. La entrada puede
quedar arriba (con soporte opcional) o abajo (la bola se apoya sobre el aro, sin soporte).
La esfera tiene mucho voladizo: imprimila con soportes, o preferí la pantalla.
Cuadrado: 4 caras (abierto arriba), alto configurable, tapa opcional como pieza aparte
(con agujero para colgar o pasar el cable).
Cubo: 6 caras. La de abajo es una pieza aparte (viene en el mismo STL, al lado) que se
encastra en el hueco; si ponés soporte de luz, el poste va sobre esa pieza.
Fotos
Una foto distinta por cara o tramo: en cuadrado y cubo aparece una tarjeta por cada cara
(Frente, Derecha, Atrás, Izquierda, Arriba, Abajo) con su botón Elegir. En bola y cilindro, el
slider Fotos distintas alrededor (1 a 6) reparte las fotos por tramos. Una posición vacía usa la
foto 1. También se pueden elegir varias fotos juntas (Ctrl o Mayús): se reparten en orden.
Repetir la misma foto en todas las caras (cuadrado/cubo) o repetir alrededor en bola y
tubo: en auto la app pone tantas copias como entren sin deformar ni recortar la foto.
Ajuste de la foto: llenar la forma (por defecto; recorta lo que queda fuera de la forma),
foto entera sin deformar (el sobrante queda fino y deja pasar luz) o estirar.
Tamaño de la foto respecto al cuerpo (30 a 250 %): menos de 100 la achica y el cuerpo la rodea
con un borde (oscuro o claro, a elección); más de 100 la acerca.
Girar la foto (−180° a 180°, botones de 90°) y mover (← → ↑ ↓ en %). El movimiento actúa
sobre la foto ORIGINAL: sirve para traer lo que quedó recortado (cabeza, pies, un costado).
Si la ventana sale de la foto, lo que falta toma el borde elegido.
Fondo de la foto: quitar el fondo convierte el fondo liso o transparente en pared gruesa
(desaparece el "recuadro"; solo se ve la figura).
Tinte / canal de color: normal (gris), rojo, verde o azul.
Además: contraste, brillo, invertir, gamma, suavizado, autocontraste y espejar. El navegador achica
las fotos a 2400 px y aplica la orientación del celular antes de subirlas.
Lado del relieve: afuera (por defecto: el relieve se ve y se toca, liso hacia la luz) o
adentro.
Soporte de luz
Opcional en todos los formatos (en cubo, sobre la cara de abajo). Si lo sacás, ponés tu propia luz.
Diámetro del LED y altura del LED sobre la base (en auto, a la altura del centro del cuerpo).
Poste hueco: canal para el cable (0 a 10 mm, 5 por defecto; 0 = macizo). El agujero cruza
la base, sube por el poste y llega a la copa. En la base hay una ranura de salida de 1,8 mm hacia
atrás (en el cubo, solo el agujero).
Para cilindro, esfera, cuadrado y cubo la foto se mira desde afuera sin espejar; la pared con
soporte también. Si en la pared sin soporte sale al revés, usá "Espejar la foto".
---
Bajorrelieve
Relieve 2.5D: la altura sale de la foto, no el paso de la luz. Se ve y se toca; no necesita luz
detrás ni filamento blanco. Usa los mismos formatos que la litofanía (pared, cilindro, bola, cuadrado
y cubo) y las mismas opciones de foto (tinte, girar, mover, tamaño, fondo).
Altura: lo claro de la foto queda alto y lo oscuro bajo ("Invertir" da el negativo).
Espesor del fondo + espesor máximo definen la altura: fondo 2 mm y máximo 6 mm = 4 mm de relieve.
El marco llega al máximo.
Volumen / redondeo: suaviza las zonas grandes para dar forma a la cara, el pelo y la ropa.
Detalle fino: resalta rasgos finos (ojos, pelo, texturas). Si la foto tiene trama o ruido,
bajalo o subí el Suavizado.
Quitar el fondo: deja el fondo plano y levanta solo la figura (funciona con fondos lisos o
transparentes).
Mapa de profundidad propio (opcional): si generás un mapa con una herramienta de IA
(Depth Anything, ReliefMaker…), subilo: blanco = más alto, negro = más bajo, con la misma
proporción que la foto. Sin mapa, la app estima el relieve desde el brillo (no es IA).
La vista previa es luz rasante desde arriba a la izquierda. Se imprime con capa de 0,1–0,2 mm,
cualquier color de filamento.
Al pasar entre Litofanía y Bajorrelieve se ajustan solos los rangos de espesor y se desactiva el
soporte de luz (el colgar se puede reactivar).
---
Interfaz
Dos columnas con scroll propio (configuración a la izquierda, vistas a la derecha); la barra de
descarga queda fija abajo.
↺ Valores predeterminados: vuelve todos los parámetros a su valor original sin tocar la foto ni
el tipo de modelo.


## Notas de impresión

- Grosor mínimo de línea: 0,8 mm o más con boquilla de 0,4 mm.
- Los puentes que une las islas del dibujo (el centro de una "O") son intencionales.
- El LED va en la base; la parte superior queda abierta.
- El botón SVG descarga el dibujo (líneas con puentes) por si lo querés usar en otro generador.
