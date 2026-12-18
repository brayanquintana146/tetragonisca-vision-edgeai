"""
Revisa una por una las imágenes que sacó scripts/05_extraer_borrosas.py.

Muestra cada imagen de referencia/ (círculo magenta = movimiento que el modelo
no detectó, cajas verdes = pre-etiquetas). Si dentro o junto al círculo magenta
hay una abeja, se guarda; si no (brillos de la roca, sombras, hojas), se
descarta: su .png y su .txt pasan de train/ a descartadas/. Nada se borra.

Teclas:
  g / espacio   guardar (hay una abeja)
  x             descartar (no hay abeja)
  z             deshacer la última decisión
  q / Esc       salir (al volver a abrirlo sigue donde quedaste)

Uso:
  python tools/revisar_borrosas.py data/borrosas_001
"""
import csv
import os
import shutil
import sys

import cv2

WIN = "Revisar borrosas - g guardar, x descartar, z deshacer, q salir"


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    base = sys.argv[1]
    d_ref, d_train, d_out = (os.path.join(base, x) for x in ("referencia", "train", "descartadas"))
    os.makedirs(d_out, exist_ok=True)
    log_path = os.path.join(base, "revision.csv")
    decided = {}
    if os.path.exists(log_path):
        with open(log_path, newline="", encoding="utf-8") as f:
            decided = {r["imagen"]: r["decision"] for r in csv.DictReader(f)}

    names = sorted(os.path.splitext(n)[0] for n in os.listdir(d_ref) if n.endswith(".jpg"))
    history = []

    def save_log():
        with open(log_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["imagen", "decision"])
            for k in names:
                if k in decided:
                    w.writerow([k, decided[k]])

    def move(name, src, dst):
        for ext in (".png", ".txt"):
            p = os.path.join(src, name + ext)
            if os.path.exists(p):
                shutil.move(p, os.path.join(dst, name + ext))

    i = 0
    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    while True:
        while i < len(names) and names[i] in decided:
            i += 1
        if i >= len(names):
            break
        name = names[i]
        img = cv2.imread(os.path.join(d_ref, name + ".jpg"))
        done = len(decided)
        cv2.putText(img, f"{done + 1} de {len(names)}", (15, img.shape[0] - 20),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
        cv2.imshow(WIN, img)
        key = cv2.waitKey(0) & 0xFF
        if key in (ord("q"), 27):
            break
        if key in (ord("g"), ord(" ")):
            decided[name] = "abeja"
            history.append(name)
        elif key == ord("x"):
            decided[name] = "descartada"
            move(name, d_train, d_out)
            history.append(name)
        elif key == ord("z") and history:
            last = history.pop()
            if decided.pop(last) == "descartada":
                move(last, d_out, d_train)
            i = names.index(last)
        save_log()

    cv2.destroyAllWindows()
    save_log()
    n_ok = sum(v == "abeja" for v in decided.values())
    n_no = sum(v == "descartada" for v in decided.values())
    print(f"Revisadas {len(decided)} de {len(names)}: {n_ok} con abeja, {n_no} descartadas.")
    if len(decided) < len(names):
        print("Faltan imágenes: vuelve a correr el mismo comando para seguir.")


if __name__ == "__main__":
    main()
