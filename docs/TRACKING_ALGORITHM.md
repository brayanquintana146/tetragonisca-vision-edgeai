# Algoritmo de seguimiento y conteo

Este documento explica cómo se sigue a cada abeja de una imagen a la siguiente y cómo se decide qué es una entrada y qué es una salida. También guarda los resultados de desarrollo de cada regla: con qué video se diseñó, cuánto mejoró y qué se descartó. Para usar el programa basta con la [guía de parámetros](GUIA_PARAMETROS.md).

## Las reglas en una tabla

Cada regla nació de un error concreto visto en un video. La configuración recomendada usa las cinco primeras. La última se agrega en colmenas que el modelo no conoce.

| Regla | Opción | Error que corrige |
| :--- | :--- | :--- |
| [Contador híbrido](#contador-híbrido---counter-hibrido-srccounterpybeecounterhybrid) | `--counter hibrido` | Un recorrido largo que se pega a una guardiana y salta a otra abeja pierde las salidas |
| [Salidas fugaces](#salidas-fugaces---flash-exits-srccounterpyflashexits) | `--flash-exits` | La abeja que despega se ve solo 1 o 2 imágenes, borrosa, y no llega a tener recorrido |
| [Boca de la piquera](#boca-de-la-piquera---core) | `--core`, `--cancel-s` | Las guardianas que revolotean cruzan el borde del círculo sin entrar a la boca |
| [Puntos quietos](#puntos-quietos---static-s) | `--static-s` | Una sombra fija que el detector ve a ratos parece una abeja que despega |
| [Puntos fijos repetidos](#puntos-fijos-repetidos---rep-s) | `--rep-s` | Un punto del fondo que se enciende una y otra vez en el mismo sitio |
| [Manchas fijas del fondo](#manchas-fijas-del-fondo---in-max-age---in-park-s---park-s) | `--in-max-age`, `--in-park-s`, `--park-s` | Una mancha que el tracker sigue como abeja quieta y que "entra" al saltar a una abeja real |

El sistema tiene dos versiones del tracker: **v2** (por defecto, `--tracker v2`) y **v1** (`--tracker v1`, EuTrack, descrito al final). v2 nació porque v1 dejaba de contar las salidas cuando la entrada era una webcam y no el archivo de video.

## Tracker v2: independiente de la resolución y de los FPS

### Por qué v1 fallaba con la webcam
Los parámetros de v1 estaban fijados en **píxeles de un video 1920×1080** y en **frames de un video a 60 fps**. Con una webcam a 640×480 procesada a pocos FPS reales:

| Parámetro v1 | Pensado para 1080p @60 | Efecto en 640×480 @15 |
| :--- | :--- | :--- |
| `merge_radius = 60 px` | ~1 abeja | Fusiona varias abejas de la piquera en un solo punto |
| `max_distance = 250 px` | 13% del ancho | 40% del ancho: los IDs saltan entre abejas lejanas |
| `max_disappeared = 20 frames` | 0.33 s | 1.3 s de "fantasmas" que roban detecciones nuevas |
| `history_len >= 5` para inferir | 0.08 s | 0.33 s: una salida rápida nunca llega a 5 frames |

Además, el umbral `max_distance` se aplicaba **después** del Algoritmo Húngaro. Por eso, pares imposibles podían desplazar a pares válidos en la asignación.

### Qué cambia en v2 (`src/tracker.py::BeeTracker`, `src/counter.py::BeeCounterV2`)
1. **Unidades físicas:** todas las distancias se expresan en radios de la ROI y los tiempos en segundos (con el `dt` real entre frames). Los mismos parámetros sirven en 1080p y en 640×480, a 60 fps o a 10 fps.
2. **Filtro de Kalman de velocidad constante:** reemplaza el suavizado exponencial, que se quedaba atrás cuando la abeja aceleraba. La incertidumbre del filtro crece mientras la abeja no se ve.
3. **Gating antes del Húngaro:** cada track solo compite por las detecciones dentro de su ventana, de 3σ de su predicción (limitada a 0.35–1.2 radios).
4. **Tracks tentativos:** una detección aislada (reflejo, ruido de la pantalla) necesita 2 detecciones para convertirse en un ID.
5. **Doble umbral:** una detección débil (≥ 0.35, `--assoc-threshold`, típica de una abeja borrosa) puede continuar un track existente. Solo una fuerte crea uno nuevo (`--threshold`: 0.55 por defecto, 0.7 en la configuración recomendada).
6. **Conteo origen-destino:** una salida es un track que **nació dentro** de la ROI y **terminó fuera**, y una entrada es lo contrario. Si FOMO pierde la abeja al despegar o la detecta recién al aterrizar, se proyecta su posición con la velocidad del Kalman durante 0.25 s. Las guardianas que oscilan en el borde nacen y mueren del mismo lado, así que no cuentan.
7. **Captura en vivo:** la cámara se lee en un hilo aparte y siempre se procesa el frame más reciente, con su hora real de captura. Así no se acumulan frames viejos en el buffer.

### Contador híbrido (`--counter hibrido`, `src/counter.py::BeeCounterHybrid`)

**Problema de `BeeCounterV2`:** cuenta como máximo un evento por track. En la piquera hay tracks que duran 10–20 s: se quedan pegados a una guardiana y saltan a la abeja que despega. Cuando esa abeja sale, el track ya contó algo o termina dentro de la ROI, y la salida se pierde.

**Solución:**
- **Salidas por cruce (`BeeCounterCross`):** cada track lleva su lado actual (dentro/fuera, con histéresis de 0.15 r). Cada paso de dentro a fuera es una salida candidata. Si el track vuelve a cruzar antes de `--cancel-s` (0.5 s), se anulan los dos cruces: es una abeja que se asomó. Al cerrarse el track se proyecta su posición con la velocidad del Kalman, solo si va a más de `--proj-min-speed` (1.5 r/s).
- **Entradas como `BeeCounterV2`:** una por track y sin proyectar hacia atrás el nacimiento. Contar cada cruce hacia dentro sumaba entradas falsas de guardianas que caminan por el borde.

![El mismo recorrido de 15 s con el contador v2 y con el híbrido](img/regla_contador_hibrido.jpg)

Un recorrido real del `0040-1` (ID 6) que dura 15 s: una guardiana que vuela alrededor de la piquera y al final despega. Las flechas marcan las dos veces que cruza el círculo amarillo hacia fuera. A los 9.1 s (naranja) sale sin haber pasado por la boca y regresa: no es una salida. A los 14.9 s (azul) sale desde la boca y se va: es la salida real. El contador v2 suma una salida en cuanto la abeja cruza el borde por primera vez, así que cuenta la falsa de los 9.1 s y ya no cuenta la real. El híbrido revisa cada cruce y, con `--core 0.5`, solo cuenta el que viene de la boca (círculo magenta, ver [Boca de la piquera](#boca-de-la-piquera---core)).

**Ajustes del tracker que lo acompañan:**
- `--max-gate 0.6`: un track confirmado solo acepta detecciones a menos de 0.6 radios de su predicción, así salta menos entre abejas vecinas.
- `--max-gate-tentative 1.2`: un track nuevo puede enlazar saltos grandes de una abeja en vuelo rápido.
- `--accel-std 80`: el Kalman acepta aceleraciones bruscas, como las de un despegue.

Esos fueron los valores del primer ajuste. La configuración recomendada actual usa `--max-gate 0.9 --accel-std 260`, elegidos junto con `--flash-exits` ([GUIA_PARAMETROS.md](GUIA_PARAMETROS.md)). Los valores por defecto de `main.py` no cambian (`--counter v2`, `--max-gate 1.2`, `--accel-std 40`).

### Salidas fugaces (`--flash-exits`, `src/counter.py::FlashExits`)

**Problema:** al revisar una por una las 78 salidas del `0040-1` con el modelo 480, la abeja que despega aparece como una mancha borrosa fuera de la piquera en solo 1–2 frames, a unos 250 px entre uno y otro. El tracker pide dos detecciones seguidas con confianza ≥ `--threshold` para crear un ID, así que esa salida no se contaba. Además, 43 de las 80 salidas contadas eran falsas, sobre todo por proyectar fuera de la ROI tracks que se pierden cerca del borde.

**Regla:**
1. Una detección fuera de la ROI (hasta 1.5 escalas del tracker más allá del borde) que no está a menos de 0.4 escalas de una abeja rastreada en ese frame es candidata. La escala es `--track-scale`, o el radio de la ROI si no se da.
2. Las candidatas se enlazan en trazos (hasta 0.04 s entre una y otra, hasta 84 escalas/s).
3. Un trazo de 3 detecciones o menos que no se acerca a la piquera es una salida, con el tiempo y la posición de su primera detección.
4. No cuenta si hubo una abeja rastreada fuera de la ROI cerca de ahí (0.6 escalas) en los últimos 0.5 s: es una abeja que ya andaba volando, como una guardiana que revolotea.
5. Se descarta si el contador de cruces ya contó una salida a menos de 0.4 s y 40°. Por eso cada salida se decide 1.5 s después.
6. Con esta opción se apaga la proyección de las salidas al cerrarse un track.

![Una salida fugaz: la abeja que despega se ve en 2 imágenes](img/regla_salidas_fugaces.jpg)

Cuatro imágenes seguidas del `0040-1` (segundo 13.9). La abeja despega de la boca y en las dos imágenes siguientes es una mancha borrosa fuera del círculo, que avanza unos 170 y 210 px. El tracker la esperaba cerca de la piquera (cruz azul) y la segunda detección cae fuera de su ventana de búsqueda, así que nunca llega a ser un ID. `--flash-exits` toma esas dos detecciones sueltas como un trazo y cuenta una salida. Con la configuración recomendada, 27 de las 45 salidas bien contadas del `0040-1` vienen de esta regla.

**Resultado** (minuto completo del `0040-1`, modelo 480, medición estricta, mismos ajustes del tracker):

| | Bien / contadas | Reales | F1 | F1 azar |
|---|---|---|---|---|
| Sin `--flash-exits` | 37 / 80 | 78 | 0.47 | 0.27 |
| Con `--flash-exits` | 48 / 61 | 78 | 0.69 | 0.39 |
| Con `--flash-exits --core 0.5 --cancel-s 1.0` | 46 / 49 | 78 | 0.72 | 0.40 |

Con `--flash-exits` solo, las entradas no cambian (F1 0.87); con `--core 0.5` bajan a 0.84 (29 bien de 33 contadas). Con las detecciones del modelo v4, `--flash-exits` sube las salidas de 0.52 a 0.58. La regla se diseñó con este mismo minuto y a 60 fps: falta confirmarla con otro video anotado y revisar `max_hits` y `max_gap_s` si la cámara en vivo trabaja a 30 fps.

### Boca de la piquera (`--core`)

**Problema:** en el `0031-2` (colmena 003) hay guardianas que vuelan frente al tubo y cruzan el borde del círculo una y otra vez. Cada cruce hacia fuera contaba como salida.

**Regla:** con `--core 0.5`, una salida solo cuenta si la abeja pasó por el centro de la ROI (la mitad del radio, la boca de la piquera) desde su salida anterior. Una entrada solo cuenta si la abeja llega a ese centro; mientras no llega, la entrada queda en espera, y se descarta si el track se cierra antes. La guardiana que revolotea cruza el borde pero no llega a la boca. Va junto con `--cancel-s 1.0`: si una abeja sale y vuelve a entrar en menos de 1 s, no cuenta ninguno de los dos cruces.

En el `0040-1`, `--core 0.5 --cancel-s 1.0` baja las salidas falsas de 13 a 3. Con `--core 0.3` casi no se cuentan entradas (3 de 36), porque en ese video las abejas no se ven justo en el centro.

![Una guardiana que no llega a la boca y una abeja que sí sale](img/regla_boca_piquera.jpg)

Dos recorridos reales del `0040-1`. La guardiana (naranja, ID 131) vuela 15 s frente al borde derecho y lo cruza hacia fuera varias veces: sin `--core` eran 3 salidas falsas (X). Nunca llega a la boca (círculo magenta), así que con `--core 0.5` no cuenta ninguna. La abeja que sale (rojo, ID 29) pasa por la boca y cuenta en los dos casos.

### Puntos quietos (`--static-s`)

**Problema:** en el `0020-1` (colmena 002, que el modelo nunca vio) 36 de 43 salidas salían del cuerpo del tubo, y 24 del mismo píxel. Ahí hay una sombra que FOMO ve como abeja en algunos frames. Pasaban dos cosas: `--flash-exits` tomaba cada reaparición de la sombra como un despegue, y cuando el tracker perdía a una abeja en la boca, saltaba a la sombra y cruzaba el borde.

**Regla:** con `--static-s 2`, una salida (de un cruce o fugaz) no cuenta si a menos de 0.1 escalas de su punto ya hubo una detección entre 2 s y 0.1 s antes. Una abeja que se va no sale de donde ya había algo. Está en `BeeCounterHybrid._static` y necesita las detecciones del frame, o sea `--flash-exits`.

| Salidas | Sin | Con `--static-s 2` | *Pseudo* |
| :--- | :---: | :---: | :---: |
| `0040-1` (F1 OUT) | 49 (0.72) | 47 (0.72) | 85 |
| `0031-2` | 31 | 25 | 21 |
| `00517-18` | 22 | 18 | 16 |
| `0020-1` | 43 | 16 | 7 |

Las entradas no cambian. La regla se creó mirando el `0020-1`, así que ese video ya no es una prueba ciega de ella.

![Las 43 salidas del 0020-1 sin reglas y cuáles quitan --static-s y --rep-s](img/regla_puntos_quietos.jpg)

Las 43 salidas que se contaban en el `0020-1` sin `--static-s` ni `--rep-s`, cada una en el punto donde se contó (las que caen en el mismo sitio se dibujan juntas en un racimo). 23 salían de una sombra bajo el tubo que FOMO ve como abeja en 292 de los 3596 frames. `--static-s 2` quita 27 (X naranja) y [`--rep-s 60`](#puntos-fijos-repetidos---rep-s) otras 7 (cuadrados magenta). Quedan 9; el conteo de referencia del paper (*Pseudo*) da 7.

### Puntos fijos repetidos (`--rep-s`)

**Problema:** con un modelo que nunca vio la colmena (v7 en la 005), FOMO confunde puntos fijos del fondo con abejas. Cada punto se enciende 1–3 frames, siempre en el mismo sitio y con más de 2 s entre una vez y otra. `--static-s 2` no lo filtra y `--flash-exits` cuenta una salida cada vez: en el `00517-18`, 18 de 26 salidas fugaces salían de 4 puntos.

**Regla:** con `--rep-s 60`, cada trazo fuera de la ROI que no se movió de su sitio (menos de 0.1 escalas) deja una marca ahí. Un trazo quieto de 2 frames o más vale 2 marcas. Una salida fugaz no cuenta si:
- en su punto hay 2 marcas o más (`--rep-k`) de otros momentos dentro de los últimos 60 s, o
- su propio trazo estuvo quieto 2 frames o más.

Una abeja que despega no repite el sitio ni se queda quieta. La regla está en `FlashExits`, se aprende del propio video y no usa fotos del fondo. No se aplica a las salidas por cruce: ahí quitaba una salida real del `0040-1`. Las entradas no cambian.

**Cómo se eligió (7 oct 2026):** solo con el `0040-1` y el `0031-2` (colmenas conocidas) y con puntos falsos inyectados en las detecciones del `0040-1` (4 puntos, ~8 parpadeos por minuto cada uno, 10 semillas). No se usó ningún video de la 005 ni de la 002.

| Desarrollo | Sin | Con `--rep-s 60` |
| :--- | :---: | :---: |
| `0040-1`, v7: salidas bien / contadas, F1 (azar) | 45 / 50, 0.70 (0.34) | 45 / 50, 0.70 (0.34) |
| `0040-1`, v5: salidas bien / contadas, F1 (azar) | 45 / 47, 0.72 (0.39) | 45 / 46, 0.73 (0.38) |
| `0031-2`, v7: salidas (*Pseudo* 21) | 23 | 19 |
| `0031-2`, v5: salidas (*Pseudo* 21) | 25 | 25 |
| `0040-1`, v7 + puntos inyectados: salidas falsas | 25.6 | 9.0 |

Con `--rep-k 1` se pierden 4 salidas reales del `0040-1`, por eso se piden 2 marcas. Las dos primeras veces que un punto se enciende un solo frame todavía cuentan.

**Colmena 005 con v7 (nunca la vio), salidas:**

| Video | Tipo | Sin | Con `--rep-s 60` | v5 (vio la 005) | *Pseudo* |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `0055-6` | primera corrida, sin referencia | 23 | 12 | 12 | – |
| `00511-12` | primera corrida, sin referencia | 15 | 11 | 14 | – |
| `00521-22` | primera corrida, sin referencia | 26 | 22 | 20 | – |
| `00517-18` | desarrollo | 34 | 16 | 19 | 16 |

En esos videos la regla no cambia las salidas de v5, salvo en el `00517-18` (19 → 18). En el `0020-1` (colmena 002, desarrollo, *Pseudo* 7): v7 9 → 8 y v5 16 → 9.

**Conteo a mano del `00511-12` (7 oct 2026):** 23 entradas y 13 salidas. Los eventos del programa estaban guardados antes de ese conteo. Con v7, las salidas pasan de 7 bien / 15 contadas (F1 0.50, azar 0.12) a 7 / 11 (F1 0.58, azar 0.14): la regla quita 4 falsas y ninguna real. Las entradas no cambian: 19 / 29 (F1 0.73, azar 0.14). v5, que vio la 005, da 19 / 20 (0.88) y 11 / 14 (0.81).

**Límites:** los otros dos videos nuevos no tienen conteo de referencia, así que son totales y no aciertos. La memoria de 60 s solo se probó con videos de un minuto.

### Manchas fijas del fondo (`--in-max-age`, `--in-park-s`, `--park-s`)

**Problema:** en una colmena que el modelo no conoce, algunas manchas del fondo se detectan como abeja casi todo el tiempo y el tracker las sigue como abejas quietas. Pasan dos cosas:
- Cuando una abeja aparece en la piquera, el track de la mancha salta a ella y el contador ve una entrada que no existió.
- La mancha cuenta como "abeja que ya andaba por ahí" y tapa los despegues que pasan cerca (reglas 1 y 4 de `--flash-exits`).

En el `00511-12`, v7 contaba 10 entradas falsas de 29 y perdía 6 de 13 salidas. La falla se reprodujo sin tocar la 005: con 4 manchas fijas inyectadas en las detecciones del `0040-1` aparecen ~10 entradas falsas y se pierden ~7 salidas reales; y el modelo del primer commit del repo, que no conocía la colmena 003, cuenta 47 entradas en el `0031-2` donde hay 37.

**Reglas:**
- `--in-max-age 3`: una entrada solo cuenta si el track nació hace 3 s o menos. La abeja que entra lo hace enseguida (en el `0040-1`, la más lenta tarda 1.7 s). Un track viejo que "entra" es una guardiana o una mancha.
- `--in-park-s 0.15`: una entrada no cuenta si el track estuvo quieto fuera de la ROI (menos de 0.15 escalas) 0.15 s o más justo antes de entrar. Es una mancha que salta a una abeja.
- `--park-s 0.9`: un track quieto 0.9 s o más fuera de la ROI (menos de 0.1 escalas, `BeeTracker.is_parked`) es un track estacionado. Solo tapa su propio sitio, no cuenta para la regla 4 y un trazo quieto no se enlaza con una detección lejana.

![Una mancha del borde del tubo que salta a una abeja y cuenta una entrada falsa](img/regla_manchas_fijas.jpg)

Una entrada falsa del `00511-12` con v7, que nunca vio la colmena 005. Una mancha oscura del borde del tubo, justo fuera del círculo: ahí no hay ninguna abeja, pero v7 la confunde con una a ratos durante todo el video, y el tracker la sigue como si fuera una abeja quieta (track 46). Cuando una abeja sale por la boca, el track salta a ella y el contador ve algo que llegó de fuera a la boca. Con `--in-park-s 0.15` esa entrada no cuenta, porque el track estuvo quieto fuera del círculo 0.42 s justo antes de entrar. En esta corrida (Linux, `--roi-x 1075 --roi-y 640 --roi-r 100 --track-scale 220`), `--in-park-s` quita 2 entradas falsas como esta y 1 real.

**Cómo se eligieron (7 oct 2026):** con el `0040-1` y el `0031-2`, los dos contados a mano, y con manchas inyectadas en el `0040-1` (6 semillas). "Antes" ya incluye `--rep-s 60`. Cada celda es bien / contadas y F1.

| Video | Modelo | Entradas antes | Entradas después | Salidas antes | Salidas después |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `0040-1` | v7 | 25 / 32, 0.74 | igual | 45 / 50, 0.70 | igual |
| `0040-1` | v5 | 29 / 33, 0.84 | igual | 45 / 46, 0.73 | igual |
| `0031-2` | v7 | 20 / 36, 0.55 | 20 / 30, 0.60 | 10 / 19, 0.54 | igual |
| `0031-2` | v5 | 29 / 40, 0.75 | 29 / 35, 0.81 | 14 / 25, 0.65 | igual |
| `0031-2` | primer commit (no conocía la 003) | 23 / 47, 0.55 | 20 / 32, 0.58 | 4 / 18, 0.22 | 5 / 22, 0.25 |

Con 4 manchas inyectadas en el `0040-1` (v7; sin manchas hay 7 entradas falsas y 45 salidas bien):

| Manchas | Entradas falsas antes | después | Salidas bien antes | después |
| :--- | :---: | :---: | :---: | :---: |
| Parpadean (70% del tiempo) | 18.0 | 6.8 | 38.2 | 39.5 |
| Fijas (95% del tiempo) | 9.2 | 6.5 | 35.7 | 39.7 |

**Descartado:**
- Quitar las detecciones de los puntos quietos antes del tracker: parte los tracks de las guardianas que revolotean (en el `0031-2`, v7 pasa de 36 a 45 entradas contadas).
- Achicar la ventana de asociación de los tracks estacionados: el modelo que no conocía la 003 pierde entre 5 y 9 entradas reales del `0031-2`.

**Límites:** las salidas perdidas por manchas solo se recuperan en parte. El `0031-2` muestra que v7 es peor que v5 también en una colmena que los dos conocen (entradas 0.60 contra 0.81), así que no toda su desventaja en la 005 viene de no conocerla.

### Examen a ciegas en la colmena 005 (7 oct 2026)

Videos `0056-7` y `00519-20`, nunca usados antes, contados a mano (31 entradas y 33 salidas en total). Las reglas se congelaron en el commit `cfe0bdc` antes de correr; se corrió una sola vez y el conteo a mano se abrió después. Zona de entrada elegida del primer cuadro (`--roi-r 100 --track-scale 220 --core 0.5`). Medición estricta, los dos videos sumados. Cada celda es bien / contadas y F1. El F1 al azar va de 0.01 a 0.28 según el video.

**Resultado oficial** (la configuración congelada: recomendada del 5 oct + `--rep-s 60 --in-max-age 3 --in-park-s 0.15 --park-s 0.9`):

| Modelo | Entradas (de 31) | Salidas (de 33) |
| :--- | :---: | :---: |
| **v7 (nunca vio la 005)** | 21 / 23, **0.78** | 20 / 28, **0.66** |
| v8 (v7 + fotos del fondo) | 24 / 25, 0.86 | 17 / 26, 0.58 |
| v5 (vio la 005) | 25 / 28, 0.85 | 23 / 27, 0.77 |

- Lo que se puede afirmar: sin fotos del fondo, v7 saca F1 0.78 en entradas y 0.66 en salidas en una colmena que nunca vio. El modelo que sí la conoce, con las mismas reglas, saca 0.85 y 0.77.
- Examen único: los errores de estos dos videos no se analizaron uno por uno, para que sirvan otra vez con un modelo reentrenado.
- Son dos minutos y 64 eventos: uno o dos eventos mueven el F1 unos 0.03.

**Análisis por partes (no es el resultado oficial).** Sirve solo para ver qué aportó cada regla; elegir la mejor fila después de ver el examen sería seleccionar con el propio examen.

| Modelo | Configuración | Entradas (de 31) | Salidas (de 33) |
| :--- | :--- | :---: | :---: |
| v7 | recomendada del 5 oct | 24 / 33, 0.75 | 19 / 35, 0.56 |
| v7 | + `--rep-s 60` | 24 / 33, 0.75 | 20 / 24, 0.70 |
| v8 | recomendada del 5 oct | 24 / 32, 0.76 | 18 / 45, 0.46 |
| v5 | recomendada del 5 oct | 27 / 30, 0.89 | 23 / 26, 0.78 |

- `--rep-s 60` le quita a v7 12 salidas falsas (de 16 a 4) y no pierde ninguna real.
- Las reglas de entradas (`--in-max-age`, `--in-park-s`) le quitan a v7 7 entradas falsas de 9, pero también 3 reales de 24. Ayudan al modelo que no conoce la colmena (v7 y v8) y le restan un poco a v5.
- `--park-s` no recuperó ninguna salida y agregó 4 falsas a v7. Quitarla parece mejor, pero esa conclusión sale de mirar el examen: es desarrollo. La versión sin `--park-s` necesita otro examen a ciegas antes de poder citarla.

### Escala del tracker (`--track-scale`)

El tracker mide todas sus distancias en múltiplos de una escala: cuánto puede moverse una abeja entre frames (`--max-gate`), qué tan cerca deben estar dos celdas de FOMO para ser una sola abeja (0.25 escalas) y dónde busca `--flash-exits`. Por defecto la escala es el radio de la ROI.

En el `0031-2` el círculo tiene que ser chico (radio 100) para que las guardianas queden fuera. Con escala 100, una abeja se partía en dos detecciones (las celdas se fusionaban solo a menos de 25 px) y el conteo se disparaba. `--track-scale 220` separa las dos cosas: el círculo decide dónde se cuenta y la escala decide cómo se sigue a la abeja. La escala depende del tamaño de la abeja en el video; 220 sirve cuando las abejas se ven como en el `0040-1`.

### Resultados en el `0031-2`

Solo hay totales de referencia (*Pseudo* del paper de Leocádio et al.: 21 salidas, 32 entradas), así que no se mide F1. Con `--roi-x 855 --roi-y 465 --roi-r 100 --track-scale 220`:

| Configuración | Salidas | Entradas |
| :--- | :---: | :---: |
| *Pseudo* (paper) | 21 | 32 |
| ByteTrack / EuTrack (paper) | 73 / 100 | 76 / 121 |
| `--flash-exits` | 54 | 51 |
| `--flash-exits --core 0.5` | 47 | 40 |
| `--flash-exits --core 0.5 --cancel-s 1.0` + filtro de abejas que ya volaban (regla 4 de arriba) | 31 | 40 |

Los ajustes se eligieron mirando los dos videos a la vez, y se descartó cualquiera que empeorara el `0040-1`. Aun así, hace falta un tercer video para confirmarlos.

### Cómo se evalúa el conteo

Se compara evento por evento contra `data/gt_0040-1.csv` con `bench/compare_events.py`. Hay dos cuidados importantes:

1. **Medición estricta:** `--tol 0.5 --max-angle 40`. Con ±1 s y solo por tiempo, eventos al azar a la misma tasa ya dan F1 ≈ 0.65 en salidas, porque hay ~1.3 salidas por segundo. En los eventos acertados de verdad, la diferencia de tiempo mediana es de 0.02 s.
2. **Comparar con el azar:** la columna *F1 azar* desplaza en el tiempo los mismos eventos del tracker. Un ajuste solo cuenta si mejora claramente sobre ella.

**Resultado con el modelo v4 + `--crop-roi`** (30–60 s, medición estricta, detecciones del PC):

| Contador | F1 IN (azar) | Salidas acertadas | F1 OUT (azar) |
| :--- | :---: | :---: | :---: |
| `v2` por defecto | 0.64 (0.26) | 6 de 38 | 0.22 (0.15) |
| `hibrido` + ajustes de arriba | 0.58 (0.23) | 18 de 38 | 0.46 (0.26) |

**Límite actual:** se barrieron más de 150 combinaciones (`--max-gate`, `--max-gate-tentative`, `--accel-std`, `--cancel-s`, `--proj-min-speed`, umbral de nacimiento), sobre las detecciones del PC y de Linux y con ruido simulado. El F1 de salidas no supera ~0.5–0.6. Solo `--accel-std 260 --max-gate-tentative 1.0` sube las entradas, de 0.58 a ~0.8 en 30–60 s, pero cuenta 58 salidas donde hay 38. Ese análisis (4 oct) buscaba en los parámetros del tracker. El 5 oct se vio que muchas salidas sí se detectan, pero solo en 1–2 frames; `--flash-exits` (arriba) las recupera.

**Herramientas:**
- `bench/dump_detections.py`: guarda las detecciones crudas por frame en un `.json.gz`.
- `bench/replay_detections.py`: corre el tracker y el contador sobre ese archivo en segundos, con los mismos flags que `main.py`.

### Resultados en el banco de pruebas (`bench/`)
Se usan las detecciones reales de FOMO sobre `0040-1.mp4` y una simulación de webcam 640×480 filmando un monitor.

> **Corrección:** esta tabla se calculó contra 42 IN / 42 OUT, que salió de una lectura equivocada del paper. La columna RD de su Tabla 1 es la salida de sus algoritmos, no un conteo real. La referencia publicada es *Pseudo*: **42 IN / 85 OUT**, y probablemente incluye cruces de guardianas. Además, entre PC y Raspberry Pi solo ~55-65% de los eventos coinciden. La tabla sirve para comparar la robustez de v1 y v2 ante resolución y FPS, **no** como medida de exactitud. La exactitud se medirá evento por evento contra una anotación manual (`tools/anotar_eventos.py` + `bench/compare_events.py`).

```
Referencia de campo: 42 IN / 42 OUT. Promedio ± desv. sobre fases del submuestreo.
Escenario                    | v1:    IN          OUT       err | v2:    IN          OUT       err
video 1080p @60              | v1:  39.0±0.0  53.0±0.0  14.0 | v2:  40.0±0.0  42.0±0.0   2.0
video 1080p @30 (skip2)      | v1:  35.0±0.0  26.0±2.0  23.0 | v2:  38.0±4.0  36.0±3.0  10.0
webcam 640x480 @15           | v1:   6.5±1.5   4.5±2.5  73.0 | v2:  39.5±0.5  38.0±2.0   6.5
webcam @15 + jitter 25%      | v1:   5.7±1.0   4.3±1.0  74.0 | v2:  37.6±5.5  47.1±5.2  12.5
webcam @10                   | v1:   4.3±1.2   5.3±1.7  74.3 | v2:  38.7±2.4  63.0±4.2  24.3
webcam oscura @7.5           | v1:   2.5±0.5   5.0±1.0  76.5 | v2:  29.0±0.0  64.5±4.5  35.5
Error medio total (|IN-42|+|OUT-42|): v1=335, v2=91
```

**Limitaciones:**
- Los parámetros por defecto de v2 se ajustaron sobre este mismo video, así que hay riesgo de sobreajuste. Hay que validarlos con grabaciones reales de la cámara.
- Por debajo de ~10 fps efectivos las salidas se sobrecuentan. Una abeja que despega queda en 0–1 frames y la dirección se vuelve ambigua. La recomendación es mantener ≥ 15 fps efectivos.

---

## Versión anterior: tracker v1 (EuTrack)

Se conserva para comparar (`--tracker v1`) y porque el banco de pruebas de arriba la usa como referencia. El tracker v2 la reemplazó por los problemas descritos al inicio.

El análisis del flujo de abejas en la piquera de *Tetragonisca angustula* presenta desafíos únicos para la visión por computadora: las abejas se cruzan constantemente a altas velocidades, oscilan o revolotean en la entrada sin decidirse a salir, y pueden aparecer borrosas debido a la limitación de cuadros por segundo de la cámara.

Para abordar esto, el sistema implementa un **Pipeline de Seguimiento y Conteo Adaptativo**.

### 1. Algoritmo de Asociación Global (Algoritmo Húngaro)
El principal problema al rastrear enjambres es el "ID Switching" (intercambio de identidades). Los enfoques que emparejan los centroides más cercanos por distancia euclidiana presentan limitaciones cuando dos o más abejas se cruzan, intercambiando las identidades y afectando las trayectorias.

Para resolver esto, se utiliza el **Algoritmo Húngaro** (`scipy.optimize.linear_sum_assignment`). Este algoritmo analiza una matriz de distancias globales entre todas las posiciones predichas y las nuevas detecciones en cada fotograma. En lugar de buscar la solución más óptima para la primera abeja, encuentra la asignación matemática que minimiza la distancia total del sistema, garantizando que los cruces y aglomeraciones no rompan las trayectorias individuales.

### 2. Cinemática Predictiva y Suavizado Adaptativo
Debido a la velocidad del vuelo de las Jataí, las detecciones por fotograma pueden estar muy distanciadas.

- **Predicción Vectorial de Velocidad:** Cuando FOMO falla en detectar una abeja durante uno o más fotogramas (micro-oclusión o desenfoque por movimiento rápido), el rastreador no congela su posición. En su lugar, avanza la posición esperada utilizando el último vector de velocidad válido conocido.
- **Amortiguación Fuerte:** Si una abeja desaparece repentinamente (ej. entra rápido al tubo), su velocidad predictiva se amortigua (se reduce al 40% en cada frame fantasma). Esto evita que el tracker "proyecte" trayectorias erróneas fuera del campo visual.
- **Suavizado Adaptativo (Alpha):** La interpolación entre la predicción y la nueva detección varía según la velocidad real de la abeja. Si la abeja camina lento, el suavizado es alto (trayectorias firmes); si vuela rápido, el suavizado es bajo (el tracker reacciona rápido para no quedarse atrás de la detección visual).

### 3. Lógica de Conteo Anti-Oscilaciones (Regla de Evento Único)
Las abejas guardianas y forrajeras suelen exhibir patrones de vuelo oscilatorio en el borde del ROI (Region of Interest). Cruzan la línea hacia afuera y hacia adentro repetidamente antes de decidir volar o aterrizar, inflando artificialmente los sistemas de conteo tradicionales.

Para neutralizar este fenómeno, se aplica una **lógica de bloqueo por ID**:
- Existe un conjunto en memoria de estado definitivo (`self.counted = set()`).
- En cuanto un ID registrado cruza la línea por primera vez (ya sea de adentro hacia afuera o viceversa), se incrementa el contador correspondiente y el ID queda registrado permanentemente.
- Cualquier cruce posterior de esa misma abeja a lo largo del límite, sin importar si cambia de dirección, **se ignora por completo**. Solo un desplazamiento continuo, la pérdida total de visibilidad y el reingreso eventual con un nuevo ID restablecerá la posibilidad de un nuevo conteo.

### 4. Conteo Inferido Vectorialmente para Vuelos Veloces
Las Jataí que salen de la colmena suelen acelerar muy rápido desde el tubo hasta fuera del campo de visión. FOMO logra detectarlas en la base del ROI, pero a menudo se pierden antes de que su centroide cruce visiblemente la línea límite, perdiendo un conteo de "SALIDA (OUT)".

El sistema incorpora un **Conteo Inferido por Desaparición**:
- Cuando una abeja cruza el umbral de `max_disappeared` y el tracker la elimina oficialmente, se revisa su último instante *activo*.
- Si la trayectoria duró lo suficiente para descartar ruido temporal (`history_len >= 5`) y nunca fue contabilizada de forma directa por cruce visible, se examina su vector de velocidad final.
- Si el vector de velocidad apunta matemáticamente **hacia afuera** de la circunferencia del ROI en el momento de desaparecer, el sistema infiere un cruce exitoso e incrementa las Salidas (OUT). Lo mismo se aplica a las entradas en ángulo ciego (IN).
