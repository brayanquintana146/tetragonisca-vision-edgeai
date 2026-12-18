# Entrenamiento del modelo en Edge Impulse

Guía para reproducir el entrenamiento del detector FOMO: preparar los datos, subirlos a Edge Impulse, entrenar, evaluar y exportar el modelo. Al final está el historial de versiones con sus métricas.

Los archivos de `models/` llevan la versión al inicio del nombre (`v5_fomo_borrosas_480_int8.lite`), igual que en *Versioning* de Edge Impulse.

## Preparar los datos y crear el proyecto

Para replicar el proceso actual de procesamiento local de datos y carga a Edge Impulse Studio, sigue este flujo de trabajo:

### Paso 1: Clonar el repositorio y preparar dependencias

```powershell
# Clonar el proyecto
git clone https://github.com/brayanquintana146/tetragonisca-vision-edgeai.git
cd tetragonisca-vision-edgeai

# Dependencias de Python (incluye Pillow para los scripts de datos)
pip install -r requirements.txt

# CLI de Edge Impulse para subir los datos (necesita Node.js)
npm install -g edge-impulse-cli
```

### Paso 2: Descargar los datos crudos (Colmena 004)

```powershell
cd data/raw
curl.exe -L "https://zenodo.org/records/10439007/files/004%20-%20Object%20Detection.zip?download=1" -o "004 - Object Detection.zip"
Expand-Archive -Path "004 - Object Detection.zip" -DestinationPath "004_Object_Detection_Raw" -Force
cd ../..
```

Cada foto del conjunto trae un `.txt` en formato YOLO con una caja por abeja. FOMO no usa el tamaño de la caja: Edge Impulse la convierte en la celda de la grilla donde cae su centro, y eso es lo que el modelo aprende a marcar.

![Cajas de etiqueta y celdas que aprende FOMO](img/entrenamiento_etiquetas.jpg)

### Paso 3: Preparar el conjunto de entrenamiento y balancear la clase negativa

Ejecuta el primer script del pipeline para consolidar la carpeta plana `data/processed/train/`, asignar la etiqueta vacía a la primera imagen alfabética e inyectar 50 parches de madera lisa (clase `unknown`):

```powershell
python scripts/01_preparar_train.py
```

### Paso 4: Anexar los datos de validación al conjunto de entrenamiento

Ejecuta el segundo script para copiar todas las imágenes y etiquetas .txt de la carpeta valid directamente dentro de data/processed/train/ (unificándolas para la estructura plana de Edge Impulse):

```powershell
python scripts/02_copiar_valid_a_train.py
```

### Paso 5: Preparar el conjunto reservado de prueba (Test)

Ejecuta el tercer script para copiar las imágenes y etiquetas de prueba a `data/processed/test/`:

```powershell
python scripts/03_preparar_test.py
```

### Paso 6: Crear el proyecto en Edge Impulse y cargar los datos con la CLI

1. **Iniciar sesión** en [Edge Impulse Studio](https://studio.edgeimpulse.com/) y seleccionar **Create new project**.
2. Ir a **Dashboard** > **Keys** y copiar la **API Key** de tu proyecto.
3. **Subir las imágenes de entrenamiento (`train`)** desde la terminal con la CLI oficial:
   ```powershell
   edge-impulse-uploader --api-key TU_API_KEY --category training --directory data/processed/train --dataset-format yolo-txt
   ```
4. **Subir las imágenes reservadas de prueba (`test`):**
   ```powershell
   edge-impulse-uploader --api-key TU_API_KEY --category testing --directory data/processed/test --dataset-format yolo-txt
   ```
   La API Key da acceso al proyecto: se escribe solo en la terminal y nunca se guarda en un archivo del repositorio.
5. Verificar etiquetas en Edge Impulse Studio:
   - Comprobar en la plataforma que tanto las imágenes de Training como las de Test conserven sus etiquetas correctamente.
   - Excepción esperada: Los 50 parches de madera lisa y la foto de muestra de la piquera limpia en Training no tendrán etiquetas de abejas por pertenecer a la clase negativa (`unknown`).
   - Corrección manual (si se requieren re-subidas):
     - Si alguna imagen pierde su etiqueta, eliminarla manualmente desde la interfaz gráfica de Edge Impulse.
     - Crear una carpeta auxiliar temporal que contenga las imágenes a corregir, sus archivos `.txt` de etiquetas y el archivo `classes.txt` con el texto `Abeja`.
6. Re-subida manual desde la interfaz web (sin CLI):
   - En el menú lateral, ir a Data acquisition > Upload data.
   - En Upload mode, seleccionar "Select individual files" y elegir los archivos de la carpeta auxiliar.
   - En Image label format, seleccionar "YOLO TXT".
   - En Upload into category, seleccionar la categoría correspondiente ("Training" o "Testing").

---

## Ciclo de Iteración: Agregar un Nuevo Dataset

Este flujo de trabajo describe el proceso reproducible para incorporar un nuevo dataset de colmena (por ejemplo, la Colmena 005, 006, etc.) al proyecto **`tetragonisca-vision-edgeai-multihive`** en Edge Impulse, utilizando la función de *Versioning* para no perder las iteraciones anteriores.

### Paso 1: Guardar la versión actual del modelo (Versioning)

Antes de modificar cualquier dato, protege el estado actual del proyecto en Edge Impulse:

1. En el menú lateral izquierdo, desplázate hacia abajo y haz clic en **Versioning**.
2. Haz clic en **Store new version**.
3. Asigna un nombre descriptivo que incluya los datasets ya entrenados y las métricas obtenidas. Ejemplo:
   - **Nombre:** `v1`
   - **Descripción:** `Modelo entrenado con colmenas 004 y 005. F1-Score: 0.94, Precision: 1.00, Recall: 0.89.`
4. Haz clic en **Store version**.

> La versión guardada actúa como punto de restauración. Si los nuevos datos deterioran el modelo, puedes restaurar esta versión con un clic.

### Paso 2: Preparar la carpeta del nuevo dataset en `data/raw/`

Los scripts del pipeline buscan **todas** las carpetas `train`, `valid` y `test` que encuentren dentro de `data/raw/`. Para procesar **únicamente** el nuevo dataset:

1. **Mueve o elimina** el dataset anterior de `data/raw/` (por ejemplo, `004_Object_Detection_Raw` y su `.zip`).
2. Descomprime el nuevo dataset dentro de `data/raw/` con la convención de nombre:
   ```
   data/raw/005_Object_Detection_Raw/
   ├── train/
   ├── valid/   (o val/)
   └── test/
   ```
3. Si el nuevo dataset **no tiene una imagen sin abejas** (clase negativa de fondo), agrégala manualmente:
   - Edita una foto del fondo de la piquera (sin abejas visibles) usando cualquier editor de imágenes.
   - Nómbrala `000_fondo.jpg` y colócala dentro de la carpeta `train/` del nuevo dataset.
   - No necesitas crear un archivo `.txt` para ella; el script lo generará vacío automáticamente.
   - El nombre `000_fondo.jpg` garantiza que el script la tome como la **primera imagen alfabética** y genere los 50 parches de fondo a partir de ella.

### Paso 2.5 *(opcional)*: Recortar imágenes de datasets con cámara lejana

> **¿Cuándo aplicar este paso?** Solo cuando el nuevo dataset fue grabado con la cámara más lejos de lo habitual y las abejas se ven significativamente más pequeñas que en los datasets anteriores. Si las abejas se ven de un tamaño similar al de los otros datasets, **salta este paso**.

Al comprimir imágenes con mucho "paisaje" a la entrada del modelo (`480 × 480 px` desde la v5, `320 × 320 px` antes), las abejas pierden definición y se convierten en manchas de pocos píxeles, lo que reduce drásticamente el **Recall**. La solución es **recortar (crop)** las imágenes para eliminar el paisaje sobrante antes de subirlas, de modo que las abejas ocupen la misma proporción que en los datasets cercanos.

#### A. Recortar las imágenes con FastStone Photo Resizer

1. Abrir **FastStone Photo Resizer** (descarga gratuita desde [faststone.org](https://www.faststone.org/FSResizerDetail.htm)).
2. En el panel izquierdo, navegar hasta la carpeta raíz del dataset (la que contiene `train/`, `valid/` y `test/`).
3. Marcar la casilla **"Include Sub-Folders"** (abajo del panel izquierdo) para que incluya las subcarpetas automáticamente.
4. Seleccionar todas las imágenes y hacer clic en **"Add =>"**.
5. **Configurar la carpeta de salida** (para no sobrescribir las originales):
   - Desmarcar *"Output folder same as Input folder"*.
   - Hacer clic en **Browse** (`...`) y crear una carpeta nueva (ej. `Dataset_recortado`).
   - Marcar **"Keep original folder structure"** para conservar la organización `train/`, `valid/`, `test/`.
6. Marcar **"Use Advanced Options (Resize...)"** y hacer clic en **Advanced Options**:
   - Ir a la pestaña **Crop** → activar **"Enable Crop"**.
   - Seleccionar **"In Pixels"** y configurar el ancho y alto del recorte. Ejemplo para un zoom de ~1.5x sobre imágenes de `1920 × 1080`:

     | Parámetro | Valor |
     | :--- | :---: |
     | Width | `1280` |
     | Height | `720` |
     | X (Left) | `260` |
     | Y (Top) | `100` |

   - Usar el ícono de lupa (Preview) para verificar que el recuadro de recorte esté centrado sobre la entrada de la colmena.
7. Hacer clic en **OK** y luego en **Convert**.

> **Nota:** Los valores de X, Y, Width y Height dependen de cada dataset. El objetivo es que, tras el recorte, las abejas se vean del **mismo tamaño** que en los datasets donde la cámara estaba cerca. Usar el Preview para verificar antes de procesar.

#### B. Corregir las etiquetas YOLO (`.txt`) con el script

Al recortar las imágenes, las coordenadas de los archivos `.txt` originales (formato YOLO) quedan **desfasadas**: las cajas apuntan a posiciones incorrectas y algunas abejas que quedaron fuera del recorte siguen apareciendo como etiquetas fantasma. **Subir los `.txt` viejos junto con las fotos recortadas arruina el entrenamiento.**

El script `scripts/fix_crop_labels.py` recalcula automáticamente todas las coordenadas y elimina las cajas de abejas que quedaron fuera del recorte:

1. Abrir el archivo `scripts/fix_crop_labels.py` y ajustar los parámetros de configuración al final del archivo para que coincidan con los valores usados en FastStone:
   ```python
   DATASET_DIR = r"data\raw\001_Object_Detection_Raw\Dataset"    # Carpeta con los .txt originales
   OUTPUT_BASE = r"data\raw\001_Object_Detection_Raw\Dataset_labels_corregidos"

   ORIG_W = 1920    # Ancho original de las fotos
   ORIG_H = 1080    # Alto original de las fotos
   CROP_X = 260     # Posición X (Left) del recorte en FastStone
   CROP_Y = 100     # Posición Y (Top) del recorte en FastStone
   CROP_W = 1280    # Ancho del recorte
   CROP_H = 720     # Alto del recorte
   ```

2. Ejecutar el script:
   ```powershell
   python scripts/fix_crop_labels.py
   ```

3. Los `.txt` corregidos se generan en la carpeta `Dataset_labels_corregidos/` con la misma estructura (`train/labels/`, `valid/labels/`, `test/labels/`).

4. **Reemplazar** los `.txt` viejos en las carpetas `labels/` del dataset recortado por los `.txt` corregidos generados en el paso anterior.

### Paso 3: Procesar el nuevo dataset con el pipeline local

Desde la carpeta raíz del proyecto, ejecuta los tres scripts en orden:

```powershell
# Script 1: Limpia data/processed/train/, copia las imágenes de train e inyecta 50 parches de fondo
python scripts/01_preparar_train.py

# Script 2: Anexa las imágenes de valid/ dentro de data/processed/train/
python scripts/02_copiar_valid_a_train.py

# Script 3: Limpia data/processed/test/ y copia las imágenes de test/
python scripts/03_preparar_test.py
```

> Los scripts 01 y 03 **limpian automáticamente** las carpetas `processed/train/` y `processed/test/` antes de copiar los nuevos datos. No habrá imágenes duplicadas del dataset anterior.

### Paso 4: Subir el nuevo dataset a Edge Impulse con la CLI

Desde la carpeta raíz del proyecto, reemplazando `TU_API_KEY` por la clave de tu proyecto (disponible en **Dashboard > Keys**):

```powershell
# Subir imágenes de entrenamiento
edge-impulse-uploader --api-key TU_API_KEY --category training --directory data/processed/train --dataset-format yolo-txt

# Subir imágenes de evaluación
edge-impulse-uploader --api-key TU_API_KEY --category testing --directory data/processed/test --dataset-format yolo-txt
```

### Paso 5: Configurar el Impulso (Create Impulse)

En el menú lateral de Edge Impulse Studio, ir a **Impulse Design > Create Impulse**:

1. **Image Data (Input Block):** `480 × 480 px` (desde la v5; hasta la v4 era `320 × 320 px`) | Resize mode: `Fit shortest axis`.
2. **Processing Block:** `Image` (color depth: **RGB**).
3. **Learning Block:** `Object Detection (Images)` — seleccionar la variante **FOMO**.
4. Hacer clic en **Save Impulse**.

### Paso 6: Generar Características (Image DSP)

1. En el menú lateral, ir a **Image**.
2. En la pestaña **Parameters**, verificar que el color depth sea **RGB** y hacer clic en **Save parameters**.
3. Ir a la pestaña **Generate features** y hacer clic en **Generate features**.
4. Revisar el **Feature explorer** para verificar la separabilidad de las clases.

### Paso 7: Entrenar el Modelo (Object Detection)

1. En el menú lateral, ir a **Object Detection**.
2. Configurar los parámetros de entrenamiento:

   | Parámetro | Valor |
   | :--- | :---: |
   | Number of training cycles (Epochs) | `100` |
   | Learning rate | `0.0015` |
   | Training processor | `GPU` |
   | Data augmentation | ✅ Activado |
   | Validation set size | `20` % |
   | Batch size | `32` |
   | Profile int8 model | ✅ Activado |
   | Neural network architecture | `MobileNetV2 0.35` |

3. Hacer clic en **Start training**.
4. Al finalizar, revisar la **Confusion matrix** y las métricas de validación:

   | Métrica clave | Comportamiento esperado |
   | :--- | :--- |
   | **Precision** | Mantenerse en **1.00** (sin falsos positivos). Si baja, revisar los parches de fondo del nuevo dataset. |
   | **Recall** | Idealmente igual o superior al modelo anterior. Una caída pequeña (≤3%) es normal al agregar variabilidad. |
   | **F1-Score** | Referencia de mejora global entre versiones. |

### Paso 8: Evaluar en el conjunto de prueba (Model Testing)

1. En el menú lateral, ir a **Model testing**.
2. Hacer clic en **Classify all**.
3. Verificar que las métricas en datos no vistos (Precision, Recall, F1-Score) sean consistentes con las del conjunto de validación. Una brecha grande entre validación y test indica sobreajuste (*overfitting*).

### Paso 9: Descargar el modelo exportado (Deployment)

El mismo archivo `.lite` sirve en el PC y en la Raspberry Pi 5: `main.py` lo ejecuta con LiteRT en Linux y con TensorFlow en Windows.

1. En el menú lateral, ir a **Deployment**.
2. En la sección **Libraries**, seleccionar **TensorFlow Lite (int8)**.
3. Hacer clic en **Build** y descargar el archivo generado.
4. Guardarlo en `models/` con la versión al inicio del nombre, sin reemplazar los anteriores:
   ```
   models/v9_fomo_<qué cambió>_480_int8.lite
   ```
5. Correr `main.py` con `--model` apuntando al archivo nuevo y comparar contra el conteo a mano ([VALIDACION.md](VALIDACION.md)) antes de cambiar el modelo por defecto.

Las primeras versiones también se exportaban como `.eim` (Edge Impulse Linux Runner). Ya no se usa: el `.lite` corre en la Pi con LiteRT y no depende del SDK de Edge Impulse.

### Paso 10: Guardar la nueva versión del modelo (Versioning)

Una vez verificados los resultados en Model testing y descargados los modelos:

1. En el menú lateral, ir a **Versioning**.
2. Hacer clic en **Store new version**.
3. Asignar nombre y descripción con las métricas del nuevo modelo. Ejemplo:
   - **Nombre:** `v3`
   - **Descripción:** `Modelo entrenado con colmenas 004, 005, 001 y 003. F1-Score: 0.93, Precision: 1.00, Recall: 0.88.`

El ciclo queda completo. El workspace de Edge Impulse puede recibir el siguiente dataset cuando sea necesario.

---

## Métricas de entrenamiento (validación)

Las métricas de esta sección y de la siguiente son de la **v2** (colmenas 004, 005 y 001), la primera versión multicolmena, y sirven de ejemplo de cómo leer los resultados de Edge Impulse. Las de todas las versiones, incluida la **v5** recomendada, están en el [historial](#historial-de-evolución-de-métricas-test-set).

El conjunto de validación es el 20 % de los datos de entrenamiento, separado por Edge Impulse:

### Matriz de Confusión (Validation Set)

| Clase Real \ Predicción | Background (Fondo) | Abeja | F1-Score |
| :--- | :---: | :---: | :---: |
| **Background (Fondo)** | **100.0%** | **0.0%** | **1.00** |
| **Abeja** | **12.8%** | **87.2%** | **0.93** |

### Resumen de Métricas de Entrenamiento (Validation Set)

| Métrica | Valor | Descripción |
| :--- | :---: | :--- |
| **Precision (Abeja)** | **1.00 (100%)** | Cero falsos positivos: todas las detecciones registradas como abejas fueron correctas. |
| **Recall (Abeja)** | **0.87 (87.2%)** | Capacidad de captura de abejas presentes (12.8% de falsos negativos por oclusión o ángulo). |
| **F1-Score (Abeja)** | **0.93 (93.0%)** | Balance armónico general entre Precisión y Sensibilidad. |
| **F1-Score (Fondo)** | **1.00 (100%)** | Discriminación perfecta de la textura de madera lisa sin abejas (`unknown`). |

### Análisis Técnico del Entrenamiento

1. **Eliminación Total de Falsos Positivos (Precision = 1.00):**
   - La inyección de los 50 parches de madera lisa con etiquetas vacías (*Data-Centric AI*) permitió a la red neuronal aprender a ignorar las vetas y texturas de la piquera.
2. **Sensibilidad y Oclusiones (Recall = 0.87):**
   - El 12.8% de falsos negativos responde a abejas que ingresaron en ángulos complejos o en bordes de la celda de salida de FOMO, un margen aceptable para un detector que corre en un equipo de bajos recursos como la Raspberry Pi. En el conteo, el seguimiento compensa parte de estas pérdidas: una abeja no detectada en una imagen sigue con su identificador si se la vuelve a ver poco después.

## Métricas de prueba e historial de versiones

Después se evaluó la misma v2 en la pestaña **Model testing** (*Classify all*) sobre el conjunto reservado de prueba (*Testing set*), el cual contiene imágenes que el modelo **nunca vio durante el entrenamiento**:

### Resumen General del Modelo (Test Set)

- **Accuracy General:** **91.84%**

### Resumen de Métricas de Detección de Objetos (Test Set)

| Métrica | Valor | Porcentaje | Descripción |
| :--- | :---: | :---: | :--- |
| **Precision (non-background)** | **0.99** | **99.0%** | Alta precisión con mínimos falsos positivos en datos de prueba. |
| **Recall (non-background)** | **0.87** | **87.0%** | Sensibilidad estable: detecta el 87% de las abejas presentes. |
| **F1 Score (non-background)** | **0.93** | **93.0%** | Desempeño general robusto en el conjunto de evaluación reservado. |

### Análisis Técnico del Desempeño en Pruebas (*Testing*)

1. **Alta Capacidad de Generalización:**
   - La alta precisión de **0.99** y el **Recall** estable de **0.87** en datos no vistos demuestran que el modelo no sufre de sobreajuste (*overfitting*) al incorporar múltiples colmenas (001, 004 y 005) y generaliza de manera robusta en escenarios reales.
2. **Validación del Enfoque Data-Centric:**
   - El F1-Score final de **0.93** en la fase de testing confirma que el balanceo de los datasets y la inyección de parches de fondo continúan generando un modelo adecuado y estable para su despliegue local en dispositivos Edge AI.

### Historial de Evolución de Métricas (Test Set)

Para evaluar el impacto de agregar variabilidad al modelo, se registran las métricas obtenidas tras la incorporación progresiva de nuevos datasets. Estas iteraciones corresponden a las versiones guardadas en los proyectos públicos de Edge Impulse:

| Proyecto | Versión | Datasets Incluidos | Accuracy | Precision | Recall | F1-Score | Notas |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| [**`-base`**](https://studio.edgeimpulse.com/studio/1073834) | **Base** | Solo 004 | 100.00% | 1.00 | 0.90 | 0.95 | Excelente baseline, pero con riesgo de sobreajuste a una sola colmena. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v1** | 004 + 005 | 94.85% | 1.00 | 0.89 | 0.94 | El Recall baja ligeramente por la iluminación, pero sin falsos positivos. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v2** | 004 + 005 + 001 | 91.84% | 0.99 | 0.87 | 0.93 | El modelo aprende la variabilidad y generaliza en 3 colmenas distintas. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v3** | 004 + 005 + 001 + 003 | 95.94% | 1.00 | 0.88 | 0.93 | Alta generalización a 4 colmenas, recuperando 1.00 de precisión y subiendo accuracy. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v4** | v3 + 196 frames de despegues del video `0040-1` | 94.42% | 0.98 | 0.88 | 0.93 | Igual con abejas normales. Los despegues salen de la primera mitad del `0040-1`. Luego se quitaron para usar el `0040-1` completo como prueba. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v5** | v3 + 273 frames de abejas borrosas (44 videos de la 004), sin el `0040-1`. **480×480** | 96.60% | 1.00 | 0.89 | 0.94 | Test más difícil: incluye borrosas de 6 videos no vistos. Mejor F1 hasta ahora. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v6** | Mismos datos que v5. **320×320** | 89.79% | 0.99 | 0.85 | 0.91 | Mismo test que v5: con 320 se pierden más abejas (recall 0.85 frente a 0.89). |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v7** | v5 **sin la colmena 005** (344 muestras de train y 50 de test desactivadas, incluidos sus 50 fondos). **480×480** | 91.49% | 0.98 | 0.89 | 0.93 | Prueba *leave-one-hive-out*: el modelo nunca vio la 005. Su test ya no tiene imágenes de la 005, así que no se compara directo con la v5. Las muestras siguen en el proyecto (desactivadas). |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v8** | v7 + los **50 fondos de la colmena 005** (sin ninguna abeja de la 005). **480×480** | 98.94% | 1.00 | 0.88 | 0.94 | Prueba de la hipótesis de los fondos: ¿basta con fotos del fondo de una piquera nueva para quitar las salidas falsas? Su test no tiene imágenes de la 005, así que el F1 no responde eso; lo responde la corrida del `00517-18`. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | v10 (no guardada) | v7 + **156 frames de abejas borrosas de las colmenas 001 (26) y 003 (130)**, sin la colmena 005. **480×480** | 98.40% | 1.00 | 0.88 | 0.94 | Mismo test que la v7 y la v8 (las borrosas nuevas van solo a *train*). En la prueba a ciegas no mejoró las salidas: estas borrosas casi no son despegues. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | v11 (no guardada) | v10 + **157 despegues** de las colmenas 001 (27) y 003 (130), sacados con `scripts/06_extraer_despegues.py`. **480×480** | – | – | – | – | Primera mejora de las salidas en la prueba a ciegas (F1 0.48 → 0.66 frente a la v7), pero con más entradas falsas. |
| [**`-multihive`**](https://studio.edgeimpulse.com/studio/1108884) | **v12** (guardada como versión 10) | v11 + **104 despegues de la colmena 004**. Sin la colmena 005. **480×480** | 98.40% | 0.98 | 0.91 | 0.94 | **Recomendada.** Recall más alto de todas las versiones. Prueba a ciegas con el contador ajustado: entradas F1 0.74, salidas 0.70 ([VALIDACION.md](VALIDACION.md)). |

![Historial de F1 y recall por versión del modelo](img/entrenamiento_historial.png)

Las líneas se cortan donde cambia el conjunto de prueba: desde la v5 incluye abejas borrosas y desde la v7 ya no tiene la colmena 005. Solo se comparan versiones dentro de un mismo tramo; por ejemplo, la v5 y la v6 usan el mismo test y la v6 (320×320) encuentra menos abejas. El círculo marca la v5, la recomendada.

**480 frente a 320 (mismo test, mismos datos, mismos parámetros):** la resolución 480 detecta más abejas (recall 0.89 frente a 0.85) sin falsos positivos (precisión 1.00). Con 480 las abejas borrosas conservan más detalle al reducir el recorte de 1080 px. A cambio, el modelo hace ~2.25 veces más cálculo, así que hay que medir los FPS en la Raspberry Pi. La v5 y la v6 no se comparan directamente con la v3, porque su test incluye abejas borrosas.

**Etiqueta unificada (3 oct 2026).** Hasta la v3 las cajas tenían dos etiquetas: `Abeja` y `Abeja\r` (un `\r` de Windows en un `classes.txt`). `tools/renombrar_etiqueta_ei.py` renombró 13,373 cajas en 1,391 muestras y ahora hay una sola clase. Renombrar cajas pide una API key con rol **Admin**. Los `classes.txt` nuevos se escriben sin salto de línea.

**Abejas en vuelo (borrosas).** El modelo casi no detecta a las abejas que despegan, porque salen borrosas: la v4 tenía solo ~20 entre los 196 despegues. `scripts/05_extraer_borrosas.py` busca, en videos sin anotar, los frames donde algo se mueve cerca de la piquera y FOMO no lo detecta. Así salieron 273 frames útiles de 44 videos de la colmena 004, sin contar el `0040-1` ni el `00427-28`. Las imágenes de 6 videos (1.º, 8.º, 15.º, 22.º, 29.º y 36.º de la carpeta) van a *test*, separadas **por video** para que no haya frames casi iguales en train y test.

**Borrosas de las colmenas 001 y 003 (v10, dic 2026).** Con el mismo script, usando solo los videos marcados `entrenar` en `data/rois_001.csv` y `data/rois_003.csv` (los de desarrollo y los apartados para test no se tocan), se sacaron 8 frames por video, separados al menos 300 cuadros: 144 de la 001 (recorte de 720 px) y 264 de la 003. `tools/revisar_borrosas.py` sirvió para quedarse con los que tienen una abeja borrosa (27 y 133) y `tools/marcar_borrosas.py` para dibujar su caja con un clic. Las cajas que el modelo pre-etiquetó en manchas fijas (roca de la 001, corteza y tela de la 003) se quitaron a mano antes de subir. Edge Impulse descarta todas las etiquetas de una imagen si una caja se sale del borde, por eso los dos scripts recortan las cajas al borde.

**Despegues (v11 y v12, dic 2026).** Las borrosas de la v10 no mejoraron las salidas: la mayoría eran abejas moviéndose cerca de la piquera, no despegando. `scripts/06_extraer_despegues.py` parte de las salidas que cuenta `main.py` y, en los cuadros siguientes, guarda el primero con movimiento cerca del punto de salida que FOMO no detecta: la abeja que se va, ya borrosa. Se revisan y marcan con las mismas herramientas. Salieron 27 imágenes útiles de la 001, 130 de la 003 y 104 de la 004 (de unas 1,300 candidatas). Antes de subir se quitaron las cajas del modelo sobre puntos fijos (roca, corteza, resina) y se juntaron las cajas repetidas sobre una misma abeja. En la 004 se dejaron fuera, además del `0040-1` y el `00427-28`, los 10 videos que podían estar en el test de Edge Impulse (`data/rois_004.csv`).

![Seis abejas borrosas en vuelo agregadas para la v5](img/entrenamiento_borrosas.jpg)
