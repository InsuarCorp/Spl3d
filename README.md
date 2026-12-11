# Foto -> Line Art -> STL (lámpara de proyección)

Sube una foto, la convierte en line art, y genera un STL para imprimir.

## Levantar

    docker compose up -d --build

Abrir http://IP-DEL-HOMELAB:8080

## Lámpara de sombra (se cuelga de la pared)

Una caja con el LED en un poste central. La **altura del borde de la pared** cambia con el ángulo:
donde la pared es alta la sombra llega lejos (brazos, piernas), donde es baja llega poco. La sombra
sobre la pared del cuarto es la silueta de tu foto.

Para cada dirección: `altura = luz * (1 - R / distancia_silueta)`, con `R` = radio de la caja y
`luz` = altura del centro del LED sobre la pared.

- Foto: figura oscura sobre fondo claro (umbral), PNG con fondo transparente, o GrabCut.
- La silueta tiene que ser bastante más grande que la caja (si no, la sombra sale más gorda ahí).
  La página avisa con el porcentaje del contorno afectado.
- El centro del LED debe quedar a la altura indicada ("Altura de la luz"). El soporte termina más
  abajo a propósito, para no tapar los rayos que pasan por encima de la pared.
- Cerradura para colgar: cabeza de tornillo hasta ~8,5 mm, vástago hasta ~4 mm, y el tornillo
  debe sobresalir de la pared más que el grosor de la base + 2 mm.
- Se imprime con la base contra la cama, sin soportes.
- El botón SVG descarga la silueta (útil para otros generadores).

## Otros modelos

- **Lámpara de proyección**: pantalla vertical (círculo, cuadrado, hexágono, triángulo, corazón,
  estrella, rectángulo redondeado) con el dibujo calado en la pared. Un LED en el centro proyecta
  el dibujo con luz sobre las paredes del cuarto. Se imprime parada, sin soportes.
- **Litofanía**: placa de espesor variable. Lo oscuro de la foto queda grueso (deja pasar poca luz)
  y lo claro queda fino, así que con una luz LED detrás se ve la foto. Espesor por defecto de
  0,8 mm (claro) a 3,2 mm (oscuro), con marco de espesor máximo. Formas: las mismas de siempre.
  Se imprime con capa de 0,1 mm o menos, relleno 100 %, filamento blanco o natural, y luz fría
  (el PLA se ablanda con el calor). Se puede imprimir parada o acostada. Si la foto sale espejada
  al mirarla desde el lado liso, usá "Espejar".

## Disposición del dibujo (lámpara)

- **Una sola imagen repartida por las caras** (por defecto): la luz central proyecta el dibujo por
  ángulo, así que cada cara lleva un pedazo y no se estira hacia las esquinas. "Ancho de la imagen"
  en auto respeta la proporción de la foto; subirlo la estira alrededor de la lámpara.
  Para cubrir toda la lámpara sin deformar, usá una foto panorámica (mucho más ancha que alta).
- **La misma imagen repetida en cada cara**: el modo anterior.
- Cerca de las esquinas marcadas queda una franja lisa sin dibujo (da resistencia); es más ancha
  cuanto más aguda es la esquina.

## Notas de impresión

- Grosor mínimo de línea: 0,8 mm o más con boquilla de 0,4 mm.
- Los puentes que une las islas del dibujo (el centro de una "O") son intencionales.
- El LED va en la base; la parte superior queda abierta.
- El botón SVG descarga el dibujo (líneas con puentes) por si lo querés usar en otro generador.
