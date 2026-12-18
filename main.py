import argparse
import csv
import os
import signal
import sys
import threading
import time
import cv2
import numpy as np

# Importación de Google LiteRT (ai-edge-litert) con respaldos dinámicos
try:
    import ai_edge_litert.interpreter as tflite
except ImportError:
    try:
        # pyrefly: ignore [missing-import]
        import tflite_runtime.interpreter as tflite
    except ImportError:
        # Windows/PC: LiteRT y tflite_runtime no tienen ruedas para Windows; se usa TensorFlow
        # pyrefly: ignore [missing-import]
        import tensorflow as _tf
        tflite = _tf.lite

from src.counter import BeeCounter, BeeCounterV2, BeeCounterHybrid
from src.tracker import EuTrack, BeeTracker
from src.detection import cluster_centroids
from src.dashboard import Dashboard


def draw_hud(frame, counts):
    """
    Dibuja el tablero de entradas y salidas en la esquina superior izquierda.

    El texto es el doble de grande que antes para leerlo de lejos (demo, pantalla
    de la Pi). Los tamaños se escalan con la altura del frame: se ve igual en 720p
    y en 1080p.
    """
    font = cv2.FONT_HERSHEY_SIMPLEX
    k = frame.shape[0] / 1080.0                          # 1.0 en 1080p, 0.67 en 720p
    tit_s, tit_t = 1.0 * k, max(1, round(2 * k))         # título
    row_s, row_t = 1.3 * k, max(2, round(4 * k))         # "Entradas (IN) : 12"
    pad = max(6, int(20 * k))

    title = "Tetragonisca Vision EdgeAI"
    rows = [
        (f"Entradas (IN) : {counts['in']}", (0, 255, 0)),
        (f"Salidas  (OUT): {counts['out']}", (0, 0, 255)),
    ]
    (tw, th), _ = cv2.getTextSize(title, font, tit_s, tit_t)
    sizes = [cv2.getTextSize(r[0], font, row_s, row_t)[0] for r in rows]
    # Ancho fijo (con 3 dígitos) para que la caja no cambie de tamaño al contar
    (rw, rh), _ = cv2.getTextSize("Salidas  (OUT): 000", font, row_s, row_t)
    row_h = rh + pad
    box_w = max(tw, rw) + 2 * pad
    box_h = 2 * pad + th + 2 * row_h

    x0 = y0 = max(5, int(10 * k))
    overlay = frame.copy()
    cv2.rectangle(overlay, (x0, y0), (x0 + box_w, y0 + box_h), (0, 0, 0), -1)
    cv2.addWeighted(overlay, 0.6, frame, 0.4, 0, frame)

    x, y = x0 + pad, y0 + pad + th
    cv2.putText(frame, title, (x, y), font, tit_s, (255, 255, 255), tit_t)
    for text, color in rows:
        y += row_h
        cv2.putText(frame, text, (x, y), font, row_s, color, row_t)


class LatestFrameReader:
    """
    Lee la cámara en un hilo aparte y guarda solo el frame más reciente.

    Sin esto, cv2.VideoCapture entrega frames viejos del buffer cuando la
    inferencia es más lenta que la cámara: el tracker recibe imágenes con
    retraso y huecos de tiempo irregulares.
    """

    def __init__(self, cap):
        self.cap = cap
        self.lock = threading.Lock()
        self.frame, self.t, self.seq = None, None, 0
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while self.running:
            ok, f = self.cap.read()
            t = time.monotonic()
            if not ok:
                self.running = False
                break
            with self.lock:
                self.frame, self.t, self.seq = f, t, self.seq + 1

    def read(self, last_seq):
        """Espera un frame más nuevo que last_seq. Devuelve (ok, frame, t, seq)."""
        while self.running or self.seq > last_seq:
            with self.lock:
                if self.seq > last_seq:
                    return True, self.frame, self.t, self.seq
            time.sleep(0.001)
        return False, None, None, last_seq

    def stop(self):
        self.running = False
        self.thread.join(timeout=1.0)


class FOMODetector:
    """
    Detector de centroides basado en el modelo FOMO (.lite / .tflite) exportado desde Edge Impulse.
    """

    def __init__(self, model_path="models/v12_fomo_despegues2_480_int8.lite", threshold=0.6, num_threads=1,
                 crop_center=None, crop_size=None):
        self.interpreter = tflite.Interpreter(
            model_path=model_path,
            num_threads=num_threads,   # multi-core en Pi 5: usar 4
        )
        self.interpreter.allocate_tensors()

        self.input_details = self.interpreter.get_input_details()
        self.output_details = self.interpreter.get_output_details()

        # Obtener resolución de entrada requerida por FOMO (ej. 96x96 o 160x160)
        self.input_height = self.input_details[0]['shape'][1]
        self.input_width = self.input_details[0]['shape'][2]
        self.threshold = threshold
        # Si se define, se recorta un cuadrado del lado corto del frame centrado aquí (x, y),
        # igual que "Fit shortest axis" de Edge Impulse, en vez de aplastar el frame completo
        self.crop_center = crop_center
        # Lado del recorte en px (defecto: el lado corto del frame). Más chico = abejas más grandes
        # para el modelo; p. ej. 720 en la colmena 001, cuyas fotos se recortaron a 1280x720.
        self.crop_size = crop_size

    def crop_box(self, frame_w, frame_h):
        """Región (x0, y0, ancho, alto) del frame que entra al modelo."""
        if self.crop_center is None:
            return 0, 0, frame_w, frame_h
        side = min(frame_w, frame_h, self.crop_size or frame_w)
        x0 = int(np.clip(self.crop_center[0] - side // 2, 0, frame_w - side))
        y0 = int(np.clip(self.crop_center[1] - side // 2, 0, frame_h - side))
        return x0, y0, side, side

    def detect(self, frame):
        """Centroides agrupados con el método v1 (radio fijo de 60 px)."""
        return self._cluster_centroids(self.detect_raw(frame))

    def detect_raw(self, frame):
        """Celdas de FOMO sobre el umbral: lista de (cx, cy, prob) en px del frame."""
        frame_h, frame_w = frame.shape[:2]

        # 1. Preprocesamiento: recortar (opcional), redimensionar y convertir BGR a RGB
        x0, y0, crop_w, crop_h = self.crop_box(frame_w, frame_h)
        region = frame[y0:y0 + crop_h, x0:x0 + crop_w]
        resized = cv2.resize(region, (self.input_width, self.input_height))
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)

        # 2. Normalización y cuantización a INT8 [-128, 127]
        input_data = (np.expand_dims(rgb, axis=0).astype(np.int32) - 128).astype(np.int8)

        # 3. Ejecutar inferencia con LiteRT
        self.interpreter.set_tensor(self.input_details[0]['index'], input_data)
        self.interpreter.invoke()

        # 4. Obtener tensor de salida (grilla de mapa de calor de centroides)
        output_data = self.interpreter.get_tensor(self.output_details[0]['index'])

        raw_centroids = []
        # Formato de salida habitual de FOMO: [1, grid_h, grid_w, num_classes]
        if len(output_data.shape) == 4:
            grid_h, grid_w = output_data.shape[1], output_data.shape[2]
            num_classes = output_data.shape[3]

            for y in range(grid_h):
                for x in range(grid_w):
                    # Si hay más de 1 clase, la clase 1 es 'Abeja'
                    prob_int8 = output_data[0, y, x, 1] if num_classes > 1 else output_data[0, y, x, 0]
                    prob = (float(prob_int8) + 128) / 256.0
                    if prob > self.threshold:
                        # Convertir coordenada de grilla a píxel real del video original
                        cx = x0 + int((x + 0.5) * (crop_w / grid_w))
                        cy = y0 + int((y + 0.5) * (crop_h / grid_h))
                        raw_centroids.append((cx, cy, prob))

        return raw_centroids

    @staticmethod
    def _cluster_centroids(raw_centroids, merge_radius=60):
        """Agrupación v1: la de src.detection, devuelta como (x, y) enteros."""
        return [(int(x), int(y)) for x, y, _ in cluster_centroids(raw_centroids, merge_radius)]


def main():
    parser = argparse.ArgumentParser(
        description="Pipeline principal con LiteRT, EuTrack y BeeCounter"
    )
    parser.add_argument(
        "--video", type=str, required=True, help="Ruta al video (.mp4)"
    )
    parser.add_argument(
        "--model",
        type=str,
        default="models/v12_fomo_despegues2_480_int8.lite",
        help="Ruta al modelo .lite / .tflite",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="output_result.mp4",
        help="Ruta para guardar el video procesado",
    )
    parser.add_argument("--roi-x", type=int, default=900, help="Centro X de la piquera")
    parser.add_argument("--roi-y", type=int, default=640, help="Centro Y de la piquera")
    parser.add_argument("--roi-r", type=int, default=200, help="Radio de la piquera en px")
    parser.add_argument("--crop-roi", action="store_true",
                        help="Recortar un cuadrado (lado corto del frame) centrado en la ROI antes del modelo, "
                             "como 'Fit shortest axis' de Edge Impulse, en vez de aplastar el frame completo")
    parser.add_argument("--tracker", choices=["v2", "v1"], default="v2",
                        help="v2: Kalman + gating, independiente de resolución y FPS (defecto). v1: EuTrack original")
    parser.add_argument("--threshold", type=float, default=0.55, help="Umbral de confianza FOMO (v2: para crear abejas nuevas)")
    parser.add_argument("--assoc-threshold", type=float, default=0.35,
                        help="v2: umbral menor para seguir abejas ya rastreadas (detecciones borrosas)")
    parser.add_argument("--max-lost", type=float, default=0.6, help="v2: segundos sin detección antes de cerrar un track")
    parser.add_argument("--max-gate", type=float, default=1.2,
                        help="v2: distancia máxima (en radios de la ROI) para unir una detección a un track. "
                             "Menor = los tracks saltan menos entre abejas vecinas")
    parser.add_argument("--max-gate-tentative", type=float, default=None,
                        help="v2: --max-gate para tracks nuevos sin confirmar (defecto: igual a --max-gate). "
                             "Más grande = enlaza abejas en vuelo rápido")
    parser.add_argument("--counter", choices=["v2", "hibrido"], default="v2",
                        help="v2: una entrada/salida por track. hibrido: cuenta cada salida que cruza el borde "
                             "(recupera las que un track largo se tragaba) y las entradas como v2")
    parser.add_argument("--cancel-s", type=float, default=0.5,
                        help="hibrido: si una abeja cruza hacia fuera y vuelve antes de estos segundos, no cuenta")
    parser.add_argument("--proj-min-speed", type=float, default=1.5,
                        help="hibrido: velocidad mínima (radios/s) para proyectar fuera de la ROI un track que se cierra. "
                             "Mayor = menos salidas falsas y menos salidas detectadas")
    parser.add_argument("--track-scale", type=float, default=None,
                        help="v2: px que usa el tracker como unidad de distancia (defecto: --roi-r). Permite achicar "
                             "el círculo de conteo sin que el tracker parta una abeja en dos (p. ej. --roi-r 100 --track-scale 220)")
    parser.add_argument("--core", type=float, default=None,
                        help="hibrido: fracción del radio que es la boca de la piquera (p. ej. 0.5). Una salida solo cuenta "
                             "si la abeja pasó por ahí y una entrada solo si llega ahí; no cuentan las guardianas que vuelan "
                             "frente a la piquera")
    parser.add_argument("--static-s", type=float, default=None,
                        help="hibrido + --flash-exits: descarta una salida si en su punto ya había una detección en los "
                             "N segundos anteriores (sombra o abeja quieta que FOMO ve a ratos). Recomendado: 2.0")
    parser.add_argument("--rep-s", type=float, default=None,
                        help="hibrido + --flash-exits: memoria (s) de puntos fijos repetidos. Una salida fugaz no cuenta "
                             "si su punto ya se encendió --rep-k veces sin moverse (fondo que FOMO confunde con una "
                             "abeja en una colmena nueva). Recomendado: 60")
    parser.add_argument("--rep-k", type=int, default=2,
                        help="con --rep-s: marcas en el mismo punto para descartarlo (un destello quieto de 2 frames "
                             "o más vale por 2)")
    parser.add_argument("--in-max-age", type=float, default=None,
                        help="hibrido: una entrada solo cuenta si el track nació hace N segundos o menos. La abeja que "
                             "entra lo hace enseguida; un track viejo que 'entra' suele ser una guardiana o un punto "
                             "del fondo. Recomendado: 3")
    parser.add_argument("--in-park-s", type=float, default=None,
                        help="hibrido: una entrada no cuenta si el track estuvo quieto fuera de la ROI N segundos o más "
                             "justo antes de entrar (un punto del fondo que salta a una abeja). Recomendado: 0.15")
    parser.add_argument("--park-s", type=float, default=None,
                        help="hibrido + --flash-exits: un track quieto N segundos o más fuera de la ROI (mancha del "
                             "fondo) deja de tapar los despegues que pasan cerca. Valor probado: 0.9")
    parser.add_argument("--flash-exits", action="store_true",
                        help="hibrido: contar también las salidas que FOMO solo ve 1-3 frames (despegues borrosos) "
                             "y no proyectar fuera de la ROI los tracks que se cierran")
    parser.add_argument("--accel-std", type=float, default=40.0,
                        help="v2: aceleración típica de una abeja (radios/s²). Mayor = sigue mejor los despegues bruscos")
    parser.add_argument("--max-disappeared", type=int, default=20, help="v1: frames tolerados sin deteccion antes de perder ID")
    parser.add_argument("--max-distance", type=int, default=250, help="v1: distancia euclidiana maxima (px) para mantener ID")
    parser.add_argument("--cam-width", type=int, default=0, help="Ancho pedido a la cámara (0 = por defecto del driver)")
    parser.add_argument("--cam-height", type=int, default=0, help="Alto pedido a la cámara")
    parser.add_argument("--cam-fps", type=int, default=0, help="FPS pedidos a la cámara")
    parser.add_argument("--events", type=str, default=None, help="v2: CSV con cada evento IN/OUT (tiempo, id, posición)")
    parser.add_argument("--show", action="store_true", help="Mostrar ventana de OpenCV (solo PC)")
    parser.add_argument("--num-threads", type=int, default=1, help="Hilos para inferencia TFLite (4 en Pi 5)")
    parser.add_argument("--skip-frames", type=int, default=1, help="Procesar 1 de cada N frames (acelera en hardware lento)")
    parser.add_argument("--no-output", action="store_true", help="No guardar video de salida (ahorra CPU/disco en Pi)")
    parser.add_argument("--log", type=str, default=None, help="Ruta CSV para guardar log de conteo por frame")
    parser.add_argument("--dashboard", action="store_true", help="Lanzar dashboard web en :5000")
    parser.add_argument("--snapshot-every", type=int, default=0, help="Guardar frame anotado cada N frames (0=desactivado, util para verificar tracking sin --show)")
    parser.add_argument("--snapshot-dir", type=str, default="snapshots", help="Directorio donde guardar los snapshots")

    args = parser.parse_args()

    use_v2 = args.tracker == "v2"
    track_scale = args.track_scale or args.roi_r
    if args.flash_exits and not (use_v2 and args.counter == "hibrido"):
        parser.error("--flash-exits necesita --tracker v2 --counter hibrido")
    if args.static_s and not args.flash_exits:
        parser.error("--static-s necesita --flash-exits")
    if args.rep_s and not args.flash_exits:
        parser.error("--rep-s necesita --flash-exits")
    if args.park_s and not args.flash_exits:
        parser.error("--park-s necesita --flash-exits")
    if (args.in_max_age or args.in_park_s) and args.counter != "hibrido":
        parser.error("--in-max-age y --in-park-s necesitan --counter hibrido")

    # Inicializar detector FOMO con LiteRT (v2 usa un umbral bajo y filtra después)
    det_threshold = min(args.threshold, args.assoc_threshold) if use_v2 else args.threshold
    detector = FOMODetector(model_path=args.model, threshold=det_threshold, num_threads=args.num_threads,
                            crop_center=(args.roi_x, args.roi_y) if args.crop_roi else None)

    is_camera = args.video.isdigit() or args.video.startswith("/dev/video")
    video_source = int(args.video) if args.video.isdigit() else args.video
    cap = cv2.VideoCapture(video_source)
    if not cap.isOpened():
        print(f"Error: No se pudo abrir el video '{args.video}'.")
        sys.exit(1)

    if is_camera:
        # MJPG permite 30-60 fps a resoluciones altas por USB (en YUY2 la Cam Mini da 10 fps a 720p)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        if args.cam_width and args.cam_height:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.cam_width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.cam_height)
        if args.cam_fps:
            cap.set(cv2.CAP_PROP_FPS, args.cam_fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0

    # La ROI tiene que caber completa en el frame; si no, el conteo falla en silencio
    if (args.roi_x - args.roi_r < 0 or args.roi_y - args.roi_r < 0
            or args.roi_x + args.roi_r > width or args.roi_y + args.roi_r > height):
        lados = [n for n, fuera in (("la izquierda", args.roi_x - args.roi_r < 0),
                                    ("la derecha", args.roi_x + args.roi_r > width),
                                    ("arriba", args.roi_y - args.roi_r < 0),
                                    ("abajo", args.roi_y + args.roi_r > height)) if fuera]
        lados = " y por ".join(lados)
        if 2 * args.roi_r > min(width, height):
            rango = f"El radio no cabe: con este frame, --roi-r puede ser hasta {min(width, height) // 2}."
        else:
            rango = (f"Con r={args.roi_r}, --roi-x va de {args.roi_r} a {width - args.roi_r} "
                     f"y --roi-y de {args.roi_r} a {height - args.roi_r}.")
        print(f"[AVISO] La ROI (centro=({args.roi_x},{args.roi_y}), r={args.roi_r}) se sale del "
              f"frame {width}x{height} por {lados}. {rango}")

    if is_camera and args.skip_frames > 1:
        print("[AVISO] --skip-frames con cámara en vivo reduce los FPS efectivos del tracker. "
              "Con cámara se procesa siempre el frame más reciente; se ignora --skip-frames.")
        args.skip_frames = 1

    if not args.no_output:
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        out = cv2.VideoWriter(args.output, fourcc, fps, (width, height))
    else:
        out = None

    if use_v2:
        # Todas las distancias del tracker v2 se miden en radios de la ROI
        tracker = BeeTracker(scale=track_scale, max_lost_s=args.max_lost, birth_min_prob=args.threshold,
                             max_gate=args.max_gate, accel_std=args.accel_std,
                             max_gate_tentative=args.max_gate_tentative,
                             park_s=args.park_s, park_zone=(args.roi_x, args.roi_y, args.roi_r))
        if args.counter == "hibrido":
            counter = BeeCounterHybrid(roi_center=(args.roi_x, args.roi_y), roi_radius=args.roi_r,
                                       cancel_s=args.cancel_s, proj_min_speed=args.proj_min_speed,
                                       flash_exits=args.flash_exits, track_scale=track_scale,
                                       core=args.core, static_s=args.static_s,
                                       rep_s=args.rep_s, rep_k=args.rep_k,
                                       in_max_age=args.in_max_age, in_park_s=args.in_park_s)
        else:
            counter = BeeCounterV2(roi_center=(args.roi_x, args.roi_y), roi_radius=args.roi_r)
    else:
        tracker = EuTrack(max_disappeared=args.max_disappeared, max_distance=args.max_distance)
        counter = BeeCounter(roi_center=(args.roi_x, args.roi_y), roi_radius=args.roi_r)

    events_file = None
    events_writer = None
    n_events_written = 0
    if args.events and use_v2:
        events_file = open(args.events, "w", newline="", encoding="utf-8")
        events_writer = csv.writer(events_file)
        events_writer.writerow(["t_s", "evento", "id", "x", "y"])

    # Dashboard web (opcional)
    dashboard = None
    if args.dashboard:
        dashboard = Dashboard()
        dashboard.start()

    # Log CSV (opcional)
    csv_file = None
    csv_writer = None
    if args.log:
        csv_file = open(args.log, 'w', newline='', encoding='utf-8')
        csv_writer = csv.writer(csv_file)
        csv_writer.writerow(['frame', 'timestamp', 'in', 'out', 'total', 'fps_proc'])

    # Directorio de snapshots (opcional)
    if args.snapshot_every > 0:
        os.makedirs(args.snapshot_dir, exist_ok=True)

    print("=" * 60)
    print("TETRAGONISCA VISION EDGEAI - INFERENCIA LITERT + ROI COUNTER")
    print("=" * 60)
    print(f"Modelo TFLite : {args.model}")
    print(f"Video Entrada : {args.video} ({width}x{height} a {fps} FPS)")
    print(f"Piquera ROI   : Centro=({args.roi_x}, {args.roi_y}), Radio={args.roi_r} px")
    print(f"Tracker       : {'v2 (Kalman + gating, tiempo real)' if use_v2 else 'v1 (EuTrack)'}")
    cx0, cy0, cw, ch = detector.crop_box(width, height)
    print(f"Entrada modelo: {'recorte ' if args.crop_roi else 'frame completo '}"
          f"x={cx0}..{cx0 + cw}, y={cy0}..{cy0 + ch} -> {detector.input_width}x{detector.input_height}")
    print("-" * 60)
    if args.num_threads > 1:
        print(f"Hilos TFLite  : {args.num_threads} (multi-core)")
    if args.skip_frames > 1:
        print(f"Skip frames   : 1 de cada {args.skip_frames}")
    if args.no_output:
        print("Output video  : DESACTIVADO")
    if args.dashboard:
        print("Dashboard web : http://0.0.0.0:5000")
    print("-" * 60)

    frame_idx = 0
    processed_frames = 0
    total_processing_time = 0.0
    global_start_time = time.time()
    t_first = None   # hora del primer frame: no cuenta el arranque de la cámara

    t_show0 = None   # con --show y video de archivo: hora en que "empezó" la reproducción
    t_last_show = 0.0   # hora de la última imagen mostrada: la ventana se refresca como máximo a 30 veces por segundo
    if args.show:
        if sys.platform == "win32":
            # Sin esto, con la escala de pantalla de Windows (125 %, 150 %) la
            # ventana de OpenCV se ve borrosa
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass
        win_name = "Tetragonisca Vision - Inferencia y Conteo"
        cv2.namedWindow(win_name, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(win_name, min(width, 1280), min(height, 720))

    reader = LatestFrameReader(cap) if is_camera else None
    last_seq = 0
    t_start_cam = None
    counts = {"in": 0, "out": 0}

    # Ctrl+C termina el bucle y muestra el resumen (útil con la cámara en vivo)
    parar = {"ya": False}
    signal.signal(signal.SIGINT, lambda *_: parar.update(ya=True))

    while not parar["ya"]:
        if reader is not None:
            ret, frame, t_cap, last_seq = reader.read(last_seq)
            if not ret:
                break
            if t_start_cam is None:
                t_start_cam = t_cap
            t_frame = t_cap - t_start_cam          # tiempo real de captura
        else:
            ret, frame = cap.read()
            if not ret:
                break
            t_frame = frame_idx / fps              # tiempo del video

        frame_idx += 1
        if t_first is None:
            t_first = time.time()

        # Saltar frames para reducir carga de inferencia en hardware lento
        if frame_idx % args.skip_frames != 0:
            if out is not None:
                out.write(frame)  # escribir frame sin anotar al output
            continue

        t0 = time.perf_counter()
        processed_frames += 1

        if use_v2:
            # 1. Inferencia FOMO + agrupación relativa al tamaño de la ROI
            centroids = cluster_centroids(detector.detect_raw(frame), merge_radius=0.25 * track_scale)
            # 2. Tracking con el tiempo real del frame
            active, finished = tracker.update(centroids, t_frame)
            # 3. Conteo origen-destino
            if args.flash_exits:
                parked = {tr.id for tr in active if tracker.is_parked(tr)} if args.park_s else None
                counts = counter.update(active, finished, detections=centroids, t=t_frame, parked=parked)
            else:
                counts = counter.update(active, finished)
            objects = {tr.id: tr.pos for tr in active if tr.misses <= 2}
            if events_writer is not None and len(counter.events) > n_events_written:
                for ev in counter.events[n_events_written:]:
                    events_writer.writerow([round(ev[0], 3), ev[1], ev[2], int(ev[3]), int(ev[4])])
                n_events_written = len(counter.events)
                events_file.flush()   # que un corte de luz no borre los eventos ya contados
        else:
            # 1. Inferencia real con FOMO
            centroids = detector.detect(frame)
            # 2. Tracking de centroides (EuTrack)
            objects, deregistered = tracker.update(centroids)
            # 3. Conteo en la ROI de la piquera (BeeCounter)
            counts = counter.update(objects, tracker.trajectories, deregistered=deregistered)

        total_ids = tracker.confirmed_total if use_v2 else tracker.next_object_id

        # Calcular si necesitamos renderizar el frame
        # (solo cuando hay que mostrarlo, guardarlo en video o hacer snapshot)
        need_snapshot = args.snapshot_every > 0 and frame_idx % args.snapshot_every == 0
        # La ventana se refresca como máximo a 30 veces por segundo: dibujar y mostrar
        # cada imagen de un video a 60 fps frena el análisis sin que se note en pantalla
        show_now = args.show and (time.perf_counter() - t_last_show) >= 1 / 30
        need_render = out is not None or show_now or need_snapshot

        if need_render:
            # 4. Renderizado visual (Piquera, IDs, Trayectorias y HUD)
            # Círculo virtual de la piquera
            # Borde negro debajo de cada círculo: se ven sobre corteza, tela o madera clara
            cv2.circle(frame, (args.roi_x, args.roi_y), args.roi_r, (0, 0, 0), 5)
            cv2.circle(frame, (args.roi_x, args.roi_y), args.roi_r, (0, 255, 255), 3)
            if args.core:
                # Boca de la piquera (--core): las abejas deben pasar por aquí para contar
                rc = int(args.core * args.roi_r)
                cv2.circle(frame, (args.roi_x, args.roi_y), rc, (0, 0, 0), 4)
                cv2.circle(frame, (args.roi_x, args.roi_y), rc, (255, 0, 255), 2)
            cv2.circle(frame, (args.roi_x, args.roi_y), 4, (0, 255, 255), -1)
            if args.crop_roi:
                # Región que ve el modelo; fuera de ella no hay detecciones
                cv2.rectangle(frame, (cx0, cy0), (cx0 + cw - 1, cy0 + ch - 1), (255, 128, 0), 1)

            # Dibujar centroides, IDs y trayectorias (solo objetos activamente detectados)
            trails = tracker.trajectories
            for object_id, centroid in objects.items():
                # No dibujar objetos "fantasma" que ya no están siendo detectados
                if not use_v2 and tracker.disappeared.get(object_id, 0) > 2:
                    continue

                cx, cy = int(centroid[0]), int(centroid[1])

                # Centroide actual (punto rojo sólido)
                cv2.circle(frame, (cx, cy), 5, (0, 0, 255), -1)
                cv2.putText(
                    frame,
                    f"ID {object_id}",
                    (cx + 8, cy - 8),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.4,
                    (255, 255, 255),
                    1,
                )

                # Trayectoria como puntos que se desvanecen
                if object_id in trails:
                    trail = trails[object_id]
                    n = len(trail)
                    for i, pt in enumerate(trail):
                        # Opacidad: los puntos más recientes son más visibles
                        alpha = (i + 1) / n
                        color = (
                            int(255 * alpha),   # B: azul claro al final
                            int(180 * alpha),   # G
                            int(50 * alpha),    # R
                        )
                        radius = max(1, int(3 * alpha))
                        cv2.circle(frame, (int(pt[0]), int(pt[1])), radius, color, -1)

            # Tablero de Estadísticas (HUD Transparente)
            draw_hud(frame, counts)

            if out is not None:
                out.write(frame)

            # Guardar snapshot periódico para verificar tracking sin pantalla
            if need_snapshot:
                snap_path = os.path.join(args.snapshot_dir, f"snap_{frame_idx:06d}.jpg")
                cv2.imwrite(snap_path, frame)

        # Calcular FPS sobre el tiempo total del frame (inferencia + render si aplica)
        t_now = time.perf_counter()
        proc_time = t_now - t0
        total_processing_time += proc_time
        fps_proc = 1.0 / max(proc_time, 1e-6)

        # Actualizar log CSV
        if csv_writer is not None:
            csv_writer.writerow([
                frame_idx,
                round(t_now, 3),
                counts['in'], counts['out'],
                total_ids,
                round(fps_proc, 2),
            ])

        # Actualizar dashboard web
        if dashboard is not None:
            dashboard.update(
                in_count=counts['in'],
                out_count=counts['out'],
                total=total_ids,
                frame=frame_idx,
                fps_proc=fps_proc,
            )

        # Imprimir progreso en consola (para saber que no está congelado)
        if frame_idx % 30 == 0:
            elapsed = time.time() - global_start_time
            m, s = divmod(int(elapsed), 60)
            h, m = divmod(m, 60)
            time_str = f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
            print(f"[{time_str}] Procesando frame {frame_idx:05d} | FPS: {fps_proc:.1f} | IN: {counts['in']} | OUT: {counts['out']}")

        if show_now:
            t_last_show = time.perf_counter()
            # Achicar con buena calidad al tamaño de la ventana (si la ventana lo
            # hace sola, en Windows queda pixelado)
            shown = frame
            try:
                _, _, ww, wh = cv2.getWindowImageRect(win_name)
            except cv2.error:
                ww = wh = 0
            if 0 < ww < frame.shape[1] and 0 < wh < frame.shape[0]:
                k = min(ww / frame.shape[1], wh / frame.shape[0])
                shown = cv2.resize(frame, (int(frame.shape[1] * k), int(frame.shape[0] * k)),
                                   interpolation=cv2.INTER_AREA)
            cv2.imshow(win_name, shown)
            wait_ms = 1
            if not is_camera:
                # Video de archivo: no mostrarlo más rápido que su velocidad real
                if t_show0 is None:
                    t_show0 = time.perf_counter() - frame_idx / fps
                ahead = t_show0 + frame_idx / fps - time.perf_counter()
                wait_ms = max(1, int(ahead * 1000))
            if cv2.waitKey(wait_ms) & 0xFF == ord('q'):
                break

    t_last_frame = time.time()
    if reader is not None:
        reader.stop()

    # Cerrar los tracks abiertos al terminar (conteo de las abejas del último instante)
    if use_v2:
        counts = counter.update([], tracker.flush(), final=True) if args.flash_exits \
            else counter.update([], tracker.flush())
        total_ids = tracker.confirmed_total
        if events_writer is not None:
            for ev in counter.events[n_events_written:]:
                events_writer.writerow([round(ev[0], 3), ev[1], ev[2], int(ev[3]), int(ev[4])])
    else:
        total_ids = tracker.next_object_id
    if events_file is not None:
        events_file.close()

    cap.release()
    if out is not None:
        out.release()
    if csv_file is not None:
        csv_file.close()
    if args.show:
        cv2.destroyAllWindows()

    total_elapsed = time.time() - global_start_time
    m, s = divmod(int(total_elapsed), 60)
    h, m = divmod(m, 60)
    total_time_str = f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    # Velocidad real: frames procesados entre el tiempo desde el primer frame
    # (incluye leer y decodificar el video; no incluye el arranque de la cámara)
    t_loop = (t_last_frame - t_first) if t_first is not None else 0.0
    avg_fps = (frame_idx / t_loop) if t_loop > 0 else 0.0

    video_s = t_loop if is_camera else (frame_idx / fps if fps else 0.0)
    vm, vs = divmod(int(round(video_s)), 60)
    fuente = f"cámara {args.video}" if is_camera else os.path.basename(args.video)
    # Lo que el equipo puede analizar: promedio por imagen de detección + tracking,
    # sin contar la espera de la cámara ni la lectura del video
    puede = (processed_frames / total_processing_time) if total_processing_time > 0 else 0.0
    al_ritmo = avg_fps >= 0.95 * fps
    ritmo = "en vivo" if is_camera else "al ritmo del video"
    if al_ritmo:
        nota = None
    elif puede < fps:
        nota = "el equipo analiza más lento de lo que llega"
    elif is_camera:
        nota = "la cámara mandó menos imágenes (¿poca luz?)"
    else:
        nota = "abrir cada imagen del video es lento; con cámara no pasa"

    print("\n" + "=" * 50)
    print(" RESUMEN")
    print("=" * 50)
    print(f" Video          : {fuente} ({vm:02d}:{vs:02d})")
    print(f" Entradas (IN)  : {counts['in']}")
    print(f" Salidas (OUT)  : {counts['out']}")
    print("-" * 50)
    print(f" Llegan         : {fps:.0f} img/s ({'cámara' if is_camera else 'video'})")
    print(f" Puede analizar : {puede:.0f} img/s (promedio)")
    print(f" Analizó        : {avg_fps:.1f} img/s -> {ritmo}: {'sí' if al_ritmo else 'no'}")
    if nota:
        print(f" Nota           : {nota}")
    print(f" Tiempo total   : {total_time_str}" + ("" if is_camera else f" (para {vm:02d}:{vs:02d} de video)"))
    if out is not None:
        print(f" Video anotado  : {args.output}")
    if events_file is not None:
        print(f" Eventos (CSV)  : {args.events}")
    print("=" * 50)


if __name__ == "__main__":
    main()
