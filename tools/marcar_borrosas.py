"""
Marca con un clic dónde está la abeja borrosa en las imágenes que guardaste
con tools/revisar_borrosas.py, y agrega su caja al .txt de train/.

Muestra cada imagen guardada (círculo magenta = movimiento no detectado,
cajas verdes = abejas que el modelo ya ve). Haz clic en el centro de cada
abeja borrosa que NO tenga caja verde: aparece una caja roja y se guarda.

Teclas:
  clic          poner una caja en ese punto
  z             quitar la última caja de esta imagen
  n / espacio   guardar y pasar a la siguiente imagen
  b             volver a la imagen anterior (para corregirla)
  q / Esc       salir (al volver a abrirlo sigue donde quedaste)

Uso:
  python tools/marcar_borrosas.py data/borrosas_003

Las cajas tienen el mismo tamaño que las pre-etiquetas. Después de marcar,
borra en Edge Impulse las imágenes de esa carpeta y súbelas de nuevo.
"""
import csv
import os
import sys

import cv2

WIN = "Marcar borrosas - clic en la abeja, z quitar, n siguiente, b anterior, q salir"
BOX_W, BOX_H = 59 / 1080, 80 / 1080  # mismo tamaño relativo que 05_extraer_borrosas.py


def box_line(x, y, w, h):
    """Línea YOLO con la caja recortada al borde: Edge Impulse descarta las cajas que se salen."""
    x0, x1 = max(0.0, x - w / 2), min(1.0, x + w / 2)
    y0, y1 = max(0.0, y - h / 2), min(1.0, y + h / 2)
    return f"0 {(x0 + x1) / 2:.6f} {(y0 + y1) / 2:.6f} {x1 - x0:.6f} {y1 - y0:.6f}"


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    base = sys.argv[1]
    d_ref, d_train = os.path.join(base, "referencia"), os.path.join(base, "train")
    rev_path, log_path = os.path.join(base, "revision.csv"), os.path.join(base, "marcas.csv")
    if not os.path.exists(rev_path):
        print(f"No existe {rev_path}: primero corre tools/revisar_borrosas.py {base}")
        sys.exit(1)
    with open(rev_path, newline="", encoding="utf-8") as f:
        names = [r["imagen"] for r in csv.DictReader(f) if r["decision"] == "abeja"]

    marks = {}  # imagen -> lista de (x, y) normalizados
    done = set()
    if os.path.exists(log_path):
        with open(log_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                done.add(r["imagen"])
                if r["x"]:
                    marks.setdefault(r["imagen"], []).append((float(r["x"]), float(r["y"])))

    def save_log():
        with open(log_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["imagen", "x", "y"])
            for k in names:
                if k not in done:
                    continue
                pts = marks.get(k, [])
                if not pts:
                    w.writerow([k, "", ""])
                for x, y in pts:
                    w.writerow([k, f"{x:.6f}", f"{y:.6f}"])

    def write_txt(name, base_lines, pts):
        lines = base_lines + [box_line(x, y, BOX_W, BOX_H) for x, y in pts]
        with open(os.path.join(d_train, name + ".txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))

    state = {"pts": [], "dirty": True}

    def on_mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            h, w = param
            state["pts"].append((x / w, y / h))
            state["dirty"] = True

    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    i = next((k for k, n in enumerate(names) if n not in done), len(names))
    while 0 <= i < len(names):
        name = names[i]
        img0 = cv2.imread(os.path.join(d_ref, name + ".jpg"))
        txt = os.path.join(d_train, name + ".txt")
        if img0 is None or not os.path.exists(txt):
            print(f"[AVISO] falta {name} en referencia/ o train/: se salta")
            i += 1
            continue
        with open(txt, encoding="utf-8") as f:
            base_lines = [ln.strip() for ln in f if ln.strip()]
        n_auto = len(base_lines) - len(marks.get(name, []))  # el .txt = cajas del modelo + marcas
        base_lines = base_lines[:max(n_auto, 0)]
        h, w = img0.shape[:2]
        state["pts"], state["dirty"] = list(marks.get(name, [])), True
        cv2.setMouseCallback(WIN, on_mouse, (h, w))
        action = None
        while action is None:
            if state["dirty"]:
                img = img0.copy()
                for x, y in state["pts"]:
                    bw, bh = BOX_W * w, BOX_H * h
                    cx, cy = x * w, y * h
                    cv2.rectangle(img, (int(cx - bw / 2), int(cy - bh / 2)),
                                  (int(cx + bw / 2), int(cy + bh / 2)), (0, 0, 255), 3)
                cv2.putText(img, f"{i + 1} de {len(names)}  |  cajas rojas: {len(state['pts'])}",
                            (15, h - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
                cv2.imshow(WIN, img)
                state["dirty"] = False
            key = cv2.waitKey(30) & 0xFF
            if key == ord("z") and state["pts"]:
                state["pts"].pop()
                state["dirty"] = True
            elif key in (ord("n"), ord(" ")):
                action = "next"
            elif key == ord("b"):
                action = "back"
            elif key in (ord("q"), 27):
                action = "quit"
        if action == "quit":
            break
        if action == "next" or name in done:
            # guardar (al retroceder solo si la imagen ya estaba guardada)
            marks[name] = list(state["pts"])
            done.add(name)
            write_txt(name, base_lines, state["pts"])
            save_log()
        i = i + 1 if action == "next" else max(i - 1, 0)

    cv2.destroyAllWindows()
    save_log()
    n_boxes = sum(len(v) for k, v in marks.items() if k in done)
    sin = [k for k in names if k in done and not marks.get(k)]
    print(f"Marcadas {len(done)} de {len(names)} imágenes, {n_boxes} cajas nuevas.")
    if sin:
        print(f"{len(sin)} imágenes quedaron sin caja roja: {', '.join(sin[:10])}{' ...' if len(sin) > 10 else ''}")
    if len(done) < len(names):
        print("Faltan imágenes: vuelve a correr el mismo comando para seguir.")


if __name__ == "__main__":
    main()
