# Panduan Lengkap & Rincian Slide Presentasi
## Pengolahan Citra & Computer Vision — Proyek EduSense (Input hingga Output)

> **Tujuan Dokumen:** Panduan terperinci untuk dibagi kepada **4 anggota tim** agar setiap pembicara memahami alur teknis, rumus & contoh perhitungan matematis, penjelasan model/metode/framework, letak kode aktual, isi slide, naskah bicara (*speaker notes*), serta persiapan tanya jawab penguji.

---

## Daftar Isi
1. [Ringkasan Pembagian 4 Orang & Alur End-to-End](#1-ringkasan-pembagian-4-orang--alur-end-to-end)
2. [Referensi Lengkap Framework, Library & Model AI](#2-referensi-lengkap-framework-library--model-ai)
3. [Bagian Orang 1 — Input Citra, Preprocessing & Persiapan Dataset (Slide 1–4)](#3-bagian-orang-1--input-citra-preprocessing--persiapan-dataset-slide-14)
4. [Bagian Orang 2 — Deteksi Perilaku Kelas: Augmentasi, YOLO & Evaluasi (Slide 5–8)](#4-bagian-orang-2--deteksi-perilaku-kelas-augmentasi-yolo--evaluasi-slide-58)
5. [Bagian Orang 3 — Pengenalan Wajah / Face Recognition Presensi (Slide 9–12)](#5-bagian-orang-3--pengenalan-wajah--face-recognition-presensi-slide-912)
6. [Bagian Orang 4 — Post-Processing Real-Time, Streaming & Output Akhir (Slide 13–16)](#6-bagian-orang-4--post-processing-real-time-streaming--output-akhir-slide-1316)
7. [Bank Tanya Jawab Penguji (Q&A Teknis)](#7-bank-tanya-jawab-penguji-qa-teknis)

---

## 1. Ringkasan Pembagian 4 Orang & Alur End-to-End

### 1.1 Diagram Alur Pipeline Computer Vision (Input → Output)

```mermaid
flowchart LR
    A["INPUT<br/>Webcam / IP Camera<br/>(640x480, 30 FPS)"] --> B["ORANG 1<br/>Preprocessing & Dataset<br/>Blur Filter, Unstacking,<br/>Auto-Label, Split"]
    B --> C["ORANG 2<br/>Deteksi Perilaku (YOLO)<br/>Augmentasi, Arsitektur,<br/>Training & Evaluasi"]
    A --> C
    A --> D["ORANG 3<br/>Face Recognition<br/>Dual Haar Cascade,<br/>MobileFaceNet 512-D,<br/>Cosine Similarity"]
    C --> E["ORANG 4<br/>Post-Processing & Output<br/>Filter Temporal 3x2,<br/>Asosiasi Spasial, HUD,<br/>MJPEG & Flutter/Firebase"]
    D --> E
```

### 1.2 Tabel Pembagian Tugas Tim (Total 16 Slide | Estimasi ±12–16 Menit)

| Pembicara | Slide | Tahap Pipeline | Fokus Materi Utama | File Kode Tanggung Jawab | Durasi |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **Orang 1** | 1 – 4 | **Input & Preprocessing** | Akuisisi kamera, deteksi *black frame*, filter blur (Laplacian), *unstacking* citra, auto-labeling (Haar & Pose), Block-Temporal Split (1.787 citra) | `data_processing/clean_wajah.py`, `fix_dataset.py`, `clean_cctv.py`, `auto_label.py`, `auto_label_pose.py`, `bbox_reviewer.py`, `training/split_data.py` | ±3–4 mnt |
| **Orang 2** | 5 – 8 | **Deteksi Perilaku (YOLO)** | Augmentasi citra (HSV, geometri, Mosaic/Mixup/Erasing), arsitektur YOLO (Backbone–Neck–Head), komparasi YOLOv5s vs YOLOv8s vs YOLO26s, perhitungan Confusion Matrix | `training/train_config.yaml`, `train_yolo.py`, `train_compare.py`, `hitung_akurasi_matriks.py`, `tampilkan_arsitektur_tabel.py`, `backend/models/best.pt` | ±3–4 mnt |
| **Orang 3** | 9 – 12 | **Pengenalan Wajah (Presensi)** | Dual Haar Cascade (`strict_live`: IoU + kontras), preprocessing `112×112` & normalisasi blob, CNN MobileFaceNet ONNX (512-D), aljabar linier manual NumPy (L2-Norm, Centroid, Cosine Similarity), validasi multi-frame | `backend/face_recognizer_manual.py`, `backend/register_wajah.py`, `backend/test_presensi_kamera_realtime.py`, `backend/models/mobilefacenet.onnx` | ±3–4 mnt |
| **Orang 4** | 13 – 16 | **Post-Processing & Output** | Filter temporal tidur (grid 3×2), asosiasi spasial tidur-ke-NIM, rendering BBox/HUD (`addWeighted`), auto-crop bukti `<15 KB`, multithreading MJPEG, sinkronisasi Firebase & UI Flutter | `backend/api_server.py`, `backend/test_kamera_realtime.py`, `frontend/lib/screens/monitoring_screen.dart`, `presensi_screen.dart`, `registrasi_wajah_screen.dart` | ±3–4 mnt |

---

## 2. Referensi Lengkap Framework, Library & Model AI

Seluruh anggota tim wajib memahami peran tiap framework dan model berikut agar penjelasan konsisten saat sesi tanya jawab.

### 2.1 Framework & Library yang Digunakan

| Framework / Library | Versi di Proyek | Peran & Kegunaan Spesifik di EduSense |
| :--- | :--- | :--- |
| **OpenCV (`opencv-python`)** | `>= 4.8.0` | Tulang punggung pengolahan citra: menangkap video (`cv2.VideoCapture`), mengubah ruang warna (`cv2.cvtColor`), *resize* (`cv2.resize`), operator ketajaman **Laplacian** (`cv2.Laplacian`), *Histogram Equalization* (`cv2.equalizeHist`), detektor **Haar Cascade** (`cv2.CascadeClassifier`), menjalankan model **ONNX** (`cv2.dnn.readNetFromONNX`), normalisasi tensor (`cv2.dnn.blobFromImage`), menggambar bounding box & HUD (`cv2.rectangle`, `cv2.putText`, `cv2.addWeighted`), serta kompresi JPEG (`cv2.imencode`). |
| **Ultralytics** | `>= 8.3.0` | Framework Deep Learning khusus keluarga **YOLO**. Digunakan untuk pelatihan model (`model.train`), augmentasi citra otomatis, komparasi multi-model (YOLOv5s, YOLOv8s, YOLO26s), estimasi pose (`yolov8s-pose.pt`), dan inferensi deteksi real-time (`model.predict`). |
| **PyTorch (`torch` + CUDA)** | Backend Ultralytics | Mesin komputasi tensor di balik Ultralytics. Menyediakan akselerasi GPU NVIDIA (**CUDA** / opsional **FP16**), mode inferensi hemat memori (`torch.inference_mode()`), dan inspeksi bentuk tensor antar-layer (*forward hooks*). |
| **ONNX Runtime / OpenCV DNN** | Model `.onnx` | Format standar terbuka untuk menyimpan arsitektur dan bobot **MobileFaceNet** (`mobilefacenet.onnx`). Memungkinkan inferensi CNN wajah super ringan langsung melalui modul `cv2.dnn` tanpa perlu menginstal TensorFlow atau DeepFace. |
| **NumPy (`numpy`)** | `>= 1.24.0` | Representasi citra sebagai array 3D `(H, W, 3)` bertipe `uint8`, operasi statistik piksel (`mean`, `std`, `var`), komposisi grid gambar (`hstack`, `vstack`), serta **komputasi aljabar linier manual** untuk face recognition: L2-Norm, rata-rata Centroid, *dot product* Cosine Similarity, Euclidean Distance, dan penyimpanan cache terkompresi (`.npz`). |
| **FastAPI & Uvicorn** | `>= 0.100.0` | Backend server asinkron Python (`api_server.py`) yang mengelola *background thread* kamera (`CameraManager`), proteksi keamanan JWT + validasi Pydantic v2, REST API deteksi/presensi, serta live streaming **MJPEG** (`StreamingResponse`). |
| **Firebase RTDB & Flutter** | Dart / Flutter | **Firebase Realtime Database** berfungsi sebagai jembatan data real-time (status fokus/tidur, kehadiran, bukti foto Base64) menuju aplikasi mobile/web **Flutter** yang digunakan dosen. |

### 2.2 Ringkasan 4 Model Computer Vision dalam Proyek

| No | Nama Model | File Bobot | Tugas Spesifik | Input → Output |
| :-: | :--- | :--- | :--- | :--- |
| 1 | **YOLO26s (Custom EduSense)** | `backend/models/best.pt` (~20.3 MB, `yolo26s.yaml`) | Model utama deteksi perilaku kelas: `0: wajah` (memperhatikan) & `1: head_down` (tertidur/menunduk). *(Fallback darurat `yolov8n.pt` hanya dipakai jika `best.pt` tidak ada)*. | Citra RGB `640×640` (CUDA) atau `320×320` (CPU) → Daftar `[x1, y1, x2, y2, conf, cls_id]`. |
| 2 | **YOLOv8s-Pose** | `yolov8s-pose.pt` (offline preprocessing) | Estimasi 17 keypoint tubuh manusia (mata, hidung, bahu) untuk *auto-labeling* dataset `wajah` vs `head_down`. | Citra CCTV `640×640` → Bounding box orang + 17 titik keypoint `(x, y, confidence)`. |
| 3 | **Haar Cascade (Viola-Jones)** | `haarcascade_frontalface_alt2/default/alt.xml` | Deteksi lokasi wajah frontal jarak dekat pada presensi live (`strict_live`) & registrasi wajah di API. | Citra Grayscale `(H, W)` → Daftar koordinat wajah `(x, y, w, h)`. |
| 4 | **MobileFaceNet (CNN)** | `backend/models/mobilefacenet.onnx` (~13.6 MB) | Ekstraksi fitur biometrik wajah (*Deep Metric Learning*) menjadi vektor identitas unik. | Potongan wajah RGB `112×112` ternormalisasi `[-1, 1]` → Vektor embedding **512 dimensi**. |

---

## 3. Bagian Orang 1 — Input Citra, Preprocessing & Persiapan Dataset (Slide 1–4)

### 3.1 Rincian Slide (Slide 1 – Slide 4)

#### Slide 1 — Judul & Peta End-to-End Computer Vision EduSense
- **Poin di Slide:**
  - Judul: *Pengolahan Citra & Computer Vision pada Sistem Smart Classroom EduSense*
  - Alur 4 Tahap: **Input & Preprocessing** → **Deteksi Perilaku (YOLO)** → **Pengenalan Wajah (MobileFaceNet)** → **Post-Processing & Output Mobile**.
  - Dua masalah utama yang diselesaikan: **"Siapa mahasiswanya?"** (Presensi) dan **"Apa perilakunya?"** (Fokus vs Tidur).
- **Visual:** Diagram alur 4 kotak berwarna sesuai bagian 4 pembicara.
- **Speaker Notes:** *"Selamat pagi/siang Bapak/Ibu. Hari ini tim kami akan membedah secara lengkap alur pengolahan citra dan computer vision pada proyek EduSense dari input kamera sampai output di aplikasi dosen, dibagi menjadi 4 bagian oleh 4 pembicara."*

#### Slide 2 — Akuisisi Input Video & Pemeriksaan Kualitas Frame
- **Poin di Slide:**
  - **Akuisisi Frame (`CameraManager`):** Mendukung webcam laptop/USB (`CAP_DSHOW`, `CAP_MSMF`) dan IP Camera RTSP/HTTP (`CAP_FFMPEG`).
  - **Standardisasi Dimensi:** Setiap frame diubah ke **`640×480` piksel** (30 FPS, `CAP_PROP_BUFFERSIZE = 1`).
  - **Deteksi *Black Frame* (Kamera Tertutup):** Diperiksa tiap 10 frame; jika rata-rata intensitas seluruh piksel `< 3.0` selama ≥ 3 pengecekan → sistem menampilkan peringatan *privacy shutter* dan menghentikan inferensi presensi.
  - **Pengukuran Fokus Live:** Skor ketajaman **Variance of Laplacian** dihitung real-time pada `test_kamera_realtime.py`.
- **Visual:** Screenshot tampilan kamera normal vs frame gelap/blur.
- **Speaker Notes:** *"Tahap pertama adalah akuisisi input. Frame diseragamkan ke 640×480 piksel dengan buffer minimum agar tidak lag. Kami juga menambahkan pengecekan otomatis intensitas rata-rata piksel untuk mendeteksi kamera tertutup."*

#### Slide 3 — Pengolahan Citra Dataset: Filter Blur & Unstacking Geometris
- **Poin di Slide:**
  - **1. Penyaringan Foto Wajah Blur (`clean_wajah.py`):** Konversi Grayscale → hitung **Variance of Laplacian** → buang foto dengan skor `≤ 100.0` → ambil maks. **15 foto tertajam** secara merata per mahasiswa.
  - **2. Temporal Subsampling CCTV (`clean_cctv.py`):** Ambil 1 setiap 10 frame video mentah agar tidak banyak frame identik.
  - **3. Perbaikan Citra Bertumpuk (`fix_dataset.py`):** 716 citra awal berukuran `368×416` (2 gambar bertumpuk vertikal). Solusi: potong paruh atas (`img[:208, :]` → `368×208`), hapus kotak duplikat paruh bawah (`yc ≥ 0.5`), dan kalibrasi ulang koordinat YOLO (`y_baru = y × 2`, `h_baru = h × 2`).
- **Visual:** Ilustrasi *before–after* citra bertumpuk `368×416` → `368×208` + contoh perbandingan foto blur vs tajam beserta nilai Laplacian-nya.
- **Speaker Notes:** *"Kualitas model AI sangat bergantung pada kebersihan citra. Pada dataset wajah kami membuang foto blur memakai operator Laplacian, sedangkan pada dataset CCTV kami memperbaiki 716 citra bertumpuk sekaligus menghitung ulang koordinat bounding box-nya secara matematis."*

#### Slide 4 — Auto-Labeling Multi-Metode & Block-Temporal Split
- **Poin di Slide:**
  - **3 Metode Auto-Labeling (`0: wajah`, `1: head_down`):**
    1. **Haar Cascade** (`auto_label.py`): Deteksi wajah frontal → konversi piksel ke format YOLO `[0, 1]`.
    2. **YOLOv8s-Pose + Propagasi Temporal** (`auto_label_pose.py`): Analisis posisi relatif keypoint kepala vs bahu (`dy < 0.18` → `head_down`) + interpolasi kotak hilang akibat oklusi laptop (gap ≤ 15 frame, `IoU > 0.30`).
    3. **Review & Edit Manual** (`bbox_reviewer.py`): Aplikasi editor bounding box berbasis OpenCV.
  - **Block-Temporal Split (`split_data.py`):** Membagi **1.787 citra** secara berurutan waktu (**70% Train / 15% Val / 15% Test**) per skenario/person/part → **bebas data leakage**.
- **Visual:** Screenshot `bbox_reviewer.py` + diagram perbandingan *Random Split* (bocor) vs *Block-Temporal Split* (aman).
- **Speaker Notes:** *"Sebanyak 1.787 citra dilabeli menggunakan kombinasi Haar Cascade, YOLOv8-Pose dengan propagasi temporal, dan koreksi manual. Lalu data dibagi per blok waktu agar data uji benar-benar belum pernah dilihat model. Selanjutnya, [Nama Orang 2] akan menjelaskan tahap pelatihan dan arsitektur model YOLO."*

---

### 3.2 Bedah Metode & Perhitungan Matematis (Bekal Teknis Orang 1)

#### A. Konversi Ruang Warna BGR → Grayscale (`cv2.cvtColor`)
Sebelum deteksi blur atau Haar Cascade, citra 3 kanal (Biru, Hijau, Merah) diubah menjadi 1 kanal intensitas keabuan (*luminance*) menggunakan pembobotan sensitivitas mata manusia (standar ITU-R BT.601):

$$I_{\text{gray}}(x,y) = 0.299 \cdot R(x,y) + 0.587 \cdot G(x,y) + 0.114 \cdot B(x,y)$$

- **Contoh:** Jika 1 piksel memiliki nilai RGB $(R=200, G=150, B=100)$:
  $$I_{\text{gray}} = 0.299(200) + 0.587(150) + 0.114(100) = 59.8 + 88.05 + 11.4 = 159.25 \approx 159$$

#### B. Deteksi Ketajaman / Blur dengan Variance of Laplacian (`clean_wajah.py` & `test_kamera_realtime.py`)
**Laplacian** adalah turunan spasial orde kedua ($\nabla^2 I$) yang mendeteksi perubahan intensitas tajam (tepi/detail). OpenCV menerapkan konvolusi kernel $3 \times 3$:

$$K_{\text{Laplacian}} = \begin{bmatrix} 0 & 1 & 0 \\ 1 & -4 & 1 \\ 0 & 1 & 0 \end{bmatrix}$$

Nilai respons tiap piksel adalah:
$$L(x,y) = I(x+1,y) + I(x-1,y) + I(x,y+1) + I(x,y-1) - 4I(x,y)$$

Kemudian dihitung **variansi** dari seluruh matriks hasil konvolusi $L$:
$$\text{FM} = \text{Var}(L) = \frac{1}{M \cdot N} \sum_{x,y} \big(L(x,y) - \mu_L\big)^2$$

- **Interpretasi & Contoh:**
  - **Citra Blur:** Transisi antar-piksel landai → nilai $L(x,y)$ hampir semua mendekati `0` → variansi kecil (misal `FM = 38.4 ≤ 100.0` → **Dibuang**).
  - **Citra Tajam:** Tepi mata, hidung, dan kacamata kontras tinggi → nilai $L(x,y)$ bervariasi ekstrem positif & negatif → variansi besar (misal `FM = 245.7 > 100.0` → **Disimpan**).

#### C. Unstacking & Rekalkulasi Koordinat YOLO (`fix_dataset.py`)
Citra awal bertumpuk dua frame identik secara vertikal: tinggi $H_{\text{lama}} = 416$, lebar $W = 368$. Saat dipotong paruh atas menjadi $H_{\text{baru}} = 208$ (setengah dari tinggi awal):
- Koordinat piksel absolut atas tidak berubah: $y_{\text{px}} = y_c \cdot 416$.
- Saat dinormalisasi ulang terhadap tinggi baru `208`:
  $$y_{c,\text{baru}} = \frac{y_{\text{px}}}{208} = \frac{y_c \cdot 416}{208} = 2 \cdot y_c, \qquad h_{\text{baru}} = \frac{h \cdot 416}{208} = 2 \cdot h$$
- **Contoh Numerik:**
  - Kotak 1 (paruh atas): `0 0.450 0.220 0.180 0.120` → karena $y_c = 0.220 < 0.5$, dipertahankan dan dikalibrasi menjadi `0 0.450 0.440 0.180 0.240`.
  - Kotak 2 (paruh bawah): `0 0.450 0.720 0.180 0.120` → karena $y_c = 0.720 \ge 0.5$, **dihapus** (duplikat).

#### D. Konversi Koordinat Piksel OpenCV ke Format YOLO (`auto_label.py`)
Jika pada gambar `640×480` terdeteksi wajah di kiri-atas $(x=200, y=100)$ dengan lebar $w=120$ dan tinggi $h=120$:

$$x_c = \frac{x + w/2}{W} = \frac{200 + 60}{640} = 0.406250, \qquad y_c = \frac{y + h/2}{H} = \frac{100 + 60}{480} = 0.333333$$
$$w_n = \frac{w}{W} = \frac{120}{640} = 0.187500, \qquad h_n = \frac{h}{H} = \frac{120}{480} = 0.250000$$
Baris tersimpan di `.txt`: `0 0.406250 0.333333 0.187500 0.250000`.

#### E. Klasifikasi Pose `wajah` vs `head_down` & Propagasi IoU (`auto_label_pose.py`)
YOLOv8s-Pose mendeteksi keypoint kepala (indeks `0`: hidung, `1–2`: mata, `3–4`: telinga) dan bahu (`5`: bahu kiri, `6`: bahu kanan). Dihitung jarak vertikal ternormalisasi lebar bahu ($dy$):

$$dy = \frac{y_{\text{bahu}} - y_{\text{kepala}}}{\max(w_{\text{bahu}},\ 15.0)}$$

*(Ingat: pada koordinat citra OpenCV, sumbu $y$ bertambah ke **bawah**).*
- **Contoh 1 (Siswa Memperhatikan):** Kepala di $y = 140$, bahu di $y = 220$, lebar bahu $w_{\text{bahu}} = 100$:
  $$dy = \frac{220 - 140}{100} = 0.80 \ge 0.18 \implies \text{Kelas } 0\ (\texttt{wajah})$$
- **Contoh 2 (Siswa Menunduk/Tidur):** Kepala turun sejajar bahu di $y = 210$, bahu di $y = 220$, lebar bahu $w_{\text{bahu}} = 100$:
  $$dy = \frac{220 - 210}{100} = 0.10 < 0.18 \implies \text{Kelas } 1\ (\texttt{head\_down})$$
- **Propagasi Temporal dengan IoU:** Jika pada frame ke-$i$ box `head_down` hilang (kepala turun penuh di balik laptop), namun muncul lagi di frame sebelum dan sesudahnya (jarak $\le 15$ frame) dengan **Intersection over Union (IoU) > 0.30**, maka box otomatis diinterpolasi:
  $$\text{IoU}(A, B) = \frac{\text{Area}(A \cap B)}{\text{Area}(A) + \text{Area}(B) - \text{Area}(A \cap B)}$$

---

## 4. Bagian Orang 2 — Deteksi Perilaku Kelas: Augmentasi, YOLO & Evaluasi (Slide 5–8)

### 4.1 Rincian Slide (Slide 5 – Slide 8)

#### Slide 5 — Augmentasi Citra untuk Ketahanan Kondisi Kelas
- **Poin di Slide:**
  - Mengatasi keterbatasan kondisi fisik kelas (lampu proyektor redup, jarak bangku belakang, wajah tertutup tangan/laptop) dengan 3 kelompok augmentasi (`train_config.yaml`, `imgsz=640`):
    1. **Fotometrik (HSV):** `hsv_h=0.015`, `hsv_s=0.7`, `hsv_v=0.4`.
    2. **Geometris:** Rotasi `±10°`, Translasi `10%`, Scale/Zoom `±50%`, Flip Horizontal `50%`.
    3. **Komposisi & Oklusi:** **Mosaic (`1.0`)**, **Mixup (`0.15`)**, **Random Erasing (`0.2`)**.
- **Visual:** Contoh grid gambar training hasil Mosaic & variasi brightness.
- **Speaker Notes:** *"Agar model tidak hanya hafal satu kondisi ruangan, setiap citra latihan diaugmentasi secara on-the-fly: variasi cahaya HSV, rotasi dan zoom untuk simulasi bangku belakang, serta Mosaic dan Random Erasing untuk simulasi oklusi."*

#### Slide 6 — Arsitektur Model Utama: YOLO26s (`best.pt`)
- **Poin di Slide:**
  - **Prinsip End-to-End One-Stage Detector:** Prediksi lokasi dan klasifikasi 2 kelas (`wajah`, `head_down`) dalam satu lintasan jaringan **tanpa pasca-proses NMS (*native NMS-free*)**.
  - **3 Bagian Arsitektur `yolo26s.yaml` di dalam `best.pt`:**
    1. **Backbone (`Conv` + `C3k2` + `SPPF` + `PSA`):** Ekstraksi fitur visual dari tepi rendah hingga semantik tinggi, diperkuat blok **PSA (*Partial Self-Attention*)** untuk fokus pada area penting (wajah & postur menunduk).
    2. **Neck (FPN + PANet berbasis `C3k2`):** Fusi fitur multi-skala (`80×80`, `40×40`, `20×20`) agar objek kecil (baris belakang) dan besar (baris depan) sama-sama akurat.
    3. **End-to-End Detection Head (`one2one` / `end2end`, *DFL-free*):** Memprediksi koordinat kotak secara langsung tanpa *Distribution Focal Loss* dan tanpa *Non-Maximum Suppression*.
  - **Spesifikasi Bobot Terlatih (`best.pt`):** **~9,5 juta parameter**, **20,9 GFLOPs** (~20,3 MB) — lebih ringan dari YOLOv8s (11,1 juta param, 28,6 GFLOPs) — diakselerasi **GPU NVIDIA CUDA** (`torch.inference_mode()`).
- **Visual:** Diagram alur Backbone (`C3k2` + `SPPF` + `PSA`) → Neck (PANet) → End-to-End Head (`one2one`) + hasil inspeksi layer `best.pt`.
- **Speaker Notes:** *"Model utama yang terpasang di backend adalah YOLO26s. Arsitekturnya memakai blok C3k2 dan Partial Self-Attention di Backbone, Neck PANet untuk deteksi multi-skala, serta End-to-End Head yang bebas NMS sehingga lebih ringan dan cepat untuk streaming real-time dibanding YOLOv8s."*

#### Slide 7 — Komparasi Multi-Model YOLO & Konfigurasi Pelatihan
- **Poin di Slide:**
  - **Eksperimen Apple-to-Apple (`train_compare.py`):** Semua model dilatih dengan hyperparameter identik: `epochs=50`, `patience=15` (early stopping), `batch=16`, `imgsz=640`, optimizer **`AdamW`** (`lr0=0.001`, `lrf=0.01`).
  - **3 Model yang Dibandingkan:**
    - **YOLOv5s:** *Anchor-based*, modul `C3`.
    - **YOLOv8s:** *Anchor-free*, modul `C2f`, *Distribution Focal Loss (DFL)*.
    - **YOLO26s:** Regresi *DFL-free*, *native NMS-free End-to-End* (latensi inferensi lebih rendah).
  - **Metrik Pembanding:** `mAP@50`, `mAP@50-95`, Precision, Recall, ukuran model, dan durasi training.
- **Visual:** Tabel perbandingan fitur arsitektur YOLOv5s vs YOLOv8s vs YOLO26s.
- **Speaker Notes:** *"Kami tidak asal memilih model. Kami membandingkan tiga generasi YOLO secara adil menggunakan optimizer AdamW dan augmentasi yang sama untuk mendapatkan keseimbangan terbaik antara akurasi dan kecepatan real-time."*

#### Slide 8 — Evaluasi Confusion Matrix & Perhitungan Metrik
- **Poin di Slide:**
  - **Data Uji (`hitung_akurasi_matriks.py`):** Test Split **281 gambar** berisi **561 objek ground truth** (`438 wajah`, `123 head_down`).
  - **Hasil Kunci:**
    - **Classification Accuracy:** **98.40%** (`552 / 561` benar)
    - **Recall `wajah`:** **98.17%** | **Recall `head_down`:** **99.19%** (Macro Recall: **98.68%**)
    - **F1-Score Antar-Kelas:** `wajah` **98.96%** | `head_down` **97.21%** (Macro F1: **98.09%**)
  - **Mitigasi False Alarm Background:** Mengatur threshold `conf = 0.40` saat live streaming untuk menyaring prediksi latar belakang berkeyakinan rendah.
- **Visual:** Matriks $3\times 3$ Confusion Matrix + highlight kartu metrik **98.40% Accuracy** & **99.19% Recall Tidur**.
- **Speaker Notes:** *"Hasil evaluasi pada 561 objek uji menunjukkan akurasi klasifikasi 98.40% dengan recall tidur 99.19%. Namun model ini baru mengetahui perilakunya; untuk mengetahui identitas siapa mahasiswanya, akan dipaparkan oleh [Nama Orang 3]."*

---

### 4.2 Bedah Metode & Perhitungan Matematis (Bekal Teknis Orang 2)

#### A. Mekanisme Augmentasi Citra Matematis
1. **HSV Jitter:** Piksel dikonversi `BGR → HSV`, lalu tiap kanal dikalikan faktor acak seragam:
   $$V' = \text{clip}\big(V \cdot (1 + \delta_v),\ 0,\ 255\big), \quad \delta_v \in [-0.4,\ +0.4]$$
   Artinya kecerahan gambar bervariasi dari **60% (redup)** hingga **140% (terang)**.
2. **Mixup (`mixup = 0.15`):** Superposisi linear dua citra beserta labelnya:
   $$I_{\text{mix}} = \lambda I_1 + (1 - \lambda) I_2, \quad \lambda \sim \text{Beta}(\alpha, \alpha)$$
3. **Mosaic (`mosaic = 1.0`):** Menggabungkan 4 citra acak ke dalam 1 kanvas `640×640` sehingga dalam satu batch terdapat lebih banyak objek kecil dan skenario kelas padat.

#### B. Fungsi Loss & Optimasi Pelatihan YOLO26s
Berbeda dengan YOLOv8s yang masih memakai *Distribution Focal Loss* ($\mathcal{L}_{\text{DFL}}$), **YOLO26s** menggunakan **regresi kotak langsung (*DFL-free*)**, sehingga total loss lebih ringkas:
$$\mathcal{L}_{\text{YOLO26s}} = \lambda_{\text{box}} \mathcal{L}_{\text{CIoU}} + \lambda_{\text{cls}} \mathcal{L}_{\text{BCE}}$$
*(Pada model pembanding **YOLOv8s**, ditambahkan komponen $+\,\lambda_{\text{dfl}} \mathcal{L}_{\text{DFL}}$).*
- **$\mathcal{L}_{\text{CIoU}}$ (Complete IoU Loss):** Mengukur kesesuaian kotak prediksi terhadap kotak asli berdasarkan 3 faktor: area tumpang tindih (IoU), jarak titik tengah kotak, dan rasio aspek (lebar:tinggi).
- **$\mathcal{L}_{\text{BCE}}$ (Binary Cross-Entropy):** Mengukur kesalahan probabilitas klasifikasi kelas `wajah` vs `head_down`.
- **Optimizer `AdamW`:** Memisahkan *weight decay* dari pembaruan gradien adaptif sehingga bobot lebih stabil dan tidak mudah *overfitting* dibanding SGD biasa.
- **Learning Rate Schedule:** Turun secara bertahap dari $\text{lr}_0 = 0.001$ hingga $\text{lr}_{\text{akhir}} = \text{lr}_0 \times \text{lrf} = 0.001 \times 0.01 = 0.00001$.

#### C. Mengapa YOLO26s Lebih Efisien Dibanding YOLOv5s & YOLOv8s?
- **YOLOv5s (7,2M param, 16,5 GFLOPs):** Masih *anchor-based* (butuh penentuan *anchor box*) dan wajib pasca-proses **NMS**.
- **YOLOv8s (11,1M param, 28,6 GFLOPs):** Sudah *anchor-free* (blok `C2f`), namun masih memakai `DFL` dan wajib **NMS** untuk menyaring kotak duplikat ($\text{IoU} > \tau_{\text{nms}}$).
- **YOLO26s — Model Aktif di `best.pt` (9,5M param, 20,9 GFLOPs):** Menggunakan blok **`C3k2`** + **`PSA`** (*Partial Self-Attention*), regresi *DFL-free*, dan *one-to-one head* (`end2end`) sehingga **bebas NMS** saat inferensi — latensi lebih rendah dan parameter ~15% lebih ramping daripada YOLOv8s.

#### D. Perhitungan Lengkap Confusion Matrix (`training/hitung_akurasi_matriks.py`)

**Tabel Confusion Matrix (Test Split — 281 Gambar):**

| Prediksi \ Aktual (True) | `wajah` (Aktual) | `head_down` (Aktual) | `background` (Aktual) |
| :--- | :---: | :---: | :---: |
| **Prediksi: `wajah`** | **430** ($TP_w$) | 1 ($FP_{\text{cls},w}$) | 586 ($FP_{\text{bg},w}$) |
| **Prediksi: `head_down`** | 6 ($FP_{\text{cls},h}$) | **122** ($TP_h$) | 756 ($FP_{\text{bg},h}$) |
| **Prediksi: `background` (Terlewat)** | 2 ($FN_{\text{bg},w}$) | 0 ($FN_{\text{bg},h}$) | 0 |

**Langkah Perhitungan Matematis:**

1. **Total Ground Truth (Objek Nyata):**
   - Total aktual `wajah`: $TP_w + FN_w = 430 + (6 + 2) = \mathbf{438}$
   - Total aktual `head_down`: $TP_h + FN_h = 122 + (1 + 0) = \mathbf{123}$
   - Total seluruh objek nyata: $438 + 123 = \mathbf{561}$

2. **Akurasi Klasifikasi Target (Classification Accuracy):**
   $$\text{Accuracy} = \frac{TP_w + TP_h}{\text{Total Ground Truth}} \times 100\% = \frac{430 + 122}{561} \times 100\% = \frac{552}{561} \times 100\% = \mathbf{98.40\%}$$

3. **Recall / Sensitivitas ($\frac{TP}{TP + FN}$):**
   $$\text{Recall}_{\text{wajah}} = \frac{430}{438} \times 100\% = \mathbf{98.17\%}, \qquad \text{Recall}_{\text{head\_down}} = \frac{122}{123} \times 100\% = \mathbf{99.19\%}$$
   $$\text{Macro Recall} = \frac{98.17\% + 99.19\%}{2} = \mathbf{98.68\%}$$

4. **Precision Antar-Kelas (Behavioral Prediction, $\frac{TP}{TP + FP_{\text{cls}}}$):**
   $$\text{Precision}_{\text{wajah}} = \frac{430}{430 + 1} \times 100\% = \mathbf{99.77\%}, \qquad \text{Precision}_{\text{head\_down}} = \frac{122}{122 + 6} \times 100\% = \mathbf{95.31\%}$$
   $$\text{Macro Precision} = \frac{99.77\% + 95.31\%}{2} = \mathbf{97.54\%}$$

5. **F1-Score Antar-Kelas ($2 \cdot \frac{P \cdot R}{P + R}$):**
   $$F1_{\text{wajah}} = 2 \cdot \frac{99.77 \times 98.17}{99.77 + 98.17} = \mathbf{98.96\%}, \qquad F1_{\text{head\_down}} = 2 \cdot \frac{95.31 \times 99.19}{95.31 + 99.19} = \mathbf{97.21\%}$$
   $$\text{Macro F1} = \frac{98.96\% + 97.21\%}{2} = \mathbf{98.09\%}$$

6. **Catatan Transparansi (Object Precision dengan Background):**
   - Pada evaluasi default Ultralytics (`conf = 0.001` hingga `0.25`), muncul banyak $FP_{\text{bg}}$ (586 untuk wajah, 756 untuk head_down) sehingga *Object Precision* mentah menjadi $\frac{430}{430+1+586} = 42.28\%$ dan $\frac{122}{122+6+756} = 13.80\%$.
   - **Solusi di Produksi (`api_server.py`):** Ambang kepercayaan dinaikkan menjadi **`conf = 0.40`** ditambah **Filter Temporal 3 detik** sehingga false alarm latar belakang tereliminasi di live camera.

---

## 5. Bagian Orang 3 — Pengenalan Wajah / Face Recognition Presensi (Slide 9–12)

### 5.1 Rincian Slide (Slide 9 – Slide 12)

#### Slide 9 — Deteksi Wajah Live: Dual Haar Cascade (`strict_live`)
- **Poin di Slide:**
  - **Mengapa Presensi Menggunakan Haar Cascade?** Untuk webcam jarak dekat di meja dosen, deteksi wajah frontal berbasis **Dual Haar Cascade** lebih stabil dan independen dari model YOLO CCTV.
  - **3 Lapis Filter Anti False-Positive (`face_recognizer_manual.py`):**
    1. **Cascade 1 (`alt2`) + Cascade 2 (`default`):** Kandidat wajah wajib dikonfirmasi kedua cascade dengan **IoU ≥ 0.35**.
    2. **Filter Kontras Tekstur:** Area polos/dinding ditolak jika standar deviasi piksel `std(ROI) < 22.0`.
    3. **Ukuran Minimum:** `minSize = 68×68` piksel + *padding crop* konsisten **15%** (fallback ke YOLO jika mode non-live gagal).
- **Visual:** Diagram alur 3 lapis filter + perbandingan ROI tembok polos (`std < 22`, ditolak) vs ROI wajah (`std ≥ 22`, lolos).
- **Speaker Notes:** *"Pada tahap presensi, langkah pertama adalah melokalisasi wajah secara sangat ketat. Mode strict_live mewajibkan konfirmasi dua model Haar Cascade sekaligus dan mengecek kontras tekstur agar benda mati tidak pernah dianggap wajah."*

#### Slide 10 — Preprocessing Citra Wajah & Ekstraksi Fitur MobileFaceNet
- **Poin di Slide:**
  - **Arsitektur MobileFaceNet (`mobilefacenet.onnx`):** CNN ringan berbasis *Depthwise Separable Convolution* dan *Inverted Residual Blocks* (ukuran hanya ~13,6 MB), dijalankan lewat **OpenCV DNN** (mendukung CUDA FP16, tanpa DeepFace).
  - **Tahap Preprocessing Citra (`ekstraksi_embedding`):**
    1. **Resize:** Potongan wajah diubah ke dimensi standar **`112×112` piksel**.
    2. **Normalisasi Piksel (`blobFromImage`):** Skala nilai `[0, 255]` → `[-1.0, +1.0]` dengan `(I - 127.5) / 128.0`.
    3. **Swap Channel:** Konversi `BGR → RGB`.
  - **Output CNN:** **Vektor Embedding 512 dimensi** yang memetakan fitur unik wajah ke ruang metrik.
- **Visual:** Diagram blok: Crop Wajah → `112×112` → `blobFromImage` → MobileFaceNet ONNX → Vektor 512 angka.
- **Speaker Notes:** *"Setelah wajah dipotong, citra di-resize menjadi 112×112 piksel, dinormalisasi ke rentang minus satu sampai plus satu, lalu dimasukkan ke MobileFaceNet ONNX untuk menghasilkan sidik jari numerik berupa vektor 512 dimensi."*

#### Slide 11 — Aljabar Linier Manual (NumPy): L2-Norm, Centroid & Cosine Similarity
- **Poin di Slide:**
  - Seluruh pencocokan identitas dihitung transparan secara manual dengan **NumPy**:
    1. **L2-Normalization:** Memproyeksikan vektor ke *unit hypersphere* ($\|\hat{v}\|_2 = 1$).
    2. **Prototype Centroid per NIM:** Rata-rata vektor dari hingga **30 sampel foto** mahasiswa, lalu dinormalisasi L2 ulang dan disimpan ke cache `face_database_centroids.npz`.
    3. **Cosine Similarity (`np.dot`):** Mengukur kemiripan sudut antar vektor wajah input dan centroid database (`threshold = 0.52` live / `0.40` scan foto), disertai **Euclidean Distance**.
- **Visual:** Ilustrasi 2 vektor pada lingkaran satuan (sudut kecil → Cosine mendekati 1 = Cocok; sudut besar → Tidak Dikenal).
- **Speaker Notes:** *"Alih-alih memakai kotak hitam library eksternal, kami menghitung sendiri L2-Normalization, pembentukan Prototype Centroid tiap mahasiswa, serta Cosine Similarity menggunakan dot product NumPy."*

#### Slide 12 — Registrasi Sampel & Validasi Multi-Frame Presensi
- **Poin di Slide:**
  - **Registrasi Wajah Dinamis:**
    - Via **Aplikasi Flutter** (`POST /api/presensi/registrasi-sampel`): Ambil **15 sampel** wajah valid (minimal 5) → `finalize=true` langsung membangun ulang centroid di memori tanpa restart server.
    - Via **CLI** (`register_wajah.py`): Ambil **30 sampel** dengan deteksi **YOLO26s** (`best.pt`, `conf=0.45`).
  - **Validasi Multi-Frame Real-Time (`api_server.py`):**
    - Scanning dijalankan tiap **`0.65` detik** agar FPS kamera tetap lancar.
    - Wajah wajib dikenali **≥ 2 kali berturut-turut** (dalam jendela `≤ 2.2` detik) sebelum status mahasiswa berubah dari *Alpha* menjadi **Hadir / Terlambat**.
- **Visual:** Screenshot alur 2 frame konfirmasi: Frame 1 (*Verifikasi*, biru) → Frame 2 (*HADIR*, hijau).
- **Speaker Notes:** *"Untuk mencegah salah absen akibat kemiripan sesaat, wajah mahasiswa wajib terverifikasi konsisten minimal dua kali berturut-turut. Selanjutnya, bagaimana seluruh hasil deteksi disaring dan ditampilkan ke dosen akan dijelaskan oleh [Nama Orang 4]."*

---

### 5.2 Bedah Metode & Perhitungan Matematis (Bekal Teknis Orang 3)

#### A. Cara Kerja Haar Cascade (Algoritma Viola-Jones) & Histogram Equalization
1. **Haar-like Features:** Membandingkan selisih jumlah intensitas area terang dan gelap (misalnya area mata lebih gelap dari pipi, batang hidung lebih terang dari area kanan-kirinya).
2. **Integral Image:** Menghitung jumlah piksel persegi panjang mana pun hanya dalam $O(1)$ (4 operasi penjumlahan/pengurangan), membuat deteksi sangat cepat di CPU:
   $$ii(x,y) = \sum_{x' \le x,\, y' \le y} I(x', y')$$
3. **AdaBoost & Cascade Classifier:** Memilih fitur paling diskriminatif dan menyusunnya bertingkat (*cascade*) sehingga area bukan wajah langsung gugur di tahap awal.
4. **Histogram Equalization (`cv2.equalizeHist` pada mode non-live):** Meratakan sebaran intensitas menggunakan fungsi distribusi kumulatif (CDF) agar wajah yang agak gelap/redup tetap terdeteksi:
   $$s_k = \text{round}\!\left(\frac{\text{CDF}(k) - \text{CDF}_{\min}}{M\cdot N - \text{CDF}_{\min}} \times 255\right)$$

#### B. Perhitungan Filter Kontras Tekstur & IoU Dual Cascade (`strict_live`)
1. **Standar Deviasi Intensitas ROI:**
   $$\mu = \frac{1}{N}\sum_{i=1}^{N} I_i, \qquad \sigma = \sqrt{\frac{1}{N}\sum_{i=1}^{N}(I_i - \mu)^2}$$
   - **Contoh Dinding Polos:** Piksel berkisar `[180, 182, 179, 181]` → $\sigma \approx 1.1 < 22.0$ → **Ditolak**.
   - **Contoh Wajah Manusia:** Ada rambut gelap (`30`), kulit (`175`), highlight dahi (`215`) → $\sigma \approx 48.5 \ge 22.0$ → **Lolos**.
2. **IoU Dual Cascade:**
   - Misal `cascade_alt2` mendeteksi kotak $A = (100, 100, 200, 200)$ (luas $10.000$) dan `cascade_default` mendeteksi $B = (110, 105, 210, 205)$ (luas $10.000$).
   - Irisan: $x \in [110, 200]$ (lebar `90`), $y \in [105, 200]$ (tinggi `95`) → $\text{Area}(A \cap B) = 90 \times 95 = 8.550$.
   - $\text{IoU} = \frac{8.550}{10.000 + 10.000 - 8.550} = \frac{8.550}{11.450} = \mathbf{0.747} \ge 0.35 \implies$ **Wajah Terverifikasi**.

#### C. Perhitungan Normalisasi Piksel `cv2.dnn.blobFromImage`
Rumus normalisasi MobileFaceNet: $I_{\text{norm}} = \frac{I - 127.5}{128.0}$
- Piksel hitam (`0`) → $\frac{0 - 127.5}{128.0} = \mathbf{-0.996}$
- Piksel abu tengah (`127.5`) → $\frac{127.5 - 127.5}{128.0} = \mathbf{0.000}$
- Piksel putih (`255`) → $\frac{255 - 127.5}{128.0} = \mathbf{+0.996}$

#### D. Simulasi Perhitungan Manual Aljabar Linier (NumPy)
*(Disimulasikan dalam 3 dimensi untuk memudahkan penjelasan di depan kelas; di sistem asli dimensinya adalah **512**).*

Misalkan MobileFaceNet menghasilkan 2 vektor sampel wajah Mahasiswa A (NIM `E41241859`):
- Sampel 1 mentah: $v_1 = [3,\ 4,\ 0]$
- Sampel 2 mentah: $v_2 = [0.6,\ 0.8,\ 0.0]$

**Langkah 1 — L2-Normalization Tiap Sampel:**
$$\|v_1\|_2 = \sqrt{3^2 + 4^2 + 0^2} = \sqrt{25} = 5 \implies \hat{v}_1 = \left[\frac{3}{5},\ \frac{4}{5},\ 0\right] = [0.6,\ 0.8,\ 0.0]$$
$$\|v_2\|_2 = \sqrt{0.6^2 + 0.8^2 + 0^2} = 1 \implies \hat{v}_2 = [0.6,\ 0.8,\ 0.0]$$

**Langkah 2 — Prototype Centroid Mahasiswa A:**
$$c_A = \frac{\hat{v}_1 + \hat{v}_2}{2} = [0.6,\ 0.8,\ 0.0], \qquad \hat{c}_A = \frac{c_A}{\|c_A\|_2} = [0.6,\ 0.8,\ 0.0]$$

**Langkah 3 — Pencocokan Wajah Input Kamera Real-Time:**
Misalkan wajah yang masuk kamera setelah L2-Norm adalah $\hat{x} = [0.707,\ 0.707,\ 0.0]$ (sudut dekat dengan Mahasiswa A) dan dibandingkan dengan Centroid Mahasiswa B $\hat{c}_B = [-0.6,\ 0.8,\ 0.0]$:

- **Cosine Similarity dengan Mahasiswa A:**
  $$\text{Sim}(\hat{x}, \hat{c}_A) = \hat{x} \cdot \hat{c}_A = (0.707)(0.6) + (0.707)(0.8) + (0)(0) = 0.4242 + 0.5656 = \mathbf{0.9898} \ge 0.52 \implies \textbf{COCOK (Mahasiswa A)}$$
- **Cosine Similarity dengan Mahasiswa B:**
  $$\text{Sim}(\hat{x}, \hat{c}_B) = (0.707)(-0.6) + (0.707)(0.8) + 0 = -0.4242 + 0.5656 = \mathbf{0.1414} < 0.52$$
- **Euclidean Distance terhadap Mahasiswa A:**
  $$d_E(\hat{x}, \hat{c}_A) = \sqrt{(0.707 - 0.6)^2 + (0.707 - 0.8)^2 + 0} = \sqrt{0.0114 + 0.0086} = \mathbf{0.1414}$$
  *(Fakta Matematis Penting untuk Tanya Jawab: Karena kedua vektor sudah L2-Normalized, berlaku identitas pasti $d_E = \sqrt{2(1 - \text{Sim})}$ — cek: $\sqrt{2(1 - 0.9898)} = \sqrt{0.0204} \approx 0.142$!)*

---

## 6. Bagian Orang 4 — Post-Processing Real-Time, Streaming & Output Akhir (Slide 13–16)

### 6.1 Rincian Slide (Slide 13 – Slide 16)

#### Slide 13 — Filter Temporal Deteksi Tidur & Asosiasi Spasial
- **Poin di Slide:**
  - **Masalah:** Gerakan menunduk sesaat (menulis, mengambil pulpen) bisa memicu *false positive* `head_down`.
  - **1. Filter Temporal Berbasis Grid Slot (`3×2`) di `api_server.py`:**
    - `0 – < 3 detik`: Status **"Mencurigakan"** (kotak oranye).
    - `≥ 3 detik`: Dikonfirmasi **"Tertidur"** (kotak merah + penghitung durasi) di live overlay.
    - Hilang `> 2.5 detik`: Timer otomatis **di-reset**.
    - `≥ 600 detik` (10 menit): Dicatat sebagai bukti resmi **Valid Tertidur** ke riwayat & Firebase.
  - **2. Asosiasi Spasial (Jembatan Modul 2 & Modul 3):**
    - Menghubungkan koordinat pusat kotak `head_down` dengan mahasiswa terdekat yang sebelumnya dikenali wajahnya (jarak Euclidean) → sistem tahu **NIM & Nama** mahasiswa yang tertidur.
- **Visual:** Diagram *state machine* status tidur + ilustrasi grid `3×2` pada frame `640×480`.
- **Speaker Notes:** *"Prediksi mentah YOLO belum cukup untuk kelas nyata. Kami membangun filter temporal berbasis grid 3×2 agar menunduk sebentar tidak dianggap tidur, lalu mengaitkannya secara spasial ke identitas mahasiswa yang duduk di posisi tersebut."*

#### Slide 14 — Pengolahan Citra Output: HUD, Mode Diagnostik & Kompresi Bukti
- **Poin di Slide:**
  - **1. Rendering Visual Live Camera:**
    - Menggambar bounding box berkode warna + panel HUD semi-transparan (**Alpha Blending** `cv2.addWeighted` bobot `0.7 / 0.3`).
    - **3 Mode Uji Kamera (`test_kamera_realtime.py`):** Mode RGB, Mode Grayscale + *masking* box berwarna (`cv2.absdiff`), dan **Mode 3-Panel Side-by-Side** (`np.hstack` / `np.vstack`) + skor fokus Laplacian.
  - **2. Auto-Crop & Kompresi Bukti (`_encode_face_capture_data_uri`):**
    - Potong area wajah + padding **28%** → resize proporsional maks. **`240 px`** (`cv2.INTER_AREA`) → encode **JPEG quality 76** → **Base64 Data URI (`< 15 KB`)** agar ringan disimpan di Firebase RTDB.
- **Visual:** Screenshot mode 3-Panel Side-by-Side + contoh thumbnail bukti presensi hasil auto-crop.
- **Speaker Notes:** *"Untuk output visual, kami menerapkan alpha blending pada HUD dan menyediakan mode diagnostik 3 panel. Khusus bukti foto kehadiran maupun tidur, wajah otomatis di-crop dan dikompresi di bawah 15 kilobyte agar sinkronisasi cloud sangat cepat."*

#### Slide 15 — Multithreading Streaming & Output Akhir di Flutter
- **Poin di Slide:**
  - **Arsitektur Streaming Tanpa Lag (`CameraManager`):**
    - Pembacaan frame & inferensi AI berjalan pada **background thread** terpisah dengan `threading.Lock()`.
    - *Frame Skipping Adaptif:* `FRAME_SKIP = 1` (GPU CUDA, setiap frame diproses) atau `2` (CPU).
    - Encoding JPEG (`quality = 72`) disalurkan via `GET /api/kamera/frame` & **MJPEG Stream** `GET /api/video-feed` (`multipart/x-mixed-replace`).
  - **Output Akhir di Aplikasi Flutter (Sinkronisasi Real-Time Firebase):**
    - **Monitoring Screen:** Live CCTV POV, status CUDA & FPS, jumlah siswa Fokus vs Tertidur, banner peringatan.
    - **Presensi Screen:** Perubahan status otomatis (`Alpha` → `Hadir`/`Terlambat`/`Tertidur`) + riwayat & bukti capture.
- **Visual:** Screenshot `MonitoringScreen` & `PresensiScreen` di Flutter berdampingan dengan diagram alur Backend → Firebase → Flutter.
- **Speaker Notes:** *"Dengan multithreading dan streaming MJPEG, dosen dapat memantau live camera beserta status fokus, tidur, dan rekap presensi secara real-time langsung dari aplikasi Flutter yang tersinkronisasi dengan Firebase."*

#### Slide 16 — Kesimpulan Pipeline CV & Agenda Demo Langsung
- **Poin di Slide:**
  - **Ringkasan End-to-End EduSense Vision AI:**
    - **Input & Data:** 1.787 citra bersih (Laplacian filter + Unstacking + Block-Temporal Split).
    - **Dual AI Engine:** **YOLO26s** (Akurasi klasifikasi **98.40%**, Recall tidur **99.19%**) + **MobileFaceNet ONNX 512-D** (Cosine Similarity manual NumPy).
    - **Real-Time & Praktis:** Filter temporal anti false-positive, akselerasi GPU CUDA, dan output mobile Flutter.
  - **Live Demo:**
    1. Deteksi `Memperhatikan` vs `Tertidur` (uji jeda filter 3 detik).
    2. Presensi wajah real-time & tampilnya bukti foto otomatis di Flutter.
- **Visual:** 3 kartu angka pencapaian utama + label **"LIVE DEMO"**.
- **Speaker Notes:** *"Demikian pemaparan lengkap alur pengolahan citra dan computer vision EduSense dari input sampai output. Selanjutnya kami akan mendemonstrasikan sistem secara langsung."*

---

### 6.2 Bedah Metode & Perhitungan Matematis (Bekal Teknis Orang 4)

#### A. Pemetaan Grid Slot Temporal (`3×2`)
Pada resolusi frame `640×480`, setiap box `head_down` dengan pojok kiri-atas $(x_1, y_1)$ dipetakan ke slot kursi kasar:

$$\text{slot} = \left(\left\lfloor \frac{x_1}{220} \right\rfloor,\ \left\lfloor \frac{y_1}{160} \right\rfloor\right)$$

- **Contoh:** Jika `head_down` terdeteksi di $x_1 = 260, y_1 = 180$ → $\text{slot} = (\lfloor 260/220 \rfloor, \lfloor 180/160 \rfloor) = (1, 1)$. Selama mahasiswa sedikit bergeser di area bangku yang sama, slot tetap `(1, 1)` sehingga durasi tidur tetap terakumulasi:
  $$\Delta t_{\text{tidur}} = t_{\text{sekarang}} - t_{\text{mulai}}(\text{slot})$$

#### B. Asosiasi Spasial (Jarak Euclidean Tidur ↔ Identitas Wajah)
Titik tengah box `head_down` adalah $(h_{cx}, h_{cy}) = \left(\frac{x_1+x_2}{2},\ \frac{y_1+y_2}{2}\right)$. Dibandingkan terhadap posisi terakhir wajah mahasiswa yang dikenali $(k_{cx}, k_{cy})$ (maksimal 180 detik terakhir):

$$d = \sqrt{(k_{cx} - h_{cx})^2 + (k_{cy} - h_{cy})^2}$$

- **Syarat Asosiasi:** $d < \max(140,\ x_2 - x_1)$ dan memiliki jarak $d$ terkecil.
- **Contoh:** Wajah Adelia terakhir dikenali di $(300, 200)$. Beberapa detik kemudian muncul box `head_down` di $(240, 190, 370, 290)$ → pusatnya $(305, 240)$, lebar box `130`.
  $$d = \sqrt{(300 - 305)^2 + (200 - 240)^2} = \sqrt{25 + 1600} = 40.31 < 140 \implies \textbf{Terkait ke Adelia}$$

#### C. Alpha Blending HUD (`cv2.addWeighted`)
Untuk membuat latar header HUD tetap semi-transparan di atas video:

$$I_{\text{out}}(x,y) = \alpha \cdot I_{\text{overlay}}(x,y) + \beta \cdot I_{\text{frame}}(x,y) + \gamma$$

Di `api_server.py`, digunakan $\alpha = 0.7$, $\beta = 0.3$, $\gamma = 0$ dengan warna panel gelap `(20, 24, 33)`:
- Jika piksel asli video adalah `(200, 200, 200)`:
  $$I_{\text{out}} = 0.7(20) + 0.3(200) = 14 + 60 = 74 \text{ (gelap transparan sehingga teks putih mudah dibaca)}$$

#### D. Resize Proporsional & Kompresi Bukti Foto (`_encode_face_capture_data_uri`)
Misalkan wajah terdeteksi pada kotak `180×200` piksel.
1. Ditambah padding 28%: $p_x = \lfloor 180 \times 0.28 \rfloor = 50$, $p_y = \lfloor 200 \times 0.28 \rfloor = 56$ → ukuran crop `280×312`.
2. Karena sisi terpanjang `312 > 240`, dihitung skala:
   $$\text{scale} = \frac{240}{312} \approx 0.7692 \implies \text{ukuran baru} = (215 \times 240)\text{ piksel}$$
3. Interpolasi menggunakan **`cv2.INTER_AREA`** (terbaik untuk *downsampling* karena merata-rata area piksel sehingga bebas efek *aliasing*/bergerigi), lalu dikompresi JPEG `quality = 76` → di-encode Base64 menjadi `< 15 KB`.

#### E. Perhitungan Smoothed FPS (Exponential Moving Average)
Agar angka FPS di HUD tidak melompat-lompat liar antar-frame:
$$\text{FPS}_{\text{instan}} = \frac{1}{\max(t_{\text{sekarang}} - t_{\text{sebelum}},\ 10^{-5})}$$
$$\text{FPS}_{t} = 0.8 \cdot \text{FPS}_{t-1} + 0.2 \cdot \text{FPS}_{\text{instan}}$$

---

## 7. Bank Tanya Jawab Penguji (Q&A Teknis)

| No | Pertanyaan yang Sering Muncul dari Penguji | Jawaban Teknis Singkat & Tepat |
| :-: | :--- | :--- |
| 1 | **Kenapa masih menggunakan Haar Cascade di presensi, padahal sudah punya model YOLO?** | Model YOLO kami (`best.pt`) dilatih pada sudut pandang CCTV ruangan untuk perilaku (`wajah` vs `head_down`). Untuk webcam presensi jarak dekat, **Dual Haar Cascade** (`strict_live`: 2 cascade + IoU ≥ 0.35 + filter kontras `std ≥ 22`) jauh lebih ketat mencegah false-positive pada benda mati/tembok, dan sangat ringan di CPU. YOLO tetap digunakan sebagai *fallback* crop dan mesin utama deteksi perilaku tidur. |
| 2 | **Kenapa tidak memakai library DeepFace saja untuk pengenalan wajah?** | DeepFace memuat dependensi berat (TensorFlow/Keras) dan lambat untuk real-time streaming di laptop. Dengan **MobileFaceNet ONNX + OpenCV DNN + NumPy manual**, ukuran model hanya ~13,6 MB, inferensi sangat cepat, dan seluruh perhitungan matematika (L2-Norm, Centroid, Cosine Similarity) transparan serta bisa dibuktikan langsung. |
| 3 | **Kenapa memakai Cosine Similarity dan bukan Euclidean Distance saja?** | Karena vektor embedding sudah melalui **L2-Normalization** ($\|\hat{v}\|_2 = 1$), Cosine Similarity cukup dihitung lewat 1 operasi **dot product** (`np.dot`) yang sangat cepat, nilainya terukur jelas pada rentang `[-1, 1]` sehingga mudah menetapkan ambang batas (`0.52`), dan secara matematis ekuivalen monoton dengan Euclidean Distance ($d_E = \sqrt{2(1 - \text{Sim})}$). |
| 4 | **Bagaimana jika mahasiswa hanya menunduk sebentar untuk menulis atau mengambil pulpen?** | Kami menerapkan **Filter Temporal** berbasis grid slot `3×2`. Menunduk di bawah **3 detik** hanya dilabeli *"Mencurigakan"*, jika kepala terangkat lebih dari **2.5 detik** timer langsung di-reset, dan status resmi **Valid Tertidur** ke riwayat Firebase baru tercatat jika menunduk terus-menerus **≥ 10 menit (600 detik)**. |
| 5 | **Pada Confusion Matrix terlihat banyak False Positive Background, mengapa bisa begitu?** | Evaluasi mentah Confusion Matrix YOLO menangkap prediksi dengan confidence sangat rendah pada area meja/kursi. Pada implementasi live (`api_server.py`), kami menaikkan ambang kepercayaan ke **`conf = 0.40`** dan menambahkan **Filter Temporal**, sehingga deteksi palsu latar belakang tidak muncul di sistem nyata. |
| 6 | **Kenapa pembagian dataset memakai Block-Temporal Split, bukan Random Split biasa?** | Dataset kami berasal dari rekaman video CCTV yang frame-nya berurutan. Jika diacak (*random split*), frame ke-50 bisa masuk *train* dan frame ke-51 (yang hampir identik) masuk *test* — ini menyebabkan **data leakage** (akurasi tampak tinggi palsu). Dengan **Block-Temporal Split**, blok awal untuk train, tengah untuk val, akhir untuk test, sehingga evaluasi jauh lebih jujur secara ilmiah. |
| 7 | **Kenapa ukuran input MobileFaceNet `112×112` sedangkan YOLO `640×640`?** | **YOLO** melihat seluruh ruangan kelas sekaligus sehingga butuh resolusi lebih tinggi (`640×640`) agar kepala mahasiswa di baris belakang tetap terlihat. Sebaliknya, **MobileFaceNet** hanya menerima potongan (*crop*) satu wajah saja, sehingga resolusi `112×112` (standar arsitektur InsightFace/ArcFace) sudah cukup menangkap detail mata, hidung, dan mulut secara sangat cepat. |
| 8 | **Bagaimana menjaga live streaming tidak lag saat menjalankan dua model AI sekaligus?** | Kami memakai 3 teknik optimasi: (1) **Multithreading** di `CameraManager` agar loop baca kamera & inferensi tidak memblokir API; (2) **Akselerasi GPU NVIDIA CUDA** dengan `torch.inference_mode()`; dan (3) **Penjadwalan interval** — YOLO26s berjalan real-time (tiap 1 frame di CUDA / 2 frame di CPU), sedangkan Face Recognition berjalan tiap `0.65` detik. |
| 9 | **Kenapa model utama beralih dari YOLOv8s ke YOLO26s?** | **YOLO26s** (~9,5 juta parameter, 20,9 GFLOPs) lebih ringan dibanding YOLOv8s (~11,1 juta parameter, 28,6 GFLOPs), memakai blok **`C3k2` + `PSA` (*Partial Self-Attention*)**, regresi *DFL-free*, dan *one-to-one head* (*native NMS-free*) sehingga latensi inferensi real-time lebih rendah namun tetap mencapai akurasi klasifikasi **98,40%**. YOLOv8 hanya tersisa di *pose auto-labeling* offline (`yolov8s-pose.pt`), benchmark pembanding (`train_compare.py`), dan fallback darurat (`yolov8n.pt`). |
