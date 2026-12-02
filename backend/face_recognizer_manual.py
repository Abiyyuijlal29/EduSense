import os
import cv2
import numpy as np
from typing import Dict, Tuple, Optional, Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(BASE_DIR, ".."))

MODEL_ONNX_PATH = os.path.join(BASE_DIR, "models", "mobilefacenet.onnx")
MODEL_YOLO_PATH = os.path.join(BASE_DIR, "models", "best.pt")
CACHE_CENTROIDS_PATH = os.path.join(BASE_DIR, "models", "face_database_centroids.npz")


class ManualFaceRecognizer:
    """
    Sistem Pengenalan Wajah Presensi Mahasiswa Berbasis
    Deep Metric Learning & Komputasi Aljabar Linier Manual (NumPy).
    
    Pipeline:
    1. Face Detection & Crop: YOLOv8 (best.pt) untuk lokalisasi koordinat wajah.
    2. Feature Extractor: MobileFaceNet (ONNX) 512-dimensi via OpenCV DNN (Tanpa DeepFace).
    3. Normalisasi Vektor: L2-Norm manual pada unit hypersphere.
    4. Database Mahasiswa: Prototype Centroid Vektor per NIM.
    5. Pengenalan Real-Time: Perhitungan Cosine Similarity manual via NumPy dot product.
    """

    def __init__(
        self,
        onnx_model_path: str = MODEL_ONNX_PATH,
        yolo_model_path: str = MODEL_YOLO_PATH
    ):
        if not os.path.exists(onnx_model_path):
            raise FileNotFoundError(
                f"Model MobileFaceNet ONNX tidak ditemukan di: {onnx_model_path}\n"
                "Pastikan file model sudah diunduh ke backend/models/mobilefacenet.onnx"
            )

        print(f"[INIT] Memuat arsitektur MobileFaceNet ONNX dari: {onnx_model_path}")
        self.net = cv2.dnn.readNetFromONNX(onnx_model_path)
        if hasattr(cv2, "cuda") and cv2.cuda.getCudaEnabledDeviceCount() > 0:
            try:
                self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_CUDA)
                self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CUDA_FP16)
                print("[INIT] OpenCV DNN MobileFaceNet menggunakan GPU CUDA FP16.")
            except Exception:
                pass

        # Deteksi ketersediaan GPU NVIDIA CUDA untuk detektor wajah YOLO
        try:
            import torch as _torch
            self._torch = _torch
            self.yolo_cuda = bool(_torch.cuda.is_available() and os.getenv("YOLO_DEVICE", "").strip().lower() != "cpu")
        except ImportError:
            self._torch = None
            self.yolo_cuda = False

        self.yolo_device = os.getenv("YOLO_DEVICE", "").strip() or ("cuda:0" if self.yolo_cuda else "cpu")
        if self.yolo_device.lower().startswith("cpu"):
            self.yolo_cuda = False
        self.yolo_fp16 = self.yolo_cuda and os.getenv("YOLO_HALF", "false").strip().lower() in ("1", "true", "yes")
        self.yolo_imgsz = int(os.getenv("YOLO_IMGSZ", "640" if self.yolo_cuda else "320"))
        self._yolo_kwargs = {"device": self.yolo_device, "imgsz": self.yolo_imgsz, "verbose": False}
        if self.yolo_fp16:
            self._yolo_kwargs["half"] = True

        # Inisialisasi detector YOLOv8 untuk pemotongan wajah presisi
        self.yolo_model = None
        if os.path.exists(yolo_model_path):
            try:
                from ultralytics import YOLO
                self.yolo_model = YOLO(yolo_model_path)
                self.yolo_model.to(self.yolo_device)
                dev_label = f"CUDA ({self._torch.cuda.get_device_name(0)})" if (self.yolo_cuda and self._torch is not None) else self.yolo_device
                print(f"[INIT] Detektor wajah YOLOv8 dimuat dari: {yolo_model_path} [{dev_label}]")
            except Exception as e:
                print(f"[WARNING] Gagal memuat YOLOv8 untuk face crop: {e}")

        # Database centroid di memori: {nim: vektor_centroid_512d}
        self.centroids: Dict[str, np.ndarray] = {}
        self.nama_map: Dict[str, str] = {}

        # Muat cache centroid jika ada
        self._load_cache()

        # Detektor wajah Haar Cascade (stabil untuk webcam jarak dekat, tidak bergantung pada YOLO CCTV)
        self._cascades = []
        for name in ("haarcascade_frontalface_alt2.xml", "haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt.xml"):
            path = os.path.join(cv2.data.haarcascades, name)
            if os.path.exists(path):
                c = cv2.CascadeClassifier(path)
                if not c.empty():
                    self._cascades.append(c)
        print(f"[INIT] Detektor wajah Haar aktif ({len(self._cascades)} cascade) untuk presensi live camera.")

    def detect_faces(self, img_bgr: np.ndarray, min_size: int = 40, strict_live: bool = False):
        """
        Mendeteksi wajah frontal pada gambar. Return list (x1,y1,x2,y2) diurutkan dari yang terbesar.
        Jika strict_live=True (untuk streaming live camera), wajib lolos verifikasi 2 cascade
        sekaligus + filter kontras tekstur agar dinding/kursi kosong tidak pernah dianggap wajah.
        """
        if img_bgr is None or img_bgr.size == 0 or not self._cascades:
            return []
        gray_raw = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)

        if not strict_live:
            gray = cv2.equalizeHist(gray_raw)
            for casc in self._cascades:
                rects = casc.detectMultiScale(
                    gray, scaleFactor=1.1, minNeighbors=4, minSize=(min_size, min_size)
                )
                if len(rects) > 0:
                    boxes = [(int(x), int(y), int(x + bw), int(y + bh)) for (x, y, bw, bh) in rects]
                    boxes.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
                    return boxes
            return []

        # Mode strict_live: anti false-positive saat tidak ada mahasiswa di depan kamera
        eff_min = max(min_size, 48)
        gray_det = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray_raw)
        primary = self._cascades[0]
        rects1 = primary.detectMultiScale(
            gray_det, scaleFactor=1.1, minNeighbors=5, minSize=(eff_min, eff_min)
        )
        if len(rects1) == 0:
            return []

        secondary = self._cascades[1] if len(self._cascades) > 1 else None
        sec_min = max(32, eff_min - 8)
        rects2 = (
            secondary.detectMultiScale(
                gray_det, scaleFactor=1.1, minNeighbors=4, minSize=(sec_min, sec_min)
            )
            if secondary is not None
            else rects1
        )

        verified = []
        for (x, y, bw, bh) in rects1:
            roi = gray_raw[max(0, y):y + bh, max(0, x):x + bw]
            # Tolak area tembok/bayangan polos yang deviasi kontrasnya rendah
            if roi.size == 0 or float(np.std(roi)) < 20.0:
                continue
            b1 = (int(x), int(y), int(x + bw), int(y + bh))
            # Wajib dikonfirmasi oleh cascade kedua pada posisi yang beririsan (IoU >= 0.30)
            matched_second = False
            for (x2, y2, bw2, bh2) in rects2:
                b2 = (int(x2), int(y2), int(x2 + bw2), int(y2 + bh2))
                ix1, iy1 = max(b1[0], b2[0]), max(b1[1], b2[1])
                ix2, iy2 = min(b1[2], b2[2]), min(b1[3], b2[3])
                inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
                if inter > 0:
                    area1 = (b1[2] - b1[0]) * (b1[3] - b1[1])
                    area2 = (b2[2] - b2[0]) * (b2[3] - b2[1])
                    if inter / float(max(1, area1 + area2 - inter)) >= 0.30:
                        matched_second = True
                        break
            if matched_second:
                verified.append(b1)

        verified.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
        return verified

    @staticmethod
    def crop_by_box(img_bgr: np.ndarray, box, pad: float = 0.15) -> Optional[np.ndarray]:
        """Potong wajah dari box dengan padding konsisten (dipakai saat registrasi DAN presensi live)."""
        h, w = img_bgr.shape[:2]
        x1, y1, x2, y2 = box
        pw, ph = int((x2 - x1) * pad), int((y2 - y1) * pad)
        x1, y1 = max(0, x1 - pw), max(0, y1 - ph)
        x2, y2 = min(w, x2 + pw), min(h, y2 + ph)
        crop = img_bgr[y1:y2, x1:x2]
        return crop if crop.size > 0 else None

    def crop_wajah_yolo(self, img_bgr: np.ndarray) -> np.ndarray:
        """
        Memotong area wajah. Prioritas: Haar Cascade (konsisten untuk dataset & webcam),
        lalu YOLO kelas 'wajah', terakhir gambar utuh.
        """
        if img_bgr is None:
            return img_bgr

        h, w = img_bgr.shape[:2]
        # Gambar kecil dianggap sudah berupa potongan wajah
        if w < 200 and h < 200:
            return img_bgr

        faces = self.detect_faces(img_bgr)
        if faces:
            crop = self.crop_by_box(img_bgr, faces[0])
            if crop is not None:
                return crop

        if self.yolo_model is None:
            return img_bgr

        try:
            if self._torch is not None:
                with self._torch.inference_mode():
                    results = self.yolo_model(img_bgr, conf=0.30, **self._yolo_kwargs)[0]
            else:
                results = self.yolo_model(img_bgr, conf=0.30, **self._yolo_kwargs)[0]
            for box in results.boxes:
                cls_id = int(box.cls[0])
                label_name = self.yolo_model.names.get(cls_id, "")
                # Deteksi kelas wajah
                if label_name in ["wajah", "person"] or cls_id == 0:
                    x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                    # Berikan sedikit margin (padding 5%) agar seluruh wajah utuh
                    pad_w = int((x2 - x1) * 0.05)
                    pad_h = int((y2 - y1) * 0.05)
                    x1 = max(0, x1 - pad_w)
                    y1 = max(0, y1 - pad_h)
                    x2 = min(w, x2 + pad_w)
                    y2 = min(h, y2 + pad_h)
                    crop = img_bgr[y1:y2, x1:x2]
                    if crop.size > 0:
                        return crop
        except Exception:
            pass

        return img_bgr

    def ekstraksi_embedding(self, face_img_bgr: np.ndarray, auto_crop: bool = True) -> np.ndarray:
        """
        Mengubah citra wajah menjadi vektor embedding 512 dimensi.
        Termasuk tahap crop, preprocessing, forward pass, dan L2-Normalization manual.
        """
        if auto_crop:
            face_crop = self.crop_wajah_yolo(face_img_bgr)
        else:
            face_crop = face_img_bgr

        # 1. Preprocessing manual: Ubah ukuran ke 112x112 piksel standar MobileFaceNet
        resized = cv2.resize(face_crop, (112, 112))

        # 2. Normalisasi piksel: (I - 127.5) / 128.0 (Rentang [-1.0, 1.0])
        blob = cv2.dnn.blobFromImage(
            resized,
            scalefactor=1.0 / 128.0,
            size=(112, 112),
            mean=(127.5, 127.5, 127.5),
            swapRB=True  # BGR ke RGB
        )

        # 3. Forward pass CNN
        self.net.setInput(blob)
        raw_output = self.net.forward()  # Output shape: (1, 512)
        v = raw_output.flatten().astype(np.float64)

        # 4. RUMUS 1: L2 Normalization manual
        #    v_hat = v / sqrt(sum(v_i ^ 2))
        norm_l2 = np.sqrt(np.sum(v ** 2))
        if norm_l2 == 0:
            return v
        return v / norm_l2

    def _find_dataset_dir(self) -> Optional[str]:
        candidate_dirs = [
            os.path.join(PROJECT_ROOT, "dataset", "dataset_absensi"),
            os.path.join(PROJECT_ROOT, "EduSense_Project", "dataset_absensi"),
            os.path.join(BASE_DIR, "dataset_absensi"),
        ]
        for d in candidate_dirs:
            if os.path.isdir(d):
                return d
        return None

    @staticmethod
    def _scan_dataset_nims(dataset_dir: str) -> set:
        nims = set()
        for folder in sorted(os.listdir(dataset_dir)):
            folder_path = os.path.join(dataset_dir, folder)
            if not os.path.isdir(folder_path):
                continue
            has_imgs = any(
                f.lower().endswith(('.jpg', '.jpeg', '.png'))
                for f in os.listdir(folder_path)
            )
            if has_imgs:
                nims.add(folder.split("_")[0])
        return nims

    def bangun_database_mahasiswa(self, force_recompute: bool = False) -> None:
        """
        RUMUS 2: Menghitung Prototype Centroid per Mahasiswa
        c_k = (1 / N) * sum(v_j)
        c_hat = c_k / ||c_k||_2
        """
        dataset_dir = self._find_dataset_dir()

        if self.centroids and not force_recompute:
            if dataset_dir:
                disk_nims = self._scan_dataset_nims(dataset_dir)
                cached_nims = set(self.centroids.keys())
                if disk_nims == cached_nims:
                    print(f"[INFO] Menggunakan cache centroid tersimpan ({len(self.centroids)} mahasiswa).")
                    return
                print(
                    f"[INFO] Perubahan folder dataset_absensi terdeteksi "
                    f"(cache={len(cached_nims)}, disk={len(disk_nims)}), membangun ulang centroid..."
                )
            else:
                print(f"[INFO] Menggunakan cache centroid tersimpan ({len(self.centroids)} mahasiswa).")
                return

        if not dataset_dir:
            print("[WARNING] Folder dataset_absensi tidak ditemukan!")
            return

        print(f"\n[PROSES] Membangun Vektor Centroid Mahasiswa dari: {dataset_dir}")
        self.centroids.clear()
        self.nama_map.clear()

        for folder in sorted(os.listdir(dataset_dir)):
            folder_path = os.path.join(dataset_dir, folder)
            if not os.path.isdir(folder_path):
                continue

            parts = folder.split("_")
            nim = parts[0]
            nama = " ".join(parts[1:]).replace("_", " ")
            self.nama_map[nim] = nama

            list_embeddings = []
            files = sorted([f for f in os.listdir(folder_path) if f.lower().endswith(('.jpg', '.jpeg', '.png'))])
            fallback_embeddings = []

            # Gunakan hingga 30 sampel; hanya foto yang BENAR-BENAR terdeteksi wajahnya yang masuk centroid
            for fname in files[:30]:
                fpath = os.path.join(folder_path, fname)
                img = cv2.imread(fpath)
                if img is None:
                    continue
                faces = self.detect_faces(img)
                if faces:
                    crop = self.crop_by_box(img, faces[0])
                    if crop is not None:
                        list_embeddings.append(self.ekstraksi_embedding(crop, auto_crop=False))
                        continue
                fallback_embeddings.append(self.ekstraksi_embedding(img, auto_crop=True))

            # Jika wajah terdeteksi terlalu sedikit, baru gunakan sampel cadangan
            if len(list_embeddings) < 3:
                list_embeddings.extend(fallback_embeddings)
            else:
                print(f"      ({len(fallback_embeddings)} foto tanpa wajah terdeteksi diabaikan)")

            if list_embeddings:
                # Perhitungan Rata-rata Centroid
                matriks_emb = np.array(list_embeddings)  # Shape: (N, 512)
                centroid = np.mean(matriks_emb, axis=0)

                # L2-Norm ulang
                centroid_norm = centroid / np.sqrt(np.sum(centroid ** 2))
                self.centroids[nim] = centroid_norm

                print(f"  [+] NIM {nim} ({nama}): {len(list_embeddings)} foto wajah berhasil di-crop & dihitung.")

        self._save_cache()
        print(f"[SELESAI] Database centroid siap ({len(self.centroids)} mahasiswa terdaftar).\n")

    def kenali_wajah(
        self,
        face_img_bgr: np.ndarray,
        threshold_cosine: float = 0.40,
        auto_crop: bool = True
    ) -> Dict[str, Any]:
        """
        RUMUS 3: Komputasi Cosine Similarity & Euclidean Distance
        Cosine Similarity: Sim(x, c_k) = dot_product(x_hat, c_hat)
        Euclidean Distance: d_E = sqrt(sum((x_i - c_i)^2))
        """
        if not self.centroids:
            return {
                "dikenal": False,
                "nim": None,
                "nama": "Database Kosong",
                "cosine_sim": 0.0,
                "euclidean_dist": 2.0,
                "status": "Database belum dibangun"
            }

        v_input = self.ekstraksi_embedding(face_img_bgr, auto_crop=auto_crop)

        terbaik_sim = -1.0
        terbaik_nim = None
        terbaik_dist = 2.0

        for nim, v_db in self.centroids.items():
            # Dot Product manual antar-vektor 512 dimensi
            dot_prod = float(np.dot(v_input, v_db))
            euc_dist = float(np.sqrt(np.sum((v_input - v_db) ** 2)))

            if dot_prod > terbaik_sim:
                terbaik_sim = dot_prod
                terbaik_nim = nim
                terbaik_dist = euc_dist

        is_dikenal = terbaik_sim >= threshold_cosine
        nama_hasil = self.nama_map.get(terbaik_nim, terbaik_nim) if is_dikenal else "Wajah Tidak Dikenal"

        return {
            "dikenal": is_dikenal,
            "nim": terbaik_nim if is_dikenal else None,
            "nama": nama_hasil,
            "cosine_sim": round(terbaik_sim, 4),
            "euclidean_dist": round(terbaik_dist, 4),
            "ambang_batas": threshold_cosine
        }

    def _save_cache(self) -> None:
        try:
            np.savez_compressed(
                CACHE_CENTROIDS_PATH,
                nims=list(self.centroids.keys()),
                centroids=list(self.centroids.values()),
                namas=[self.nama_map.get(k, k) for k in self.centroids.keys()]
            )
        except Exception as e:
            print(f"[CACHE] Gagal menyimpan cache centroid: {e}")

    def _load_cache(self) -> None:
        if os.path.exists(CACHE_CENTROIDS_PATH):
            try:
                data = np.load(CACHE_CENTROIDS_PATH, allow_pickle=True)
                nims = data["nims"]
                centroids = data["centroids"]
                namas = data["namas"]
                for i in range(len(nims)):
                    nim = str(nims[i])
                    self.centroids[nim] = centroids[i]
                    self.nama_map[nim] = str(namas[i])
                print(f"[INIT] Berhasil memuat {len(self.centroids)} centroid mahasiswa dari cache.")
            except Exception:
                pass


# Instance singleton global
face_recognizer = ManualFaceRecognizer()


if __name__ == "__main__":
    print("=" * 65)
    print("  UJI COBA SISTEM PENGENALAN WAJAH MANUAL (YOLOv8 + MOBILEFACENET + NUMPY)")
    print("=" * 65)

    face_recognizer.bangun_database_mahasiswa(force_recompute=True)

    test_dir = os.path.join(PROJECT_ROOT, "dataset", "dataset_absensi")
    sample_subfolders = sorted([f for f in os.listdir(test_dir) if os.path.isdir(os.path.join(test_dir, f))])

    print("\n--- PENGUJIAN AKURASI KEMIRIPAN (SELF-TEST RECOGNITION) ---")
    for sub in sample_subfolders:
        sub_path = os.path.join(test_dir, sub)
        sample_photos = sorted([f for f in os.listdir(sub_path) if f.lower().endswith(('.jpg', '.png'))])
        if sample_photos:
            # Gunakan foto kedua untuk menguji generalisasi
            test_img_path = os.path.join(sub_path, sample_photos[min(1, len(sample_photos) - 1)])
            img = cv2.imread(test_img_path)
            hasil = face_recognizer.kenali_wajah(img, threshold_cosine=0.40, auto_crop=True)
            print(f"Foto Uji : {sub[:30]}...")
            print(f"  ↳ Terprediksi : {hasil['nama']} ({hasil['nim']})")
            print(f"  ↳ Cosine Sim  : {hasil['cosine_sim']} (>= 0.40: {'Cocok ✅' if hasil['dikenal'] else 'Gagal ❌'})")
            print(f"  ↳ Euclidean   : {hasil['euclidean_dist']}\n")
    print("=" * 65)
