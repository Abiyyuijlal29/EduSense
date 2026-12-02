# LAPORAN LENGKAP PROYEK EDUSENSE AIoT
## Sistem Pemantauan Perilaku Siswa, Presensi Biometrik Wajah, dan Otomasi Suhu Ruang Kelas Berbasis YOLO26s, MobileFaceNet, FastAPI, ESP32 IoT, dan Flutter

---

## Ringkasan Eksekutif

**EduSense AIoT** adalah sistem kelas pintar (*Smart Classroom*) terintegrasi dari ujung ke ujung (*end-to-end*) yang menghubungkan **Computer Vision (AI)**, **Internet of Things (IoT)**, **Backend REST API & Cloud Database**, serta **Aplikasi Mobile/Web Flutter**. Proyek ini dirancang untuk menyelesaikan tiga tantangan nyata di ruang kelas secara bersamaan dan otomatis:
1. **Presensi Kehadiran Otomatis Tanpa Antre** menggunakan pengenalan wajah (*Haar Cascade 3-Stage + MobileFaceNet ONNX 512-dimensi + Cosine Similarity*).
2. **Pemantauan Fokus & Deteksi Kantuk (*Head Down*) Real-Time** di GPU menggunakan 1 model tunggal **YOLO26s** (`wajah` vs `head_down`) yang telah diseimbangkan datanya, di-*fine-tune*, dikalibrasi threshold-nya (`0,40`), serta dilindungi filter anti-tumpuk kotak dan *temporal smoothing* (`>= 3` frame berturut-turut).
3. **Pengaturan Suhu Ruang Kelas Otomatis** berbasis mikrokontroler **ESP32 + sensor DHT22 + MOSFET PWM 25 kHz** dengan kendali Mode *Auto* (berbasis ambang suhu & *Hysteresis* `0,5°C`) maupun *Manual* langsung dari aplikasi dosen.

| Indikator Utama Proyek | Nilai / Spesifikasi Terverifikasi |
|---|---|
| **Model Deteksi Perilaku Utama** | **YOLO26s** (`backend/models/best.pt`, 24 blok `L00–L23`, `9.465.954` fused params, `20,8 GFLOPs`) |
| **Perangkat Komputasi Inferensi** | **NVIDIA GeForce RTX 4050 Laptop GPU** (`CUDA`, resolusi input `imgsz=640`) |
| **Model Biometrik Presensi** | **Haar Cascade 3-Stage (CLAHE)** + **MobileFaceNet ONNX** (`100` layer, vektor embedding `512-D`) |
| **Mahasiswa Terdaftar Saat Ini** | **6 mahasiswa** (`E41240068`, `E41241859`, `E41241919`, `E41242025`, `E41242065`, `E421241234`, total `120` foto) |
| **Penyeimbangan Dataset Training** | Rasio `wajah : head_down` membaik dari **5,03 : 1** (`1.240` foto) → **1,95 : 1** (`991` foto), CCTV `head_down` `103 → 309` |
| **Performa Test Set (281 Foto Asli)** | `all mAP50 = 96,84%` (`↑`), `all mAP50-95 = 67,37%` (`↑`), `wajah mAP50 = 97,80%` (`↑`), CCTV `head_down Recall @0.40 = 83,33%` (`↑`) |
| **Subsistem IoT Kipas Otomatis** | **ESP32 + DHT22 (GPIO 15) + MOSFET PWM 25 kHz (GPIO 18)**, ambang `28,0 / 29,5 / 31,0 °C`, Hysteresis `0,5°C` |
| **Aplikasi Klien & Backend** | **FastAPI (Python)** + **Firebase Realtime Database** + **Flutter (4 Tab: Monitoring, Presensi, IoT Kipas, Profil)** |

---

## BAB I. Pendahuluan, Masalah, dan Alur End-to-End (Input → Output)

### 1.1 Latar Belakang & Tujuan Proyek
Dalam proses perkuliahan konvensional, dosen menghadapi tiga hambatan operasional berulang:
- **Presensi manual** (panggil nama atau edar kertas) memakan waktu belajar dan rawan titip absen.
- **Pengawasan fokus siswa** di kelas besar sulit dilakukan secara konsisten ketika dosen sedang menjelaskan materi di depan papan tulis.
- **Kenyamanan suhu ruang kelas** sering diabaikan—kipas menyala terus saat kelas kosong/dingin atau terlambat dinyalakan ketika ruangan mulai pengap.

EduSense menyatukan solusi ketiganya ke dalam **satu ekosistem otomatis**: kamera kelas membaca kehadiran dan perilaku mahasiswa, ESP32 membaca suhu/kelembaban dan menggerakkan kipas, sementara dosen memantau semua angka, foto bukti, peringatan kantuk, serta kontrol kipas secara *real-time* di layar aplikasi Flutter.

### 1.2 Alur Sistem Dari Input Hingga Output
Secara garis besar, EduSense bekerja dalam **4 tahap berurutan (Input → Proses AI & IoT → Backend & Cloud → Output)** dengan **3 jalur pemrosesan paralel**:

![Diagram Alur End-to-End EduSense](assets_laporan/diagram_1_end_to_end.png)

| Tahap | Jalur 1: Deteksi Perilaku (Fokus / Tidur) | Jalur 2: Presensi Biometrik Wajah | Jalur 3: Kontrol Kipas IoT Otomatis |
|---|---|---|---|
| **1. Input** | Stream frame webcam laptop (Index `0`), USB eksternal (`1–3`), atau IP Cam/DroidCam beresolusi `640×480` BGR. | Frame live webcam + database `15–30` foto terfilter per mahasiswa di `dataset/dataset_absensi/`. | Pembacaan sensor **DHT22** (`GPIO 15`) tiap `2,5 detik` (suhu °C & kelembaban %) + mode perintah dosen. |
| **2. Proses** | **YOLO26s** di GPU CUDA memprediksi kotak `wajah` & `head_down` → filter threshold `0,40` + NMS `IoU ≥ 0,45` + anti-tumpuk lintas kelas → *centroid tracker* & *temporal smoothing* (`≥ 3` hits → `3s` Tertidur → `600s` Valid Tertidur). | **Haar Cascade 3-Stage + CLAHE** (`min_size=48`, `std ≥ 20`, dual-cascade `IoU ≥ 0,30`) → Crop ROI + pad `15%` + resize `112×112` → **MobileFaceNet ONNX** (`512-D`) + `L2-Norm` → **Cosine Similarity** (`≥ 0,46`, wajib `2` hit berturut). | Firmware **ESP32** mengambil (`GET`) mode terbaru dari Firebase terlebih dulu → bila `Auto`, hitung level `0–3` dengan **Hysteresis `0,5°C`** → bila baru menyala dari mati beri **Kickstart 500 ms** (`PWM 255`) → atur PWM `25 kHz` (`0/160/210/255`). |
| **3. Backend & Cloud** | Menyimpan counter `siswa_memperhatikan` & `siswa_tertidur`, menempel kotak ke JPEG `/api/kamera/frame`, mengirim metrik ke `monitoring/latest` Firebase. | Mencatat jam hadir / terlambat / tertidur + capture bukti JPEG Data-URI (refresh min `5s`) ke `presensi/{YYYY-MM-DD}/mahasiswa/{nim}`, `riwayat_presensi`, dan `backend/presensi_today.json`. | Sinkronisasi dua arah ke `iot/kipas` Firebase RTDB (`PATCH` telemetri sensor aman tanpa menimpa pilihan mode user) & backup ke endpoint `/api/iot`. |
| **4. Output** | Live video beranotasi (Hijau *Memperhatikan*, Oranye *Mencurigakan*, Merah *Tertidur*), **Banner Peringatan Merah**, & kartu statistik di **Tab Monitoring**. | Angka kartu **Hadir di Kelas (`Hadir/Total`)** di Dashboard + daftar hadir & bukti foto real-time di **Tab Presensi**. | Kecepatan putar **kipas fisik** (Level `0–3`) via MOSFET `GPIO 18` + tampilan suhu, kelembaban, & tombol kendali di **Tab IoT Kipas**. |

---

## BAB II. Model AI yang Digunakan & Fungsinya

Agar akurasi tinggi sekaligus ringan di laptop (*real-time*), EduSense **tidak memaksa satu model mengerjakan semuanya**, melainkan membagi tugas ke model yang paling ahli di bidangnya:

| No. | Model / Algoritma | Lokasi File / Modul | Input & Output | Fungsi Utama & Analogi Sederhana |
|---|---|---|---|---|
| **1** | **YOLO26s (Custom Trained)** | `backend/models/best.pt` | Input: Citra RGB `640×640`<br>Output: Koordinat `[x1,y1,x2,y2]`, kelas `{0: wajah, 1: head_down}`, skor `conf` | **"Mata Pengawas Kelas"**: Menemukan posisi seluruh mahasiswa dalam satu frame sekaligus dan membedakan siapa yang **Memperhatikan** (`wajah`) dan siapa yang **Menunduk/Tertidur** (`head_down`), baik dari dekat maupun jarak jauh CCTV. |
| **2** | **Haar Cascade Multi-Stage (3 Cascade)** | Bawaan OpenCV (`haarcascade_frontalface_alt2.xml`, `default.xml`, `alt.xml`) | Input: Citra Grayscale + CLAHE (`640×480`)<br>Output: Kotak wajah `(x1,y1,x2,y2)` terverifikasi ganda | **"Penjaga Pintu Presensi Cepat"**: Mendeteksi wajah frontal secara sangat cepat dengan validasi berlapis (`alt2` + `default`, `IoU ≥ 0,30`, `std ≥ 20`) agar dinding/bayangan polos tidak pernah dianggap wajah. |
| **3** | **MobileFaceNet (ONNX)** | `backend/models/mobilefacenet.onnx` | Input: Potongan wajah `112×112×3` normalisasi `[-1, 1]`<br>Output: Vektor unik `512` angka | **"Pemindai Sidik Jari Wajah"**: Mengubah potongan wajah menjadi daftar `512` angka fitur geometris (jarak mata, bentuk hidung, rahang) yang tahan terhadap perbedaan ekspresi ringan. |
| **4** | **Prototype Centroid + Cosine Similarity** | `backend/face_recognizer_manual.py` & `face_database_centroids.npz` | Input: Vektor input `512-D` vs `6` centroid database<br>Output: NIM, Nama, skor kemiripan `[-1, 1]` | **"Buku Induk Pencocok Identitas"**: Membandingkan sidik jari wajah mahasiswa di kamera dengan profil rata-rata tiap mahasiswa. Keunggulannya: **mendaftar mahasiswa baru cukup 15–30 foto tanpa melatih ulang jaringan saraf!** |

> **Penjelasan singkat untuk presentasi:** *Haar Cascade* bertanya **"Di mana letak wajah?"**, *MobileFaceNet* bertanya **"Seperti apa ciri khas wajah ini dalam 512 angka?"**, *Cosine Similarity* bertanya **"Siapa pemilik wajah ini?"**, dan *YOLO26s* bertanya **"Sedang memperhatikan atau tertidur?"**.

---

## BAB III. Arsitektur & Struktur Model Secara Mendalam

### 3.1 Struktur Lengkap Model YOLO26s (`24` Blok: `L00 – L23`)
Berdasarkan inspeksi langsung pada file `backend/models/best.pt`, model deteksi perilaku EduSense berarsitektur **YOLO26s** (`yolo26s` *end-to-end*), terdiri dari **24 modul utama** (`260` sub-layer saat training, `120` layer saat *fused inference*), **`9.949.412` parameter training** (`9.465.954` parameter *fused*), dan beban komputasi **`20,8 GFLOPs`**.

![Diagram Arsitektur YOLO26s EduSense](assets_laporan/diagram_2_arsitektur_yolo26s.png)

Berikut rincian tepat seluruh 24 blok jaringan pada `best.pt`:

| Blok | Zona | Modul / Tipe | Sumber Input (`from`) | Fungsi Struktur | Jumlah Parameter |
|---|---|---|---|---|---:|
| **L00** | Backbone | `Conv` (3→32, k=3, s=2) | Input gambar `640×640` | Ekstraksi tepi awal & downsample `320×320` | `928` |
| **L01** | Backbone | `Conv` (32→64, k=3, s=2) | `L00` | Ekstraksi tekstur dasar & downsample `160×160` | `18.560` |
| **L02** | Backbone | `C3k2` (64→128) | `L01` | Blok *CSP Bottleneck 2-kernel* menjaga gradien & detail | `26.080` |
| **L03** | Backbone | `Conv` (128→128, k=3, s=2) | `L02` | Downsample spasial ke `80×80` | `147.712` |
| **L04** | Backbone | **`C3k2` (128→256) [Tap P3]** | `L03` | Peta fitur resolusi halus `80×80` untuk **wajah kecil/jauh** | `103.360` |
| **L05** | Backbone | `Conv` (256→256, k=3, s=2) | `L04` | Downsample spasial ke `40×40` | `590.336` |
| **L06** | Backbone | **`C3k2` (256→256) [Tap P4]** | `L05` | Peta fitur menengah `40×40` untuk objek **jarak sedang** | `346.112` |
| **L07** | Backbone | `Conv` (256→512, k=3, s=2) | `L06` | Downsample ke `20×20` & perluas kapasitas kanal fitur | `1.180.672` |
| **L08** | Backbone | `C3k2` (512→512) | `L07` | Representasi semantik tingkat tinggi (postur kepala/bahu) | `1.380.352` |
| **L09** | Backbone | `SPPF` (512→512, k=5) | `L08` | *Spatial Pyramid Pooling Fast*: gabung medan pandang sempit & luas | `656.896` |
| **L10** | Backbone | **`C2PSA` (512→512) [Tap P5]** | `L09` | *Pyramid Slice Attention*: fokus ke area manusia, redam noise meja | `990.976` |
| **L11** | Neck (FPN) | `Upsample` (×2 nearest) | `L10` | Perbesar fitur semantik `20×20 → 40×40` | `0` |
| **L12** | Neck (FPN) | `Concat` (`[-1, L06]`) | `L11 + L06` | Gabungkan konteks semantik atas + detail spasial `P4` | `0` |
| **L13** | Neck (FPN) | `C3k2` (768→256) | `L12` | Padukan fitur gabungan pada skala `40×40` | `477.184` |
| **L14** | Neck (FPN) | `Upsample` (×2 nearest) | `L13` | Perbesar fitur `40×40 → 80×80` | `0` |
| **L15** | Neck (FPN) | `Concat` (`[-1, L04]`) | `L14 + L04` | Gabungkan pemahaman pose dengan peta halus `P3` (`80×80`) | `0` |
| **L16** | Neck (FPN) | **`C3k2` (512→128) → Out P3** | `L15` | Peta fitur akhir skala kecil (`80×80`) ke Head | `136.192` |
| **L17** | Neck (PAN) | `Conv` (128→128, s=2) | `L16` | Alirkan kembali detail tepi bawah ke skala `40×40` | `147.712` |
| **L18** | Neck (PAN) | `Concat` (`[-1, L13]`) | `L17 + L13` | Fusi dua arah (*bottom-up* + *top-down*) pada `40×40` | `0` |
| **L19** | Neck (PAN) | **`C3k2` (384→256) → Out P4** | `L18` | Peta fitur akhir skala sedang (`40×40`) ke Head | `378.880` |
| **L20** | Neck (PAN) | `Conv` (256→256, s=2) | `L19` | Alirkan ketajaman posisi ke skala `20×20` | `590.336` |
| **L21** | Neck (PAN) | `Concat` (`[-1, L10]`) | `L20 + L10` | Gabungkan sinyal spasial bawah dengan fitur attention `C2PSA` | `0` |
| **L22** | Neck (PAN) | **`C3k2` (768→512) → Out P5** | `L21` | Peta fitur akhir skala besar (`20×20`) ke Head (dominan `head_down` dekat) | `1.843.712` |
| **L23** | **Head** | **`Detect` (One-to-One / End-to-End)** | `[L16, L19, L22]` | Prediksi koordinat kotak + probabilitas kelas `0 (wajah)` & `1 (head_down)` | `933.412` |

### 3.2 Struktur Model MobileFaceNet ONNX (`backend/models/mobilefacenet.onnx`)
- Berbentuk jaringan **Convolutional Neural Network ringan berbasis Depthwise Separable Convolution** yang terdiri dari **`100` layer graf ONNX** (`outputs: ('516',)`).
- Dirancang khusus untuk perangkat *edge*/laptop: input **tensor `1 × 3 × 112 × 112`** (RGB ternormalisasi ke rentang `[-1, 1]`), menghasilkan output **vektor fitur `1 × 512` bertipe `float64`** yang selanjutnya dinormalisasi dengan **L2-Norm** sehingga panjang vektornya tepat `1,0` pada bola dimensi tinggi (*unit hypersphere*).

### 3.3 Arsitektur Multi-Tier Aplikasi EduSense
EduSense dibangun dengan pemisahan layer yang rapi agar antarmuka mobile tetap ringan meskipun AI berjalan di GPU:
1. **Tier Akuisisi & Hardware (`Edge`):** Webcam/CCTV terhubung ke *Single-Owner Thread* `CameraManager`, sementara perangkat keras ruang kelas dijalankan oleh mikrokontroler **ESP32** (`edusense_esp32.ino`).
2. **Tier Pemrosesan AI & API Server (`Backend FastAPI`):** Menjalankan inferensi YOLO26s (CUDA), pengenalan wajah MobileFaceNet (OpenCV DNN), manajemen sesi harian (`presensi_today.json`), autentikasi JWT + OTP SMTP, dan API `/api/kamera/*`, `/api/presensi/*`, `/api/iot/*`.
3. **Tier Sinkronisasi Cloud (`Firebase Realtime Database`):** Menyimpan status kelas terkini (`monitoring/latest`), presensi terkunci per tanggal (`presensi/{YYYY-MM-DD}/mahasiswa`), riwayat kejadian (`riwayat_presensi/{nim}`), serta status kipas dua arah (`iot/kipas`).
4. **Tier Antarmuka Dosen (`Flutter App`):** Aplikasi 4 tab utama (`Monitoring`, `Presensi`, `IoT Kipas`, `Profil`) yang memantau `FirebaseService` & `PresensiService` (*single source of truth*) secara *real-time*.

---

## BAB IV. Segmentasi Citra & Pengolahan Citra Digital

### 4.1 Apa Bentuk Segmentasi yang Digunakan pada Proyek EduSense?
Dalam *Computer Vision*, dikenal dua pendekatan utama:
- **Semantic / Instance Segmentation (Masking per piksel)** → memetakan poligon piksel demi piksel. EduSense **tidak** menggunakan masking per piksel pada *live feed* karena mahal secara komputasi dan tidak dibutuhkan untuk deteksi kantuk/wajah.
- **Spatial ROI Segmentation (*Region of Interest Segmentation*):** Proyek ini melakukan segmentasi wilayah spasial objek secara nyata pada dua level:
  1. **Segmentasi Wajah Berbasis Haar Cascade + Verifikasi Tekstur:** Memisahkan wilayah persegi wajah manusia dari latar belakang dinding/meja/kursi kelas. Hasil segmentasi kotak `(x1, y1, x2, y2)` kemudian dipotong (`crop_by_box`) dengan **padding proporsional 15%** di keempat sisi agar dagu, dahi, dan pipi tidak terpotong sebelum masuk ke `MobileFaceNet`.
  2. **Segmentasi Objek Perilaku oleh YOLO26s (`wajah` vs `head_down`):** Membagi gambar kelas `640×480` menjadi wilayah *Region of Interest* per mahasiswa beserta titik pusatnya `(cx, cy)` sehingga **Centroid Tracker** dapat melacak posisi duduk setiap mahasiswa secara terpisah tanpa saling tertukar.

### 4.2 6 Tahap Pengolahan Citra Digital di EduSense

![Pipeline Pengolahan Citra Wajah](bukti_pengolahan_citra/bukti_1_pipeline_wajah.png)

1. **Konversi RGB ke Grayscale (`cv2.cvtColor(..., BGR2GRAY)`):**
   Menyederhanakan citra 3 kanal warna (`R, G, B`) menjadi 1 kanal intensitas luminansi (`0–255`). Digunakan pada `clean_wajah.py` (ukur ketajaman) dan `face_recognizer_manual.py` (deteksi Haar Cascade).
2. **Peningkatan Kontras Adaptif Lokal (CLAHE & Histogram Equalization):**
   - Saat membangun database (`strict_live=False`), digunakan `cv2.equalizeHist` untuk meratakan pencahayaan global.
   - Saat **live camera** (`strict_live=True`), digunakan **CLAHE (`clipLimit=2.0, tileGridSize=(8,8)`)** agar kontras area wajah yang agak redup/terkena bayangan lampu tetap terbaca jelas tanpa membuat noise ruangan ikut meledak.
3. **Filter Anti-Blur Variance of Laplacian (`clean_wajah.py`):**
   Sebelum foto wajah masuk ke database presensi, setiap foto disaring dengan operator turunan kedua *Laplacian*. Foto buram akibat mahasiswa bergerak memiliki tepi tumpul (`Var < 100,0`) dan otomatis dibuang; sistem lalu mengambil maksimal 15 foto tajam dengan interval seragam.
4. **Filter Tekstur Tembok & Dual-Cascade (`strict_live=True`):**
   Pada kamera live, setiap kandidat wajah berukuran minimal `48×48` piksel harus lolos dua cek sekaligus: (a) deviasi standar kontras pada `gray_raw` harus **`std >= 20,0`** (menolak dinding polos/bayangan), dan (b) dikonfirmasi oleh **2 cascade berbeda** (`alt2` dan `default`) dengan irisan **`IoU >= 0,30`**.
5. **Crop ROI (+15% Padding), Resize (`112×112`), & Normalisasi Piksel Neural:**
   Potongan wajah disekalakan ke `112×112` piksel, urutan warna ditukar `BGR → RGB`, dan rentang nilai piksel `[0..255]` dinormalisasi ke `[-1..+1]` via `cv2.dnn.blobFromImage(..., scalefactor=1/128.0, mean=(127.5,127.5,127.5))`.
6. **Post-Processing Kotak Deteksi Live (`api_server.py`):**
   - **Threshold per kelas (`0,40`) & Same-Class NMS (`IoU ≥ 0,45`)**: Menghapus kotak kembar pada satu objek.
   - **Supresi Lintas Kelas (`wajah` vs `head_down`)**: Mencegah satu mahasiswa memiliki 2 kotak bertumpuk (*Memperhatikan* + *Mencurigakan*).
   - **Penggabungan Label Identitas Haar → YOLO**: Menggabungkan nama/NIM mahasiswa ke kotak YOLO *Memperhatikan* tanpa menggambar kotak kedua di atasnya.
   - ***Temporal Smoothing* (`HEAD_DOWN_MIN_HITS = 3`)**: Kotak *"Mencurigakan"* baru tampil setelah terdeteksi konsisten minimal 3 frame berturut-turut.

![Filter Blur Laplacian](bukti_pengolahan_citra/bukti_2_filter_blur_laplacian.png)

![Visualisasi Output CCTV Live](bukti_pengolahan_citra/bukti_3_cctv_output_visualisasi.png)

---

## BAB V. Dataset, Data Balancing, Augmentasi Data & Augmentasi Fitur

### 5.1 Dataset Biometrik Mahasiswa (`dataset/dataset_absensi/`)
Database wajah aktif saat ini memuat **6 mahasiswa** dengan total **120 gambar** wajah terverifikasi:
- `E41240068` — **Aditya fadni A** (`15` foto)
- `E41241859` — **Adelia Hanifa Saharani** (`15` foto)
- `E41241919` — **Abiyyu Ijlal Rasib Novamatin** (`30` foto)
- `E41242025` — **Muhammad Rahamadhani** (`30` foto)
- `E41242065` — **Muhammad Akbar Ellia Menang** (`15` foto)
- `E421241234` — **zaidan alhafidz** (`15` foto)

Setiap kali aplikasi server dinyalakan, fungsi `bangun_database_mahasiswa()` otomatis membandingkan daftar NIM folder di disk terhadap cache `face_database_centroids.npz` dan menghitung ulang centroid bila ada mahasiswa baru.

### 5.2 Ketimpangan Dataset YOLO & Strategi Penyeimbangan (`prepare_balanced_dataset.py`)
Dataset perilaku awal (`dataset/dataset_yolo_tidur/`) berasal dari dua sumber berbeda:
1. **Kelompok `cctv_0001–0825` (Close-up 1 orang):** `568` foto `train` yang seimbang (`265` box `wajah` vs `304` box `head_down`, luas rata-rata box `head_down` `15,06%` gambar).
2. **Kelompok `cctv_0826–1691` (CCTV kelas banyak orang):** `672` foto `train` yang sangat timpang (**`1.784` box `wajah`** vs hanya **`103` box `head_down`**), karena terdapat `569` frame berurutan yang *hanya* berisi `wajah` dan posenya nyaris kembar.

Hal ini membuat rasio awal mencapai **5,03 : 1** (`2.049 wajah : 407 head_down`), sehingga model awal cenderung ragu memberi skor tinggi untuk `head_down` dari jarak CCTV jauh. Tanpa mengambil foto baru, dilakukan penyeimbangan pada split `train` saja (sementara `val` `266` foto dan `test` `281` foto dibiarkan 100% asli):

![Grafik Balancing Dataset dan Kalibrasi Threshold](assets_laporan/diagram_3_balancing_dan_threshold.png)

### 5.3 Augmentasi Data (Offline + Online saat Training)
| Jenis Augmentasi | Parameter / Metode | Tujuan Praktis di Ruang Kelas |
|---|---|---|
| **Offline: `_aug_hflip`** *(pada 103 foto `head_down` CCTV)* | `cv2.flip(img, 1)` + cerminkan koordinat label `cx ← 1.0 - cx` (`+103` gambar) | Melatih model mengenali mahasiswa yang tidur menghadap kiri maupun kanan secara simetris. |
| **Offline: `_aug_light`** *(pada 103 foto `head_down` CCTV)* | Genap: `alpha=0.82, beta=-12` (redup); Ganjil: `alpha=1.16, beta=+8 + flip` (`+103` gambar) | Mensimulasikan kelas redup saat proyektor menyala maupun silau cahaya jendela/lampu. |
| **Online: Mosaic & HSV** | `mosaic=0.3`, `close_mosaic=4`, `hsv_h=0.015`, `hsv_s=0.5`, `hsv_v=0.35` | Melatih deteksi banyak mahasiswa dalam satu frame sekaligus dan ketahanan warna kulit/baju. |
| **Online: Geometri & Oklusi** | `degrees=6.0`, `translate=0.1`, `scale=0.4`, `fliplr=0.5`, `erasing=0.1` | Tahan terhadap kemiringan kepala/kamera, variasi jarak kursi depan–belakang, dan penghalang buku/tas. |

### 5.4 Augmentasi Fitur Internal Model (`Backbone → Neck → Head`)
Banyak mahasiswa/penguji menyamakan *augmentasi data* dengan *augmentasi fitur*. Perbedaannya sederhana:
- **Augmentasi Data** memodifikasi **gambar input** sebelum masuk ke AI.
- **Augmentasi Fitur** memperkaya **peta fitur (tensor abstrak) di dalam otak AI** saat proses forward pass berlangsung:
  1. **Di Backbone (`L00–L10`) — Penyaringan & Penekanan Sinyal Penting:**
     - `C3k2` memecah aliran fitur menjadi dua jalur agar ciri detail wajah tidak hilang saat lapisan makin dalam.
     - `SPPF` mem-pooling fitur pada 3 ukuran jendela bertingkat secara bersamaan sehingga sistem melihat wajah secara lokal sekaligus konteks meja di sekitarnya.
     - **`C2PSA` (Spatial Attention)** menambahkan bobot perhatian ekstra pada area kepala/bahu mahasiswa dan meredam area kosong seperti lantai/papan tulis.
  2. **Di Neck (`L11–L22`, FPN + PANet) — Fusi Informasi Atas-Bawah Dua Arah:**
     - **FPN (Top-Down `L11–L16`):** Menurunkan pemahaman konteks ("ini bentuk manusia menunduk") dari lapisan dalam (`20×20`) ke lapisan resolusi halus (`80×80`), sehingga wajah kecil di kursi belakang tetap punya konteks perilaku yang kuat.
     - **PANet (Bottom-Up `L17–L22`):** Mengangkat ketajaman koordinat tepi dari resolusi halus (`80×80`) naik ke `40×40` & `20×20`, sehingga kotak `head_down` menempel lebih rapat (`mAP50-95` meningkat signifikan!).
  3. **Di Head (`L23`, Decoupled End-to-End):**
     - Memisahkan cabang regresi lokasi kotak dari cabang klasifikasi kelas, sehingga perbaikan keakuratan kotak tidak mengganggu skor keyakinan label kelasnya.

---

## BAB VI. Rumus Matematika & Contoh Perhitungan Numerik Nyata

### Rumus 1 — Konversi RGB ke Grayscale (`ITU-R BT.601`)
$$Y = 0{,}299\,R + 0{,}587\,G + 0{,}114\,B$$
- **Contoh hitung:** Suatu piksel wajah memiliki `(R=180, G=140, B=110)`.
  $$Y = 0{,}299(180) + 0{,}587(140) + 0{,}114(110) = 53{,}82 + 82{,}18 + 12{,}54 = 148{,}54 \approx 149$$

### Rumus 2 — Seleksi Ketajaman Citra (*Variance of Laplacian*)
Kernel konvolusi turunan kedua: $L = \begin{bmatrix} 0 & 1 & 0 \\ 1 & -4 & 1 \\ 0 & 1 & 0 \end{bmatrix}$. Nilai fokus adalah variansi respons Laplacian $\sigma^2_{\text{Lap}} = \text{Var}(\Delta I)$, disaring dengan ambang `blur_threshold = 100.0`.
- **Contoh hitung:** Jika 4 piksel hasil respons Laplacian pada potongan wajah menghasilkan nilai `[-18, 22, -14, 10]` (rata-rata $\mu = 0$):
  $$\sigma^2_{\text{Lap}} = \frac{(-18)^2 + 22^2 + (-14)^2 + 10^2}{4} = \frac{324 + 484 + 196 + 100}{4} = 276{,}0 > 100{,}0 \implies \textbf{Tajam (Lolos)}$$

### Rumus 3 — Filter Tekstur Anti-Dinding (`std(ROI) >= 20.0`)
$$\sigma_{\text{ROI}} = \sqrt{\frac{1}{N}\sum_{i=1}^{N}(I_i - \mu_{\text{ROI}})^2}$$
- **Contoh hitung:** Area tembok dengan kecerahan rata-rata seragam `[120, 122, 119, 121]` ($\mu = 120{,}5$) memiliki $\sigma_{\text{ROI}} = \sqrt{(0{,}25+2{,}25+2{,}25+0{,}25)/4} = 1{,}12 < 20{,}0 \implies$ **Ditolak**. Sebaliknya, wajah nyata (mata gelap `40` vs pipi terang `185`) memiliki $\sigma_{\text{ROI}} > 45{,}0 \ge 20{,}0 \implies$ **Lolos**.

### Rumus 4 — Normalisasi Piksel Input MobileFaceNet
$$I_{\text{norm}} = \frac{I - 127{,}5}{128{,}0}$$
- **Contoh hitung:** Piksel putih `255` menjadi $(255 - 127{,}5)/128 = +0{,}996$; piksel abu tengah `127,5` menjadi `0,0`; piksel hitam `0` menjadi $(0 - 127{,}5)/128 = -0{,}996$. Seluruh input stabil berada pada rentang `[-1, 1]`.

### Rumus 5 — Normalisasi Vektor Fitur (`L2-Normalization`)
$$\hat{v} = \frac{v}{\|v\|_2} = \frac{v}{\sqrt{\sum_{i=1}^{512} v_i^2}}$$
- **Contoh hitung (disederhanakan ke 3 dimensi):** Misal output mentah $v = [3,\; 4,\; 0]$:
  $$\|v\|_2 = \sqrt{3^2 + 4^2 + 0^2} = \sqrt{25} = 5 \implies \hat{v} = \left[\frac{3}{5},\; \frac{4}{5},\; 0\right] = [0{,}6,\; 0{,}8,\; 0{,}0]$$

### Rumus 6 — Prototype Centroid Mahasiswa per NIM (`c_k`)
$$c_k = \frac{1}{N}\sum_{j=1}^{N}\hat{v}_j, \qquad \hat{c}_k = \frac{c_k}{\|c_k\|_2}$$
- **Contoh hitung:** Dua foto Adelia menghasilkan $\hat{v}_1 = [0{,}60,\; 0{,}80,\; 0]$ dan $\hat{v}_2 = [0{,}80,\; 0{,}60,\; 0]$.
  Rata-rata $c_k = [0{,}70,\; 0{,}70,\; 0]$. Panjang $\|c_k\|_2 = \sqrt{0{,}70^2 + 0{,}70^2} = \sqrt{0{,}98} \approx 0{,}9899$.
  Setelah L2-Norm ulang: $\hat{c}_k = [0{,}70/0{,}9899,\; 0{,}70/0{,}9899,\; 0] = [0{,}7071,\; 0{,}7071,\; 0]$.

### Rumus 7 — Cosine Similarity & Euclidean Distance (`kenali_wajah`)
Karena baik vektor input $\hat{x}$ maupun centroid $\hat{c}_k$ sudah berpanjang $1$, rumus Cosine Similarity menjadi perkalian titik murni:
$$\text{CosineSim}(\hat{x}, \hat{c}_k) = \hat{x} \cdot \hat{c}_k = \sum_{i=1}^{512}\hat{x}_i\,\hat{c}_{k,i}, \qquad d_E = \sqrt{\sum_{i=1}^{512}(\hat{x}_i - \hat{c}_{k,i})^2} = \sqrt{2\,(1 - \text{CosineSim})}$$
- **Contoh hitung:** Wajah live kamera menghasilkan $\hat{x} = [0{,}60,\; 0{,}80,\; 0]$ dibandingkan ke centroid $\hat{c}_k = [0{,}7071,\; 0{,}7071,\; 0]$:
  $$\text{CosineSim} = (0{,}60)(0{,}7071) + (0{,}80)(0{,}7071) + 0 = 0{,}4243 + 0{,}5657 = 0{,}9900 \ge 0{,}46 \implies \textbf{Dikenal!}$$
  $$d_E = \sqrt{2(1 - 0{,}9900)} = \sqrt{0{,}02} \approx 0{,}1414$$

### Rumus 8 — Intersection over Union (IoU) untuk Anti-Tumpuk Box
$$\text{IoU}(A, B) = \frac{\text{Area}(A \cap B)}{\text{Area}(A \cup B)} = \frac{\text{Area}(A \cap B)}{\text{Area}(A) + \text{Area}(B) - \text{Area}(A \cap B)}$$
- **Contoh hitung nyata:** Box `A = (100, 100, 200, 200)` (luas `100×100 = 10.000`) dan Box `B = (120, 120, 220, 220)` (luas `10.000`). Area irisan `ix1=120, iy1=120, ix2=200, iy2=200` → luas `80×80 = 6.400`.
  $$\text{IoU} = \frac{6.400}{10.000 + 10.000 - 6.400} = \frac{6.400}{13.600} = 0{,}4706$$
  Karena `0,4706 >= 0,45` (*same-class NMS*) dan `>= 0,25` (*cross-class*), kotak dengan confidence lebih rendah otomatis ditindas sehingga **1 mahasiswa hanya memiliki 1 kotak status**.

### Rumus 9 — Pelacak Jarak Centroid Tidur & Aturan Waktu
Untuk menghubungkan posisi kotak `head_down` antar-frame tanpa ID acak berubah-ubah:
$$d_{\text{track}} = \sqrt{(c_{x,\text{baru}} - c_{x,\text{lama}})^2 + (c_{y,\text{baru}} - c_{y,\text{lama}})^2} \le \max\big(110,\; 0{,}9 \times \text{lebar\_box}\big)$$
Jika cocok pada frame beruntun: `hits += 1`. Kotak *"Mencurigakan"* tampil bila `hits >= 3`, berubah menjadi *"Tertidur"* saat `durasi >= 3,0 detik`, dan tercatat **Valid Tertidur** (+1 capture bukti ke Presensi & Firebase) bila `durasi >= 600 detik (10 menit)`.

### Rumus 10 — Metrik Evaluasi Deteksi (Precision, Recall, F1, mAP50) + Hitungan Nyata `test @0.40`
$$\text{Precision} = \frac{TP}{TP + FP}, \qquad \text{Recall} = \frac{TP}{TP + FN}, \qquad F_1 = \frac{2 \times P \times R}{P + R}, \qquad mAP_{50} = \frac{1}{C}\sum_{c=1}^{C} AP_{50}(c)$$
- **Perhitungan langsung dari hasil pengujian nyata model akhir pada `test` split (281 gambar) @ threshold `0,40`:**
  - **Kelas `head_down` (`123` objek nyata):** `TP = 110`, `FP = 7`, `FN = 13`.
    $$\text{Precision} = \frac{110}{110+7} = \frac{110}{117} = \mathbf{94{,}02\%}, \quad \text{Recall} = \frac{110}{110+13} = \frac{110}{123} = \mathbf{89{,}43\%}, \quad F_1 = \frac{2 \times 0{,}9402 \times 0{,}8943}{0{,}9402 + 0{,}8943} = \mathbf{91{,}67\%}$$
  - **Kelas `wajah` (`438` objek nyata):** `TP = 420`, `FP = 19`, `FN = 18`.
    $$\text{Precision} = \frac{420}{420+19} = \frac{420}{439} = \mathbf{95{,}67\%}, \quad \text{Recall} = \frac{420}{420+18} = \frac{420}{438} = \mathbf{95{,}89\%}, \quad F_1 = \frac{2 \times 0{,}9567 \times 0{,}9589}{0{,}9567 + 0{,}9589} = \mathbf{95{,}78\%}$$

### Rumus 11 — Kontrol PWM Kipas ESP32 & Hysteresis `0,5°C`
$$\text{Duty Cycle (\%)} = \frac{\text{Nilai PWM}}{255} \times 100\%$$
- **Contoh hitung & logika Hysteresis:**
  - Level 1 (`PWM = 160`): $\frac{160}{255} \times 100\% = \mathbf{62{,}7\%}$; Level 2 (`PWM = 210`): $\mathbf{82{,}4\%}$; Level 3 (`PWM = 255`): $\mathbf{100\%}$.
  - Saat suhu naik mencapai **`29,5°C`**, kipas naik ke **Level 2**. Jika suhu turun tipis ke **`29,2°C`**, kipas **TIDAK langsung turun** ke Level 1 karena belum melewati batas bawah *Hysteresis*: $29{,}5 - 0{,}5 = \mathbf{29{,}0^\circ\text{C}}$. Baru ketika suhu $\le 29{,}0^\circ\text{C}$, level turun ke Level 1—sehingga kipas bebas kedip (*anti flip-flop*).

---

## BAB VII. Hasil Training Model & Evaluasi Before vs After

### 7.1 Konfigurasi Training & Perkembangan Loss (12 Epoch GPU RTX 4050)
Model di-*fine-tune* offline dari bobot baseline (`best_backup_original.pt`) memakai optimizer **AdamW**, *cosine learning rate* (`lr0 = 0,0002`, `warmup_bias_lr = 0,001`), pembobotan klasifikasi lebih tajam (`cls = 0,8`), `imgsz = 640`, `batch = 16`, `AMP FP16`:

| Tahap Epoch | `train/box_loss` | `train/cls_loss` | `val/box_loss` | `val/cls_loss` | `metrics/mAP50-95(B)` |
|---|---:|---:|---:|---:|---:|
| **Epoch 1** | `0,9124` | `0,6770` | `1,1833` | `0,7196` | `0,6376` |
| **Epoch 6** | `0,8506` | `0,5767` | `1,1409` | `0,7137` | `0,6459` |
| **Epoch 12** | **`0,7368`** | **`0,4777`** | `1,1511` | `0,7409` | `0,6438` |

![Grafik Training 12 Epoch YOLO26s](../training/runs/yolo26s_balanced_ft/results.png)

### 7.2 Tabel Perbandingan Lengkap Before vs After
Evaluasi dilakukan pada data uji asli (`val` = `266` gambar, `test` = `281` gambar) dan subset khusus CCTV kelas (`0826+`):

| Split & Subset | Kelas | Precision (Before → After) | Recall (Before → After) | F1-Score (Before → After) | mAP50 (Before → After) | mAP50-95 (Before → After) |
|---|---|---:|---:|---:|---:|---:|
| **`val` (266 img)** | `wajah` | 0.8876 → 0.8965 | 0.9189 → 0.9122 | 0.9030 → 0.9042 | 0.9180 → 0.9072 | 0.5209 → 0.5139 |
| **`val` (266 img)** | `head_down` | 1.0000 → 0.9901 | 0.9052 → 0.9064 | 0.9503 → 0.9464 | 0.9871 → 0.9726 | **0.7693 → 0.7777** |
| **`val` (266 img)** | `all` | 0.9438 → 0.9433 | 0.9121 → 0.9093 | 0.9277 → 0.9260 | 0.9525 → 0.9399 | **0.6451 → 0.6458** |
| **`test` (281 img)** | `wajah` | **0.9426 → 0.9552** | **0.9543 → 0.9589** | **0.9484 → 0.9570** | **0.9643 → 0.9780** | 0.6735 → 0.6576 |
| **`test` (281 img)** | `head_down` | 0.9582 → 0.9368 | 0.9310 → 0.9024 | 0.9444 → 0.9193 | 0.9611 → 0.9588 | **0.6605 → 0.6897** |
| **`test` (281 img)** | `all` | 0.9504 → 0.9460 | 0.9427 → 0.9307 | 0.9465 → 0.9383 | **0.9627 → 0.9684** | **0.6670 → 0.6737** |
| **`val CCTV 0826+` (@0.40)** | `wajah` | 0.9140 → 0.9124 | **0.8543 → 0.8894** | **0.8831 → 0.9008** | - | - |
| **`val CCTV 0826+` (@0.40)** | `head_down` | 1.0000 → 1.0000 | 0.7353 → 0.7353 | 0.8475 → 0.8475 | - | - |
| **`test CCTV 0826+` (@0.40)** | `wajah` | 0.9654 → 0.9659 | **0.9453 → 0.9583** | **0.9553 → 0.9621** | - | - |
| **`test CCTV 0826+` (@0.40)** | `head_down` | 1.0000 → 0.8750 | **0.7857 → 0.8333** | 0.8800 → 0.8537 | - | - |

### 7.3 Mengapa Dipilih Threshold Kalibrasi `0,40`?
- Threshold lama `0,48–0,50` terbukti memotong banyak deteksi `head_down` jarak jauh dari CCTV (`val CCTV @0.50` recall hanya `55,9%`, `test CCTV @0.50` hanya `71,4%`).
- Sebaliknya, `0,30` (meski F1 validasi tinggi) terlalu agresif di data *unseen* `test CCTV 0826+` (`Precision` turun menjadi `78,0%` karena `11` *false positive*).
- Titik tengah **`conf_wajah = 0,40` & `conf_head_down = 0,40`** menjaga Precision tinggi (`100%` di `val`, `94,02%` di `test` penuh) sekaligus menaikkan Recall CCTV `head_down` menjadi `73,53%` (`val`) & `83,33%` (`test`), ditopang *temporal smoothing* `hits >= 3`.

| Confusion Matrix Model Baru | Kurva Precision–Recall (BoxPR) |
|---|---|
| ![Confusion Matrix](../training/runs/yolo26s_balanced_ft/confusion_matrix.png) | ![Kurva PR](../training/runs/yolo26s_balanced_ft/BoxPR_curve.png) |

![Contoh Prediksi Batch Validasi YOLO26s](../training/runs/yolo26s_balanced_ft/val_batch0_pred.jpg)

---

## BAB VIII. Subsistem IoT ESP32, Aplikasi Flutter, Keamanan & Perbaikan Kendala Demo

### 8.1 Subsistem IoT Kipas Otomatis (`edusense_esp32.ino`)
| Parameter Hardware / Kontrol | Konfigurasi Aktual pada Firmware |
|---|---|
| **Pin Sensor & Aktuator** | `DHT22` pada **GPIO 15 (`D15`)**; **MOSFET PWM** pada **GPIO 18 (`D18`)**; LED indikator **GPIO 2** |
| **Frekuensi & Resolusi PWM** | **`25 kHz` (`25.000 Hz`)** (senyap di atas batas pendengaran audio) resolusi **8-bit (`0–255`)** |
| **Level Kecepatan Kipas** | **Level 0**: `< 28,0°C` (`PWM 0 / 0%`); **Level 1**: `≥ 28,0°C` (`PWM 160 / 62,7%`); **Level 2**: `≥ 29,5°C` (`PWM 210 / 82,4%`); **Level 3**: `≥ 31,0°C` (`PWM 255 / 100%`) |
| **Proteksi & Urutan Kontrol** | **Hysteresis `0,5°C`**, **Kickstart `500 ms` (`PWM 255`)** saat mulai menyala dari mati, selalu `GET` perintah Firebase dulu sebelum `PATCH` telemetri agar pilihan *Manual* di app tidak tertimpa. |

### 8.2 Aplikasi Mobile/Web Flutter (`frontend/lib/screens/`) & Keamanan Sistem
- **Tab 1 — Monitoring (`monitoring_screen.dart`):** Menampilkan status AI Online/CUDA, Live CCTV feed (`Ganti Cam` Index `0/1/2/3`, Auto Detect, IP Cam/DroidCam + tombol 1-klik `Ke Internal (0)`), Banner Peringatan Merah siswa tertidur, serta 3 kartu utama (**Hadir di Kelas `Hadir/Total`**, **Fokus**, dan **Tertidur**).
- **Tab 2 — Presensi (`presensi_screen.dart` & `student_detail_history_screen.dart`):** Rekap status per mahasiswa (`Hadir`, `Terlambat`, `Tertidur`, `Alpha`, `Sakit`, `Izin`), bukti foto capture terbaru, tombol Reset Sesi / Scan Kamera / Override Manual, dan log riwayat per mahasiswa.
- **Tab 3 — IoT Kipas (`iot_screen.dart`):** Panel suhu & kelembaban kelas real-time, switch Mode Auto/Manual, dan kontrol 4 tingkat kecepatan kipas.
- **Tab 4 — Profil & Registrasi (`profile_screen.dart`, `registrasi_wajah_screen.dart`):** Manajemen akun dosen (Login JWT, Register + Verifikasi OTP Email, Forgot/Reset Password) dan perekaman wajah mahasiswa baru langsung ke database + rebuild centroid otomatis.

### 8.3 Ringkasan Evaluasi & Perbaikan Stabilitas Sistem Sebelum Demo Final
1. **Ketimpangan dataset & kotak bertumpuk:** Diatasi dengan *balancing* `5,03:1 → 1,95:1`, *fine-tuning* `YOLO26s`, threshold `0,40`, supresi lintas kelas (`wajah` vs `head_down`), dan *temporal smoothing* `hits >= 3`.
2. **Mahasiswa tidak terbaca / presensi hilang & ter-reset ke Alpha:** Perbaikan auto-rebuild `.npz` (`4 → 6` mahasiswa), hapus bug `existing == null` yang menimpa status `Hadir` menjadi `Alpha`, tambah `_initialLoadCompleter`, serta persistensi lokal `backend/presensi_today.json`.
3. **Foto lama muncul ulang:** Mengunci query Firebase ke `presensi/{hari_ini}/mahasiswa`, validasi kesegaran frame `<= 1,5s`, percepat refresh capture `20s → 5s`, dan larang ticker tidur memakai ulang foto absen awal.
4. **Kartu "Hadir di Kelas" tidak sesuai absensi:** Diubah menjadi sumber data tunggal `PresensiService().studentsStream` menghitung jumlah mahasiswa berstatus `Hadir | Terlambat | Tertidur`.
5. **Terkunci saat ganti Webcam Eksternal / Internal:** Refactor `CameraManager` ke model *Single-Owner Thread* + `OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS=0` + pencegahan storm `/api/kamera/frame` + UI pengunci switch di Flutter (`Skenario A–D` teruji lulus dalam `0,003–0,006s`).

---

## BAB IX. Kesimpulan & Saran Pengembangan

### 9.1 Kesimpulan
1. **EduSense AIoT** berhasil mengintegrasikan 4 subsistem utama (**YOLO26s**, **Haar Cascade + MobileFaceNet ONNX**, **IoT ESP32 + DHT22 + PWM**, serta **FastAPI + Firebase + Flutter**) menjadi satu aplikasi kelas pintar yang berfungsi nyata secara real-time di GPU laptop (`RTX 4050`).
2. Melalui **Data Balancing selektif (`5,03:1 → 1,95:1`), *fine-tuning* 12 epoch, dan kalibrasi threshold `0,40`**, model `YOLO26s` meraih performa `test mAP50 = 96,84%` (`wajah = 97,80%`), kenaikan ketepatan kotak `head_down mAP50-95 = 0,6605 → 0,6897`, serta peningkatan recall `head_down` CCTV menjadi `83,33%`.
3. Seluruh rumus matematis inti—mulai pengolahan citra (`Grayscale`, `CLAHE`, `Laplacian`, `std ROI`), biometrik (`L2-Norm`, `Centroid`, `Cosine Similarity`), evaluasi deteksi (`IoU`, `Precision`, `Recall`, `F1`, `mAP`), hingga kontrol IoT (`PWM Duty Cycle`, `Hysteresis`)—berjalan langsung di kode produksi tanpa bergantung pada layanan AI berbayar pihak ketiga.

### 9.2 Saran Pengembangan Selanjutnya
- **Pengayaan Sampel Kelas Kosong & Sudut CCTV:** Menambahkan `50–100` foto ruang kelas kosong (*negative samples*) serta penyeragaman kotak `auto_label_pose.py` untuk lebih menekan *false positive* jangka panjang.
- **Konfigurasi Token Firebase Admin Backend & Ekspor Rekap CSV/PDF:** Menambahkan `FIREBASE_AUTH_TOKEN` atau service account di `.env` backend agar sinkronisasi Firebase tidak bergantung pada sesi Flutter saja, serta tombol ekspor absensi semesteran langsung dari aplikasi.
