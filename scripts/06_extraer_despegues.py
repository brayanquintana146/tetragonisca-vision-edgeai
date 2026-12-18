"""
Extrae frames de abejas DESPEGANDO que el modelo no detecta, para entrenar.

A diferencia de 05_extraer_borrosas.py (cualquier movimiento no detectado cerca
de la piquera), aquí se parte de las salidas que cuenta main.py: en cada salida
se miran los cuadros siguientes y se guarda el primero en que hay movimiento
cerca del punto de salida que FOMO no detecta. Ahí suele estar la abeja que
despega, ya borrosa.

Pasos por video:
  1. Corre main.py con la configuración recomendada y guarda sus eventos en
     <out>/eventos/<video>.csv (si ese archivo ya existe, no lo vuelve a correr).
  2. Para cada salida, busca entre el cuadro de la salida y --after cuadros
     después una mancha en movimiento a menos de --near-event px del punto de
     salida que el modelo no detecta (confianza < --assoc-threshold).
  3. Guarda ese cuadro igual que 05_extraer_borrosas.py: train/ (png + txt
     con pre-etiquetas + classes.txt) y referencia/ (círculo magenta = movimiento
     no detectado, punto amarillo = dónde contó la salida). Así sirven
     tools/revisar_borrosas.py y tools/marcar_borrosas.py.

Solo usa los videos marcados "entrenar" en --roi-file. No repite cuadros de
rondas anteriores (--avoid).

Uso (colmena 003):
  python scripts/06_extraer_despegues.py --model models/v7_fomo_sin005_480_int8.lite ^
      --videos "C:\\...\\003 - MOT\\*.mp4" --roi-file data/rois_003.csv ^
      --avoid data/borrosas_003 --out data/despegues_003 ^
      --main-args "--roi-r 100 --track-scale 220"

Colmena 001 (fotos con aumento 720):
  python scripts/06_extraer_despegues.py --model models/v7_fomo_sin005_480_int8.lite ^
      --videos "C:\\...\\001 - MOT\\*.mp4" --roi-file data/rois_001.csv --crop-size 720 ^
      --avoid data/borrosas_001 --out data/despegues_001 --main-args "--roi-r 100 --track-scale 220"
"""
import argparse
import csv
import glob
import math
import os
import shlex
import subprocess
import sys

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from main import FOMODetector  # noqa: E402
from src.detection import cluster_centroids  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "scripts"))
_ext = __import__("05_extraer_borrosas")
motion_blobs = _ext.motion_blobs

RECOMENDADA = ("--crop-roi --counter hibrido --max-gate 0.9 --max-gate-tentative 1.2 --accel-std 260 "
               "--threshold 0.7 --max-lost 0.2 --proj-min-speed 3.0 --flash-exits --static-s 1 "
               "--core 0.5 --cancel-s 1.0 --rep-s 60")


def used_frames(dirs):
    """video -> {frame} de rondas anteriores (train/, descartadas/, referencia/)."""
    used = {}
    for d in dirs:
        for sub in ("train", "descartadas", "referencia"):
            folder = os.path.join(d, sub)
            if not os.path.isdir(folder):
                continue
            for fn in os.listdir(folder):
                stem = os.path.splitext(fn)[0]
                if "_f" in stem and fn.endswith((".png", ".jpg")):
                    vid, fr = stem.rsplit("_f", 1)
                    if fr.isdigit():
                        used.setdefault(vid, set()).add(int(fr))
    return used


def run_counter(path, model, rx, ry, extra, csv_path):
    cmd = [sys.executable, os.path.join(ROOT, "main.py"), "--video", path, "--model", model,
           "--roi-x", str(rx), "--roi-y", str(ry), "--no-output", "--events", csv_path]
    cmd += shlex.split(RECOMENDADA) + shlex.split(extra, posix=(os.name != "nt"))
    r = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        print(f"[AVISO] main.py falló en {os.path.basename(path)}:\n{r.stderr[-800:]}")
        return False
    return True


def main():
    ap = argparse.ArgumentParser(description="Extrae frames de despegues que el modelo no detecta")
    ap.add_argument("--videos", nargs="+", required=True)
    ap.add_argument("--roi-file", required=True, help="CSV con video, roi_x, roi_y, uso (solo 'entrenar')")
    ap.add_argument("--model", default="models/v7_fomo_sin005_480_int8.lite")
    ap.add_argument("--out", required=True)
    ap.add_argument("--main-args", default="", help="argumentos extra para main.py (p. ej. \"--roi-r 100 --track-scale 220\")")
    ap.add_argument("--after", type=int, default=15, help="cuadros a mirar después de cada salida")
    ap.add_argument("--near-event", type=int, default=200, help="px máximos entre el movimiento y el punto de salida")
    ap.add_argument("--assoc-threshold", type=float, default=0.35)
    ap.add_argument("--near-px", type=int, default=70, help="distancia movimiento-detección para darlo por visto")
    ap.add_argument("--diff-thr", type=int, default=25)
    ap.add_argument("--min-area", type=int, default=150)
    ap.add_argument("--max-area", type=int, default=12000)
    ap.add_argument("--min-gap", type=int, default=30, help="cuadros mínimos entre dos cuadros guardados")
    ap.add_argument("--max-per-video", type=int, default=20)
    ap.add_argument("--box-w", type=int, default=59)
    ap.add_argument("--box-h", type=int, default=80)
    ap.add_argument("--crop-size", type=int, default=None, help="720 para la colmena 001")
    ap.add_argument("--avoid", nargs="*", default=[])
    a = ap.parse_args()

    rois, apartados = {}, set()
    with open(a.roi_file, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rois[r["video"]] = (int(r["roi_x"]), int(r["roi_y"]))
            if (r.get("uso") or "entrenar").strip() != "entrenar":
                apartados.add(r["video"])
    used = used_frames(a.avoid)

    paths = sorted({p for pat in a.videos for p in (glob.glob(pat) or [pat])})
    names = lambda p: os.path.splitext(os.path.basename(p))[0]  # noqa: E731
    paths = [p for p in paths if names(p) in rois and names(p) not in apartados]
    print(f"Videos a procesar (uso=entrenar): {len(paths)}")

    d_train, d_ref, d_ev = (os.path.join(a.out, x) for x in ("train", "referencia", "eventos"))
    for d in (d_train, d_ref, d_ev):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(d_train, "classes.txt"), "w", encoding="utf-8", newline="") as f:
        f.write("Abeja")
    detector = FOMODetector(model_path=a.model, threshold=a.assoc_threshold, num_threads=4,
                            crop_size=a.crop_size)

    total = 0
    for i, path in enumerate(paths, 1):
        prefix = names(path)
        rx, ry = rois[prefix]
        ev_csv = os.path.join(d_ev, prefix + ".csv")
        if not os.path.exists(ev_csv):
            print(f"[{i}/{len(paths)}] {prefix}: contando con main.py...", flush=True)
            if not run_counter(path, a.model, rx, ry, a.main_args, ev_csv):
                continue
        with open(ev_csv, newline="", encoding="utf-8") as f:
            outs = [(float(r["t_s"]), int(r["x"]), int(r["y"])) for r in csv.DictReader(f) if r["evento"] == "out"]

        cap = cv2.VideoCapture(path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
        # ventanas [inicio, fin] de cada salida, en cuadros
        wins = sorted((int(round(t * fps)), int(round(t * fps)) + a.after, x, y) for t, x, y in outs)
        detector.crop_center = (rx, ry)
        x0 = y0 = side = None
        prev, last_saved, saved, k, w = None, -10 ** 9, 0, -1, 0
        done = set()
        while saved < a.max_per_video and w < len(wins):
            ok, frame = cap.read()
            if not ok:
                break
            k += 1
            gray = cv2.cvtColor(cv2.resize(frame, None, fx=0.5, fy=0.5), cv2.COLOR_BGR2GRAY)
            while w < len(wins) and wins[w][1] < k:
                w += 1
            active = [j for j in range(w, len(wins)) if wins[j][0] <= k <= wins[j][1] and j not in done]
            if (prev is None or not active or k - last_saved < a.min_gap
                    or any(abs(k - u) < a.min_gap for u in used.get(prefix, ()))):
                prev = gray
                continue
            if side is None:
                x0, y0, side, _ = detector.crop_box(frame.shape[1], frame.shape[0])
            blobs = [(2 * x, 2 * y) for x, y, _ in
                     motion_blobs(prev, gray, a.diff_thr, a.min_area / 4, a.max_area / 4)]
            prev = gray
            cand = [(bx, by, j) for bx, by in blobs for j in active
                    if math.hypot(bx - wins[j][2], by - wins[j][3]) <= a.near_event
                    and x0 <= bx < x0 + side and y0 <= by < y0 + side]
            if not cand:
                continue
            raw = detector.detect_raw(frame)
            unseen = [c for c in cand if not any(math.hypot(c[0] - cx, c[1] - cy) <= a.near_px for cx, cy, _ in raw)]
            if not unseen:
                continue

            crop = frame[y0:y0 + side, x0:x0 + side]
            name = f"{prefix}_f{k:05d}"
            cv2.imwrite(os.path.join(d_train, name + ".png"), crop)
            lines, ref = [], crop.copy()
            bw, bh = a.box_w * side / 1080, a.box_h * side / 1080
            for cx, cy, *_ in cluster_centroids([d for d in raw if d[2] >= 0.55], merge_radius=bw):
                lx, ly = cx - x0, cy - y0
                if 0 <= lx < side and 0 <= ly < side:
                    x0b, x1b = max(0.0, (lx - bw / 2) / side), min(1.0, (lx + bw / 2) / side)
                    y0b, y1b = max(0.0, (ly - bh / 2) / side), min(1.0, (ly + bh / 2) / side)
                    lines.append(f"0 {(x0b + x1b) / 2:.6f} {(y0b + y1b) / 2:.6f} {x1b - x0b:.6f} {y1b - y0b:.6f}")
                    cv2.rectangle(ref, (int(lx - bw / 2), int(ly - bh / 2)),
                                  (int(lx + bw / 2), int(ly + bh / 2)), (0, 255, 0), 2)
            with open(os.path.join(d_train, name + ".txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + ("\n" if lines else ""))
            for bx, by, j in unseen:
                cv2.circle(ref, (int(bx - x0), int(by - y0)), 45, (255, 0, 255), 3)
                cv2.circle(ref, (int(wins[j][2] - x0), int(wins[j][3] - y0)), 8, (0, 255, 255), -1)
                done.add(j)
            cv2.putText(ref, f"{name}  magenta = movimiento no detectado, amarillo = salida contada",
                        (15, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
            cv2.imwrite(os.path.join(d_ref, name + ".jpg"), ref, [cv2.IMWRITE_JPEG_QUALITY, 85])
            last_saved, saved = k, saved + 1
        cap.release()
        print(f"[{i}/{len(paths)}] {prefix}: {len(outs)} salidas contadas, {saved} cuadros guardados", flush=True)
        total += saved

    print(f"Total: {total} cuadros -> {d_train}")
    print(f"Siguiente: python tools/revisar_borrosas.py {a.out}")


if __name__ == "__main__":
    main()
