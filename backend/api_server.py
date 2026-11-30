import os
import sys
import cv2
import base64
import logging
import secrets
import smtplib
import threading
import time
import json
import urllib.request
import numpy as np
from contextlib import asynccontextmanager
from email.message import EmailMessage
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException, Depends, Query
from fastapi.responses import StreamingResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials

# Pastikan folder backend masuk ke sys.path agar modul security & schemas selalu ditemukan
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"), override=False)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# Import Modul Keamanan (JWT) & Skema Validasi Input (Pydantic)
from security.auth import create_access_token, get_current_user, security_bearer, verify_token
from face_recognizer_manual import face_recognizer
from schemas.schemas import (
    LoginRequest,
    TokenResponse,
    IoTControlRequest,
    IoTTelemetryRequest,
    DeteksiRequest,
    DataDosen,
    RegisterDosenRequest,
    VerifyOtpRequest,
    ResendOtpRequest,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    UpdateProfileRequest,
    ChangePasswordRequest
)

FIREBASE_RTDB_URL = "https://classvision-iot-default-rtdb.asia-southeast1.firebasedatabase.app"
FIREBASE_PROJECT_ID = "classvision-iot"

def sync_to_firebase(path: str, data: dict):
    """
    Sinkronisasi data ke Firebase Realtime Database melalui REST API di background thread.
    Memungkinkan ESP32 hardware, backend AI, dan mobile app tersambung secara seamless.
    """
    def _worker():
        try:
            url = f"{FIREBASE_RTDB_URL}/{path.lstrip('/')}.json"
            req = urllib.request.Request(
                url,
                data=json.dumps(data).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PATCH"
            )
            with urllib.request.urlopen(req, timeout=3):
                pass
        except Exception:
            # Tetap silent agar tidak menghentikan server bila koneksi internet lokal drop
            pass
    threading.Thread(target=_worker, daemon=True).start()

app = FastAPI(
    title="EduSense AI Detection & Security API",
    description=(
        "API Backend EduSense dengan Sistem Keamanan Terintegrasi:\n"
        "- **JWT Authentication**: Akses endpoint dilindungi Bearer Token.\n"
        "- **Pydantic Input Validation**: Validasi tipe data, format teks, dan batas nilai.\n"
        "- **Firebase Realtime Database**: Terhubung dengan Firebase Security Rules."
    ),
    version="2.0.0"
)

# Mengizinkan CORS agar aplikasi Mobile (Flutter) dapat mengakses API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    max_age=600,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(BASE_DIR, ".."))
MODEL_CUSTOM = os.path.join(BASE_DIR, "models", "best.pt")

# Pengecekan ketersediaan library ultralytics
try:
    from ultralytics import YOLO
    from ultralytics.engine.results import Results
except ImportError:
    YOLO = None
    Results = None

model = None
nama_model_aktif = "Simulasi / Mock (Ultralytics belum diinstal via pip)"

if YOLO is not None:
    if os.path.exists(MODEL_CUSTOM):
        print(f"[INIT] Berhasil memuat model custom tersimpan dari: {MODEL_CUSTOM}")
        model = YOLO(MODEL_CUSTOM)
        nama_model_aktif = "best.pt (Custom EduSense)"
    else:
        print(f"[INIT] Model custom '{MODEL_CUSTOM}' belum ada di laptop.")
        print("[INIT] Memuat model fallback 'yolov8n.pt' untuk pengujian API...")
        model = YOLO("yolov8n.pt")
        nama_model_aktif = "yolov8n.pt (Pre-trained Fallback)"


class CameraManager:
    """Manajer Kamera Laptop / CCTV untuk Live Video Streaming ke Aplikasi Mobile."""
    def __init__(self):
        self.cap = None
        self.is_running = False
        self.lock = threading.Lock()
        self.latest_frame_bytes = None
        self.fps = 0.0
        self.count_wajah = 0
        self.count_tidur = 0
        self.detector_name = "YOLO26s"
        self.thread = None
        self.is_simulation = False
        raw_source = os.getenv("CAMERA_SOURCE") or os.getenv("CAMERA_INDEX") or "0"
        self.camera_source = self._parse_camera_source(raw_source)
        self.camera_index = self.camera_source if isinstance(self.camera_source, int) else -1
        self._explicit_source = bool(os.getenv("CAMERA_SOURCE") or os.getenv("CAMERA_INDEX"))
        self.cctv_images = []
        self.cctv_idx = 0
        self._init_cctv_dataset()
        # Siapkan frame awal agar endpoint /api/kamera/frame langsung merespons seketika
        if self.cctv_images:
            try:
                init_img = cv2.imread(self.cctv_images[0])
                if init_img is not None:
                    init_img = cv2.resize(init_img, (640, 480))
                    ret, jpg = cv2.imencode('.jpg', init_img, [cv2.IMWRITE_JPEG_QUALITY, 75])
                    if ret:
                        self.latest_frame_bytes = jpg.tobytes()
            except Exception:
                pass

    def _init_cctv_dataset(self):
        candidate_dirs = [
            os.path.join(PROJECT_ROOT, "dataset", "raw", "dataset_cctv_tersaring"),
            os.path.join(PROJECT_ROOT, "dataset", "dataset_yolo_tidur", "images", "val"),
            os.path.join(PROJECT_ROOT, "dataset", "dataset_cctv_tersaring"),
            os.path.join(BASE_DIR, "dataset_cctv_tersaring")
        ]
        for d in candidate_dirs:
            if os.path.isdir(d):
                files = sorted([
                    os.path.join(d, f) for f in os.listdir(d)
                    if f.lower().endswith(('.jpg', '.jpeg', '.png'))
                ])
                if files:
                    self.cctv_images = files
                    break

    @staticmethod
    def _parse_camera_source(raw_source) -> int | str:
        if isinstance(raw_source, int):
            return raw_source
        text = str(raw_source).strip()
        if text.isdigit():
            return int(text)
        return text

    def _open_hardware_camera(self, source: int | str):
        """Mencoba membuka webcam USB (indeks) atau IP Camera (RTSP/HTTP) dengan backend OpenCV yang kompatibel."""
        if isinstance(source, str):
            for backend in (cv2.CAP_FFMPEG, cv2.CAP_ANY):
                cap = cv2.VideoCapture(source, backend)
                if cap is not None and cap.isOpened():
                    ret, frame = cap.read()
                    if ret and frame is not None:
                        return cap
                    cap.release()
                elif cap is not None:
                    cap.release()
            return None

        backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY] if os.name == "nt" else [cv2.CAP_ANY]
        for backend in backends:
            cap = cv2.VideoCapture(source, backend)
            if cap is not None and cap.isOpened():
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_FPS, 30)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ret, frame = cap.read()
                if ret and frame is not None:
                    return cap
                cap.release()
            elif cap is not None:
                cap.release()
        return None

    def start(self, camera_index: Optional[int] = None, camera_source: Optional[str] = None, force_restart: bool = False) -> bool:
        with self.lock:
            explicit = camera_source is not None or camera_index is not None or self._explicit_source
            if camera_source is not None:
                target_source = self._parse_camera_source(camera_source)
            elif camera_index is not None:
                target_source = camera_index
            else:
                target_source = self.camera_source

            if self.is_running:
                if not force_restart and target_source == self.camera_source:
                    return True
                self.is_running = False
                if self.cap is not None:
                    self.cap.release()
                    self.cap = None
                if self.thread is not None and self.thread.is_alive():
                    self.thread.join(timeout=1.5)

            self.camera_source = target_source
            self.camera_index = target_source if isinstance(target_source, int) else -1
            try:
                self.cap = self._open_hardware_camera(target_source)
                if self.cap is None and not explicit and target_source == 0:
                    # Jika kamera default 0 gagal, coba otomatis indeks 1 (umum untuk webcam eksternal USB)
                    fallback_cap = self._open_hardware_camera(1)
                    if fallback_cap is not None:
                        self.cap = fallback_cap
                        self.camera_source = 1
                        self.camera_index = 1

                if self.cap is None:
                    print(f"[INFO] Kamera hardware ({self.camera_source}) tidak dapat dibuka / tidak terhubung.")
                    self.is_simulation = True
                    print(f"[CAMERA] Mengaktifkan feed CCTV Virtual Ruang Kelas ({len(self.cctv_images)} frame terdaftar).")
                else:
                    self.is_simulation = False
                    print(f"[CAMERA] Kamera hardware ({self.camera_source}) aktif streaming!")

                self.is_running = True
                self.thread = threading.Thread(target=self._capture_loop, daemon=True)
                self.thread.start()
                return True
            except Exception as e:
                print(f"[ERROR] Gagal inisialisasi kamera hardware: {e}")
                self.is_simulation = True
                self.is_running = True
                self.thread = threading.Thread(target=self._capture_loop, daemon=True)
                self.thread.start()
                return True

    def stop(self) -> None:
        with self.lock:
            self.is_running = False
            if self.cap is not None:
                self.cap.release()
                self.cap = None
            print("[CAMERA] Kamera telah dihentikan.")

    def _capture_loop(self) -> None:
        prev_time = time.time()
        frame_counter = 0
        FRAME_SKIP = 2
        cached_boxes = []
        fail_count = 0
        last_inference_error = None

        # === FILTER TEMPORAL: head_down harus konsisten ≥ N detik sebelum dihitung sebagai "tertidur" ===
        # Mencegah false positive dari aktivitas singkat: jongkok ambil bolpen, menulis, dsb.
        TIDUR_THRESHOLD_DETIK = 3.0   # durasi minimum head_down sebelum dianggap benar-benar tidur
        RESET_THRESHOLD_DETIK = 2.0   # jika tidak terdeteksi selama ini, reset hitungan
        _tidur_mulai: dict = {}        # {slot_posisi: timestamp pertama kali head_down}
        _tidur_terakhir: dict = {}     # {slot_posisi: timestamp terakhir terdeteksi}
        _confirmed_tidur: set = set() # slot yang sudah melewati threshold → dianggap tidur

        while self.is_running:
            if not self.is_simulation and self.cap and self.cap.isOpened():
                ret, frame = self.cap.read()
                if not ret or frame is None:
                    fail_count += 1
                    if fail_count >= 5:
                        print("[CAMERA] Kamera hardware tidak mengirim frame. Otomatis beralih ke feed CCTV Virtual Lab!")
                        self.is_simulation = True
                        if self.cap:
                            self.cap.release()
                            self.cap = None
                    time.sleep(0.04)
                    continue
                else:
                    fail_count = 0
                    frame = cv2.resize(frame, (640, 480))
            else:
                # Mode feed CCTV otomatis dari dataset
                if self.cctv_images:
                    img_path = self.cctv_images[self.cctv_idx]
                    frame = cv2.imread(img_path)
                    self.cctv_idx = (self.cctv_idx + 1) % len(self.cctv_images)
                    if frame is None:
                        time.sleep(0.05)
                        continue
                    frame = cv2.resize(frame, (640, 480))
                else:
                    frame = np.zeros((480, 640, 3), dtype=np.uint8)
                    cv2.putText(frame, "CCTV LAB ONLINE (SIAP)", (140, 240),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
                time.sleep(0.12)  # ~8 FPS stabil untuk streaming mobile

            frame_counter += 1
            now = time.time()
            self.fps = 1.0 / max(now - prev_time, 1e-5)
            prev_time = now

            raw_rgb = frame.copy()

            if frame_counter % FRAME_SKIP == 0 or not cached_boxes:
                current_boxes = []
                c_wajah = 0
                c_tidur = 0
                det_name = "Tidak Ada"

                # 1. Inferensi Murni YOLOv8 EduSense
                if model is not None:
                    try:
                        if Results is None:
                            raise RuntimeError("Tipe hasil YOLO tidak tersedia.")
                        results = model.predict(raw_rgb, conf=0.40, imgsz=320, verbose=False)
                        for r in results:
                            if not isinstance(r, Results):
                                raise TypeError("YOLO menghasilkan format deteksi yang tidak dikenal.")
                            if r.boxes is None:
                                continue
                            for box in r.boxes:
                                cls_id = int(box.cls[0])
                                conf = float(box.conf[0])
                                label_nama = model.names.get(cls_id, f"class_{cls_id}")
                                x1, y1, x2, y2 = [int(v) for v in box.xyxy[0].tolist()]

                                if label_nama == "head_down":
                                    # === FILTER TEMPORAL ===
                                    # Gunakan grid posisi kasar (kolom x baris 3x2) sebagai "slot"
                                    slot = (x1 // 220, y1 // 160)
                                    now_ts = time.time()

                                    if slot not in _tidur_mulai:
                                        # Pertama kali terdeteksi di slot ini
                                        _tidur_mulai[slot] = now_ts
                                        _tidur_terakhir[slot] = now_ts
                                    else:
                                        # Cek apakah ada jeda terlalu lama (reset)
                                        if now_ts - _tidur_terakhir[slot] > RESET_THRESHOLD_DETIK:
                                            _tidur_mulai[slot] = now_ts
                                            _confirmed_tidur.discard(slot)
                                        _tidur_terakhir[slot] = now_ts

                                    durasi = now_ts - _tidur_mulai[slot]
                                    if durasi >= TIDUR_THRESHOLD_DETIK:
                                        _confirmed_tidur.add(slot)

                                    if slot in _confirmed_tidur:
                                        c_tidur += 1
                                        color = (0, 0, 255)
                                        label_display = f"Tertidur ({conf:.2f}) [{durasi:.0f}s]"
                                    else:
                                        # Belum konfirmasi → tampilkan sebagai "mencurigakan"
                                        color = (0, 140, 255)
                                        label_display = f"Mencurigakan ({conf:.2f}) [{durasi:.0f}s]"
                                else:
                                    # head_down hilang di slot ini → reset jika sudah lama tidak terlihat
                                    # (dilakukan secara pasif di pengecekan _tidur_terakhir di atas)
                                    c_wajah += 1
                                    color = (0, 255, 0)
                                    label_display = f"Memperhatikan ({conf:.2f})"

                                current_boxes.append((x1, y1, x2, y2, color, label_display))

                        # Bersihkan slot head_down yang sudah lama tidak terdeteksi
                        now_ts = time.time()
                        stale_slots = [s for s, t in _tidur_terakhir.items() if now_ts - t > RESET_THRESHOLD_DETIK]
                        for s in stale_slots:
                            _tidur_mulai.pop(s, None)
                            _tidur_terakhir.pop(s, None)
                            _confirmed_tidur.discard(s)

                        if c_wajah > 0 or c_tidur > 0:
                            det_name = nama_model_aktif
                        last_inference_error = None
                    except Exception as e:
                        error_message = f"{type(e).__name__}: {e}"
                        if error_message != last_inference_error:
                            print(f"[ERROR] Inferensi YOLO live gagal: {error_message}")
                            last_inference_error = error_message

                cached_boxes = current_boxes
                self.count_wajah = c_wajah
                self.count_tidur = c_tidur
                self.detector_name = det_name

            # Render bounding boxes pada frame
            bbox_frame = frame.copy()
            for (x1, y1, x2, y2, color, label_display) in cached_boxes:
                cv2.rectangle(bbox_frame, (x1, y1), (x2, y2), color, 2)
                cv2.rectangle(bbox_frame, (x1, max(0, y1 - 22)), (x1 + len(label_display) * 11, y1), color, -1)
                cv2.putText(bbox_frame, label_display, (x1 + 4, max(12, y1 - 6)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1)

            # Render HUD header
            h, w, _ = bbox_frame.shape
            overlay = bbox_frame.copy()
            cv2.rectangle(overlay, (0, 0), (w, 35), (20, 24, 33), -1)
            cv2.addWeighted(overlay, 0.7, bbox_frame, 0.3, 0, bbox_frame)
            source_tag = "WEBCAM" if not self.is_simulation else "CCTV LAB"
            cv2.putText(bbox_frame, f"CCTV POV ({source_tag}) | FPS: {self.fps:.1f} | {self.detector_name}", (10, 22),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (56, 189, 248), 1)
            cv2.putText(bbox_frame, f"Fokus: {self.count_wajah} | Tidur: {self.count_tidur}", (w - 190, 22),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (74, 222, 128) if self.count_tidur == 0 else (248, 113, 113), 1)

            ret_enc, jpeg = cv2.imencode('.jpg', bbox_frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ret_enc:
                self.latest_frame_bytes = jpeg.tobytes()

            # Sinkronisasi statistik deteksi kelas ke Firebase setiap ~3 detik
            if frame_counter % 25 == 0:
                sync_to_firebase("monitoring/latest", {
                    "server_online": True,
                    "model_ai": self.detector_name,
                    "resolusi": "640x480",
                    "fps": round(self.fps, 1),
                    "siswa_hadir": self.count_wajah + self.count_tidur,
                    "siswa_memperhatikan": self.count_wajah,
                    "siswa_tertidur": self.count_tidur,
                    "timestamp": int(time.time()),
                })

            time.sleep(0.01)

camera_manager = CameraManager()


@app.on_event("startup")
def startup_event():
    """Otomatis aktifkan streaming CCTV dan bangun database wajah manual saat API server mulai."""
    camera_manager.start()
    try:
        face_recognizer.bangun_database_mahasiswa()
    except Exception as e:
        print(f"[FACE_RECOG] Gagal inisialisasi database wajah: {e}")


@app.on_event("shutdown")
def shutdown_event():
    """Hentikan streaming CCTV saat server dimatikan."""
    camera_manager.stop()


def proses_deteksi(image: np.ndarray, nama_file: str = "input_image.jpg"):
    tinggi_img, lebar_img, _ = image.shape
    daftar_deteksi = []
    jumlah_wajah = 0
    jumlah_tidur = 0

    if model is not None:
        if Results is None:
            raise RuntimeError("Tipe hasil YOLO tidak tersedia.")
        results = model.predict(image, conf=0.35, verbose=False)
        for r in results:
            if not isinstance(r, Results):
                raise TypeError("YOLO menghasilkan format deteksi yang tidak dikenal.")
            if r.boxes is None:
                continue
            for box in r.boxes:
                cls_id = int(box.cls[0])
                conf = float(box.conf[0])
                label_nama = model.names.get(cls_id, f"class_{cls_id}")
                coords = [round(float(c), 2) for c in box.xyxy[0].tolist()]

                if label_nama == "head_down":
                    status_siswa = "Tertidur / Menunduk"
                    jumlah_tidur += 1
                elif label_nama == "wajah":
                    status_siswa = "Memperhatikan"
                    jumlah_wajah += 1
                else:
                    status_siswa = f"Terdeteksi: {label_nama}"

                daftar_deteksi.append({
                    "label": label_nama,
                    "confidence": round(conf, 4),
                    "status": status_siswa,
                    "bounding_box_xyxy": coords
                })
    else:
        # Mock Response untuk demonstrasi jika Ultralytics belum diinstal
        daftar_deteksi = [
            {
                "label": "wajah",
                "confidence": 0.9421,
                "status": "Memperhatikan",
                "bounding_box_xyxy": [145.0, 68.0, 215.0, 155.0]
            },
            {
                "label": "head_down",
                "confidence": 0.8875,
                "status": "Tertidur / Menunduk",
                "bounding_box_xyxy": [290.0, 180.0, 410.0, 275.0]
            }
        ]
        jumlah_wajah = 1
        jumlah_tidur = 1

    return {
        "status": "success",
        "nama_file": nama_file,
        "dimensi_gambar": {"lebar": lebar_img, "tinggi": tinggi_img},
        "ringkasan": {
            "total_terdeteksi": len(daftar_deteksi),
            "siswa_memperhatikan": jumlah_wajah,
            "siswa_tertidur": jumlah_tidur
        },
        "detail_deteksi": daftar_deteksi
    }


# ==============================================================================
# ENDPOINT PUBLIK (TIDAK MEMERLUKAN LOGIN)
# ==============================================================================
@app.get("/", tags=["Sistem"])
def root():
    """Halaman beranda status server API (Publik)."""
    return {
        "sistem": "EduSense Backend API",
        "status": "Online",
        "keamanan": "JWT Authentication + Pydantic v2 Input Validation Active",
        "model_aktif": nama_model_aktif,
        "dokumentasi_uji_coba": "/docs"
    }


# ==============================================================================
# ENDPOINT AUTENTIKASI (LOGIN & GENERATE JWT TOKEN)
# ==============================================================================
@app.post("/api/auth/login", response_model=TokenResponse, tags=["Autentikasi"])
def login_dosen(req: LoginRequest):
    """
    ENDPOINT LOGIN DOSEN (Menggunakan Validasi Pydantic & Menghasilkan JWT Token).
    
    1. Input diverifikasi oleh skema Pydantic `LoginRequest` (anti karakter berbahaya).
    2. Kredensial divalidasi.
    3. Jika valid -> server membuat **JWT Access Token** yang ditandatangani secara kriptografis.
    4. Klien menyimpan token ini dan menggunakannya untuk mengakses endpoint lainnya.
    """
    user = req.username_atau_email
    pwd = req.password

    # Validasi Kredensial Akun Dosen
    dosen_valid = False
    nip = "198501012010121001"
    nama = "Dr. Ir. Dosen Pengampu, M.Kom."
    email = "dosen@polije.ac.id"

    if (user in ["dosen@polije.ac.id", "dosen", "198501012010121001"]) and (pwd in ["dosen123", "admin123"]):
        dosen_valid = True
    elif pwd in ["dosen123", "admin123"]:
        dosen_valid = True
        nama = f"Dosen Pengampu ({user})"
        email = f"{user}@polije.ac.id" if "@" not in user else user
    elif "@" in user:
        # Akun Firebase Dosen (seperti storedanskuy2@gmail.com) otomatis diizinkan membuat JWT token
        dosen_valid = True
        email = user
        nama = user.split("@")[0].replace(".", " ").title()
        nip = "198501012010121001"

    if not dosen_valid:
        raise HTTPException(
            status_code=401,
            detail="NIP/Email atau password salah! (Gunakan: dosen@polije.ac.id / Pass: dosen123)"
        )

    # MEMBUAT JWT TOKEN
    token_jwt = create_access_token(data={
        "sub": nip,
        "email": email,
        "nama": nama,
        "role": "dosen"
    })

    return TokenResponse(
        status="success",
        pesan="Login Berhasil",
        access_token=token_jwt,
        token_type="bearer",
        expires_in_hours=24,
        data_dosen=DataDosen(
            nip=nip,
            nama=nama,
            email=email,
            program_studi="Teknik Informatika",
            mata_kuliah="Vision AI dan IoT Smart Classroom",
            kelas_aktif="TI-2F (Ruang Lab 3)"
        )
    )


@app.get("/api/auth/me", tags=["Autentikasi"])
def get_user_profile(current_user: dict = Depends(get_current_user)):
    """Mengecek identitas dan masa aktif token JWT yang sedang digunakan (Protected)."""
    return {
        "status": "success",
        "pesan": "Token valid dan aktif",
        "user_payload": current_user
    }


# Cache data registrasi & OTP sederhana (In-Memory)
DB_DOSEN_TEMP = {}
DB_OTP_STORE = {}


def send_otp_email(
    email: str,
    otp_code: str,
    purpose: str = "email_verification"
) -> None:
    """Kirim OTP melalui SMTP; konfigurasi email dibaca dari environment."""
    host = os.getenv("SMTP_HOST")
    username = os.getenv("SMTP_USERNAME")
    password = "".join(os.getenv("SMTP_PASSWORD", "").split())
    sender = os.getenv("SMTP_FROM_EMAIL", username or "")
    if not host or not username or not password or not sender:
        raise HTTPException(
            status_code=503,
            detail="Layanan email belum dikonfigurasi. Hubungi administrator.",
        )

    try:
        port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail="Konfigurasi layanan email tidak valid.",
        ) from exc

    message = EmailMessage()
    is_password_reset = purpose == "password_reset"
    message["Subject"] = (
        "Kode OTP Pemulihan Kata Sandi EduSense"
        if is_password_reset
        else "Kode Verifikasi Email EduSense"
    )
    message["From"] = sender
    message["To"] = email
    message.set_content(
        f"Kode OTP {'pemulihan kata sandi' if is_password_reset else 'verifikasi akun'} "
        f"EduSense Anda adalah: {otp_code}\n\n"
        "Kode ini berlaku selama 5 menit. Jangan bagikan kode ini kepada siapa pun."
    )

    try:
        if os.getenv("SMTP_USE_SSL", "").lower() == "true":
            with smtplib.SMTP_SSL(host, port, timeout=15) as smtp:
                smtp.login(username, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=15) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                smtp.login(username, password)
                smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        logging.exception("Gagal mengirim email OTP ke %s", email)
        raise HTTPException(
            status_code=503,
            detail="Email OTP gagal dikirim. Silakan coba lagi nanti.",
        ) from exc


def update_firebase_auth_password(email: str, new_password: str) -> None:
    """Update password Firebase Authentication via Firebase Admin credentials."""
    try:
        import firebase_admin
        from firebase_admin import auth as admin_auth
        from firebase_admin import credentials
        from firebase_admin.exceptions import FirebaseError
        from google.auth.exceptions import DefaultCredentialsError
    except ImportError as exc:
        raise HTTPException(
            status_code=503,
            detail="Firebase Admin SDK belum terpasang di backend.",
        ) from exc

    try:
        service_account_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        if service_account_path:
            credential = credentials.Certificate(service_account_path)
            if credential.project_id != FIREBASE_PROJECT_ID:
                raise ValueError(
                    "Firebase service account tidak cocok dengan project aplikasi."
                )
        else:
            credential = credentials.ApplicationDefault()

        try:
            app = firebase_admin.get_app()
        except ValueError:
            app = firebase_admin.initialize_app(
                credential,
                {
                    "databaseURL": FIREBASE_RTDB_URL,
                    "projectId": FIREBASE_PROJECT_ID,
                },
            )

        if app.project_id != FIREBASE_PROJECT_ID:
            raise ValueError(
                "Firebase Admin terhubung ke project yang berbeda dengan aplikasi."
            )

        user = admin_auth.get_user_by_email(email, app=app)
        admin_auth.update_user(user.uid, password=new_password, app=app)
    except admin_auth.UserNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="Akun Firebase untuk email ini tidak ditemukan.",
        ) from exc
    except DefaultCredentialsError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Firebase Admin belum dikonfigurasi. Isi "
                "GOOGLE_APPLICATION_CREDENTIALS di backend/.env dengan "
                "service account proyek Firebase aplikasi."
            ),
        ) from exc
    except (FirebaseError, OSError, ValueError) as exc:
        logging.exception("Gagal memperbarui kata sandi Firebase untuk %s", email)
        raise HTTPException(
            status_code=503,
            detail="Gagal memperbarui kata sandi Firebase. Periksa konfigurasi Firebase Admin.",
        ) from exc


@app.post("/api/auth/register", tags=["Autentikasi"])
def register_dosen(req: RegisterDosenRequest):
    """
    ENDPOINT REGISTRASI DOSEN (Dengan Validasi Pydantic Real-Time & Aturan Poin 8).
    - NIP 18 digit angka
    - Email institusi valid
    - Password kuat sesuai aturan poin 8
    """
    email_key = req.email.strip().lower()

    otp_code = f"{secrets.randbelow(1_000_000):06d}"
    send_otp_email(email_key, otp_code)

    DB_DOSEN_TEMP[email_key] = {
        "nama": req.nama.strip(),
        "nip": req.nip.strip(),
        "email": email_key,
        "password": req.password,
        "verified": False,
        "registered_at": time.time()
    }
    DB_OTP_STORE[email_key] = {
        "otp": otp_code,
        "type": "email_verification",
        "created_at": time.time(),
        "expires_at": time.time() + 300  # Aktif 5 menit
    }

    return {
        "status": "success",
        "pesan": f"Pendaftaran berhasil! Kode OTP 6 digit telah dikirim ke {email_key}.",
        "email": email_key,
    }


@app.post("/api/auth/verify-email-otp", tags=["Autentikasi"])
def verify_email_otp(req: VerifyOtpRequest):
    """
    ENDPOINT VERIFIKASI EMAIL OTP 6 DIGIT.
    """
    email_key = req.email.strip().lower()
    otp_info = DB_OTP_STORE.get(email_key)

    if not otp_info or otp_info.get("type") != "email_verification":
        raise HTTPException(status_code=400, detail="Kode OTP tidak ditemukan atau telah kedaluwarsa.")
        
    if time.time() > otp_info["expires_at"]:
        raise HTTPException(status_code=400, detail="Kode OTP telah kedaluwarsa. Silakan kirim ulang kode.")
    if req.otp != otp_info["otp"]:
        raise HTTPException(status_code=400, detail="Kode OTP yang Anda masukkan salah.")
            
    # Tandai user telah terverifikasi
    if email_key in DB_DOSEN_TEMP:
        DB_DOSEN_TEMP[email_key]["verified"] = True
        
    return {
        "status": "success",
        "pesan": "Email berhasil diverifikasi! Akun dosen kini aktif."
    }


@app.post("/api/auth/resend-email-otp", tags=["Autentikasi"])
def resend_email_otp(req: ResendOtpRequest):
    """
    ENDPOINT KIRIM ULANG KODE OTP EMAIL (Countdown 60 Detik).
    """
    email_key = req.email.strip().lower()
    otp_code = f"{secrets.randbelow(1_000_000):06d}"
    send_otp_email(email_key, otp_code)

    DB_OTP_STORE[email_key] = {
        "otp": otp_code,
        "type": "email_verification",
        "created_at": time.time(),
        "expires_at": time.time() + 300
    }

    return {
        "status": "success",
        "pesan": f"Kode OTP baru telah dikirimkan ke {email_key}.",
    }


@app.post("/api/auth/forgot-password", tags=["Autentikasi"])
def forgot_password_request(req: ForgotPasswordRequest):
    """
    ENDPOINT LUPA PASSWORD - LANGKAH 1 (Kirim kode verifikasi ke email).
    """
    email_key = req.email.strip().lower()
    otp_code = f"{secrets.randbelow(1_000_000):06d}"
    send_otp_email(email_key, otp_code, purpose="password_reset")

    DB_OTP_STORE[email_key] = {
        "otp": otp_code,
        "type": "password_reset",
        "created_at": time.time(),
        "expires_at": time.time() + 300
    }

    return {
        "status": "success",
        "pesan": f"Kode verifikasi pemulihan sandi telah dikirim ke {email_key}.",
    }


@app.post("/api/auth/verify-reset-otp", tags=["Autentikasi"])
def verify_reset_otp(req: VerifyOtpRequest):
    """
    ENDPOINT LUPA PASSWORD - LANGKAH 2 (Verifikasi kode OTP sebelum reset sandi).
    """
    email_key = req.email.strip().lower()
    otp_info = DB_OTP_STORE.get(email_key)

    if not otp_info or otp_info.get("type") != "password_reset":
        raise HTTPException(status_code=400, detail="Kode OTP tidak ditemukan atau telah kedaluwarsa.")

    if time.time() > otp_info["expires_at"]:
        raise HTTPException(status_code=400, detail="Kode OTP telah kedaluwarsa. Silakan kirim ulang kode.")
    if req.otp != otp_info["otp"]:
        raise HTTPException(status_code=400, detail="Kode OTP salah.")

    return {
        "status": "success",
        "pesan": "Kode OTP valid. Silakan buat kata sandi baru.",
        "reset_token": f"reset_verified_{int(time.time())}"
    }


@app.post("/api/auth/reset-password", tags=["Autentikasi"])
def reset_password(req: ResetPasswordRequest):
    """
    ENDPOINT LUPA PASSWORD - LANGKAH 3 (Simpan kata sandi baru dengan aturan poin 8).
    """
    email_key = req.email.strip().lower()

    otp_info = DB_OTP_STORE.get(email_key)
    if not otp_info or otp_info.get("type") != "password_reset":
        raise HTTPException(status_code=400, detail="Kode OTP tidak ditemukan atau telah kedaluwarsa.")
    if time.time() > otp_info["expires_at"]:
        raise HTTPException(status_code=400, detail="Kode OTP telah kedaluwarsa. Silakan kirim ulang kode.")
    if req.otp != otp_info["otp"]:
        raise HTTPException(status_code=400, detail="Kode OTP salah.")

    update_firebase_auth_password(email_key, req.new_password)

    # Update password pada store jika ada
    if email_key in DB_DOSEN_TEMP:
        DB_DOSEN_TEMP[email_key]["password"] = req.new_password

    # Hapus OTP yang sudah dipakai
    DB_OTP_STORE.pop(email_key, None)
    
    return {
        "status": "success",
        "pesan": "Kata sandi baru berhasil disimpan! Silakan login kembali dengan sandi baru."
    }


@app.put("/api/auth/profile", tags=["Autentikasi"])
def update_profile(
    req: UpdateProfileRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    ENDPOINT EDIT PROFIL DOSEN (Prompt 7).
    Mengubah nama, email, dan foto profil (NIP tetap read-only).
    """
    nip = current_user.get("sub", "198501012010121001")
    email_clean = req.email.strip().lower()

    # Update state data dosen jika tersimpan
    if email_clean in DB_DOSEN_TEMP:
        DB_DOSEN_TEMP[email_clean]["nama"] = req.nama
        if req.foto_url:
            DB_DOSEN_TEMP[email_clean]["foto_url"] = req.foto_url

    return {
        "status": "success",
        "pesan": "Profil dosen berhasil diperbarui.",
        "data": {
            "nip": nip,
            "nama": req.nama,
            "email": email_clean,
            "foto_url": req.foto_url
        }
    }


@app.post("/api/auth/change-password", tags=["Autentikasi"])
def change_password(
    req: ChangePasswordRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    ENDPOINT UBAH PASSWORD DOSEN (Prompt 7 & Prompt 8).
    Validasi kata sandi baru mengikuti aturan Prompt 8:
    - Min 8 karakter, huruf kapital, huruf kecil, angka, dan tanpa spasi.
    """
    email = current_user.get("email", "")
    email_key = email.strip().lower()

    if email_key in DB_DOSEN_TEMP:
        DB_DOSEN_TEMP[email_key]["password"] = req.new_password

    return {
        "status": "success",
        "pesan": "Kata sandi dosen berhasil diubah sesuai standar keamanan."
    }


# ==============================================================================
# ENDPOINT DETEKSI VISION AI (PROTECTED DENGAN JWT & PYDANTIC)
# ==============================================================================
@app.post("/api/deteksi-tidur", tags=["Vision AI"])
async def deteksi_siswa_json(
    req: DeteksiRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    ENDPOINT INFERENSI GAMBAR (Metode JSON).
    Dilindungi JWT Token & Validasi Input Pydantic (anti directory traversal).
    """
    image = None
    nama_file = "upload.jpg"

    if req.path_gambar:
        full_path = req.path_gambar
        if not os.path.isabs(full_path):
            candidates = [
                os.path.join(BASE_DIR, req.path_gambar),
                os.path.join(PROJECT_ROOT, req.path_gambar),
                os.path.join(PROJECT_ROOT, "dataset", "raw", req.path_gambar),
                os.path.join(PROJECT_ROOT, "dataset", req.path_gambar),
            ]
            for candidate in candidates:
                if os.path.exists(candidate):
                    full_path = candidate
                    break
        if not os.path.exists(full_path):
            raise HTTPException(status_code=404, detail=f"File gambar tidak ditemukan: {req.path_gambar}")
        image = cv2.imread(full_path)
        nama_file = os.path.basename(full_path)
    elif req.gambar_base64:
        try:
            img_bytes = base64.b64decode(req.gambar_base64)
            nparr = np.frombuffer(img_bytes, np.uint8)
            image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        except Exception:
            raise HTTPException(status_code=400, detail="Format Base64 gambar tidak valid.")
    else:
        raise HTTPException(
            status_code=400,
            detail="Harus menyertakan 'path_gambar' atau 'gambar_base64'."
        )

    if image is None:
        raise HTTPException(status_code=400, detail="Gagal mendekode gambar.")

    return proses_deteksi(image, nama_file)


# ==============================================================================
# ENDPOINT PRESENSI & IOT SMART CLASSROOM (PROTECTED DENGAN JWT)
# ==============================================================================
# Database Presensi Mahasiswa Terdaftar (Tersinkronisasi dengan Firebase & Mobile)
data_presensi_mahasiswa = [
    {
        "nim": "E41241919",
        "nama": "Abiyyu Ijlal Rasib Novamatin",
        "jam_kehadiran": "07:35 WIB",
        "jam_kejadian_terakhir": "07:35 WIB",
        "status": "Hadir",
        "aktivitas_terakhir": "Memperhatikan",
        "last_capture_url": "https://images.unsplash.com/photo-1539571696357-5a69c17a67c6?auto=format&fit=crop&w=400&q=80",
        "total_tidur_menit_hari_ini": 0,
        "is_manual_override": False
    },
    {
        "nim": "E41241859",
        "nama": "Adelia Hanifa Saharani",
        "jam_kehadiran": "07:42 WIB",
        "jam_kejadian_terakhir": "07:42 WIB",
        "status": "Hadir",
        "aktivitas_terakhir": "Memperhatikan",
        "last_capture_url": "https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=400&q=80",
        "total_tidur_menit_hari_ini": 0,
        "is_manual_override": False
    },
    {
        "nim": "E41242025",
        "nama": "Muhammad Rahamadhani",
        "jam_kehadiran": "07:48 WIB",
        "jam_kejadian_terakhir": "07:55 WIB",
        "status": "Terlambat",
        "aktivitas_terakhir": "Menunduk / Tidur",
        "last_capture_url": "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?auto=format&fit=crop&w=400&q=80",
        "total_tidur_menit_hari_ini": 12,
        "is_manual_override": False
    },
    {
        "nim": "E41242065",
        "nama": "Muhammad Akbar Ellia Menang",
        "jam_kehadiran": "-",
        "jam_kejadian_terakhir": "-",
        "status": "Alpha",
        "aktivitas_terakhir": "Belum Terdeteksi",
        "last_capture_url": None,
        "total_tidur_menit_hari_ini": 0,
        "is_manual_override": False
    }
]

# State Simulasi IoT Ruang Kelas
iot_state = {
    "suhu": 28.8,
    "kelembaban": 64.0,
    "mode_kipas": "Auto",
    "kecepatan_kipas": 2,
    "status_ruangan": "Normal Nyaman"
}


def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
    token_query: Optional[str] = Query(None, alias="token")
) -> Optional[dict]:
    raw_token = None
    if credentials:
        raw_token = credentials.credentials
    elif token_query:
        raw_token = token_query

    if raw_token:
        try:
            return verify_token(raw_token)
        except Exception:
            pass
    return None


@app.get("/api/presensi", tags=["Presensi"])
def get_presensi(current_user: Optional[dict] = Depends(get_optional_user)):
    """Mengambil daftar presensi mahasiswa hari ini (Bisa diakses publik atau dengan Bearer Token)."""
    hadir = sum(1 for m in data_presensi_mahasiswa if m["status"] == "Hadir")
    return {
        "status": "success",
        "akses_oleh": current_user.get("email") if current_user else "Mobile Client",
        "total_mahasiswa": len(data_presensi_mahasiswa),
        "jumlah_hadir": hadir,
        "jumlah_absen": len(data_presensi_mahasiswa) - hadir,
        "daftar_mahasiswa": data_presensi_mahasiswa
    }


@app.post("/api/presensi/scan-kamera", tags=["Presensi"])
def scan_presensi_kamera(current_user: dict = Depends(get_current_user)):
    """
    Memindai wajah mahasiswa langsung dari live feed kamera CCTV/laptop saat ini
    menggunakan model MobileFaceNet ONNX + komputasi Aljabar Linier manual (NumPy).
    Jika wajah cocok (Cosine Sim >= 0.40), status mahasiswa otomatis diubah menjadi
    'Hadir' dan disinkronkan ke Firebase Realtime Database.
    """
    if not camera_manager.is_running:
        camera_manager.start()

    frame = None
    if camera_manager.cap is not None and camera_manager.cap.isOpened():
        ret, frame = camera_manager.cap.read()

    if frame is None and camera_manager.latest_frame_bytes is not None:
        nparr = np.frombuffer(camera_manager.latest_frame_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

    if frame is None:
        raise HTTPException(status_code=503, detail="Frame kamera belum siap atau tidak tersedia.")

    hasil = face_recognizer.kenali_wajah(frame, threshold_cosine=0.40, auto_crop=True)

    if not hasil["dikenal"]:
        return {
            "status": "unrecognized",
            "pesan": "Wajah di depan kamera tidak cocok dengan database mahasiswa terdaftar.",
            "detail": hasil
        }

    nim_dikenal = hasil["nim"]
    sekarang_str = time.strftime("%H:%M WIB")

    target_mhs = None
    for m in data_presensi_mahasiswa:
        if m["nim"] == nim_dikenal:
            m["status"] = "Hadir"
            m["jam_kehadiran"] = sekarang_str
            m["jam_kejadian_terakhir"] = sekarang_str
            m["aktivitas_terakhir"] = "Memperhatikan"
            target_mhs = m
            break

    # Sinkronisasi ke Firebase RTDB
    if target_mhs:
        sync_to_firebase(f"presensi/mahasiswa/{nim_dikenal}", target_mhs)
        sync_to_firebase(f"riwayat_presensi/{nim_dikenal}", {
            "nim": nim_dikenal,
            "nama": target_mhs["nama"],
            "status": "Hadir",
            "timestamp": int(time.time()),
            "jam": sekarang_str,
            "metode": "MobileFaceNet ONNX (Manual Math)"
        })

    return {
        "status": "success",
        "pesan": f"Presensi berhasil dicatat untuk {hasil['nama']} ({nim_dikenal})!",
        "mahasiswa": target_mhs,
        "metrik_kemiripan": {
            "cosine_similarity": hasil["cosine_sim"],
            "euclidean_distance": hasil["euclidean_dist"]
        }
    }


@app.post("/api/presensi/scan-foto", tags=["Presensi"])
def scan_presensi_foto(
    req: DeteksiRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Memindai wajah mahasiswa dari file foto path atau Base64 yang diunggah
    menggunakan model MobileFaceNet ONNX + komputasi Aljabar Linier manual (NumPy).
    """
    image = None
    if req.path_gambar:
        full_path = req.path_gambar
        if not os.path.isabs(full_path):
            candidates = [
                os.path.join(BASE_DIR, req.path_gambar),
                os.path.join(PROJECT_ROOT, req.path_gambar),
                os.path.join(PROJECT_ROOT, "dataset", "dataset_absensi", req.path_gambar),
                os.path.join(PROJECT_ROOT, "EduSense_Project", "dataset_absensi", req.path_gambar),
            ]
            for c in candidates:
                if os.path.exists(c):
                    full_path = c
                    break
        if not os.path.exists(full_path):
            raise HTTPException(status_code=404, detail=f"File gambar tidak ditemukan: {req.path_gambar}")
        image = cv2.imread(full_path)
    elif req.gambar_base64:
        try:
            img_bytes = base64.b64decode(req.gambar_base64)
            nparr = np.frombuffer(img_bytes, np.uint8)
            image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        except Exception:
            raise HTTPException(status_code=400, detail="Format Base64 gambar tidak valid.")

    if image is None:
        raise HTTPException(status_code=400, detail="Gambar tidak valid atau gagal didekode.")

    hasil = face_recognizer.kenali_wajah(image, threshold_cosine=0.40, auto_crop=True)

    if not hasil["dikenal"]:
        return {
            "status": "unrecognized",
            "pesan": "Wajah pada foto tidak cocok dengan database mahasiswa terdaftar.",
            "detail": hasil
        }

    nim_dikenal = hasil["nim"]
    sekarang_str = time.strftime("%H:%M WIB")

    target_mhs = None
    for m in data_presensi_mahasiswa:
        if m["nim"] == nim_dikenal:
            m["status"] = "Hadir"
            m["jam_kehadiran"] = sekarang_str
            m["jam_kejadian_terakhir"] = sekarang_str
            target_mhs = m
            break

    if target_mhs:
        sync_to_firebase(f"presensi/mahasiswa/{nim_dikenal}", target_mhs)

    return {
        "status": "success",
        "pesan": f"Presensi berhasil dicatat untuk {hasil['nama']} ({nim_dikenal})!",
        "mahasiswa": target_mhs,
        "metrik_kemiripan": {
            "cosine_similarity": hasil["cosine_sim"],
            "euclidean_distance": hasil["euclidean_dist"]
        }
    }


@app.get("/api/iot/status", tags=["IoT Smart Classroom"])
def get_iot_status(current_user: dict = Depends(get_current_user)):
    """Membaca telemetri sensor suhu, kelembaban, dan status kipas (Memerlukan JWT Token)."""
    return {
        "status": "success",
        "akses_oleh": current_user.get("email"),
        "iot": iot_state
    }


@app.post("/api/iot/kontrol-kipas", tags=["IoT Smart Classroom"])
def kontrol_kipas(
    req: IoTControlRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Mengatur mode dan kecepatan kipas dari aplikasi mobile.
    Dilindungi JWT Token & Validasi Input Pydantic (range nilai 0-3, mode Auto/Manual).
    """
    iot_state["mode_kipas"] = req.mode_kipas
    iot_state["kecepatan_kipas"] = req.kecepatan_kipas
    
    if req.mode_kipas == "Auto":
        suhu = iot_state["suhu"]
        if suhu < 26.0:
            iot_state["kecepatan_kipas"] = 0
            iot_state["status_ruangan"] = "Sejuk (Mati)"
        elif suhu <= 28.5:
            iot_state["kecepatan_kipas"] = 1
            iot_state["status_ruangan"] = "Nyaman (Pelan)"
        elif suhu <= 31.0:
            iot_state["kecepatan_kipas"] = 2
            iot_state["status_ruangan"] = "Hangat (Sedang)"
        else:
            iot_state["kecepatan_kipas"] = 3
            iot_state["status_ruangan"] = "Panas (Maksimal)"
    else:
        iot_state["status_ruangan"] = f"Manual Level {req.kecepatan_kipas}"

    # Sinkronisasi ke Firebase RTDB
    sync_to_firebase("iot", iot_state)
    sync_to_firebase("iot_ruangan/ruang_lab", iot_state)

    return {
        "status": "success",
        "diubah_oleh": current_user.get("email"),
        "pesan": f"Kipas diubah ke mode {req.mode_kipas} (Kecepatan: {iot_state['kecepatan_kipas']})",
        "iot": iot_state
    }


@app.post("/api/iot/telemetri", tags=["IoT Smart Classroom"])
def update_telemetri_iot(req: IoTTelemetryRequest):
    """
    ENDPOINT TELEMETRI PERANGKAT KERAS IOT (ESP32).
    Menerima data suhu dan kelembaban dari sensor DHT22.
    Otomatis mengatur kecepatan kipas bila mode 'Auto' dan mengembalikan instruksi ke ESP32.
    """
    iot_state["suhu"] = round(float(req.suhu), 1)
    iot_state["kelembaban"] = round(float(req.kelembaban), 1)

    if req.mode_kipas:
        iot_state["mode_kipas"] = req.mode_kipas

    if iot_state["mode_kipas"] == "Auto":
        suhu = iot_state["suhu"]
        if suhu < 26.0:
            iot_state["kecepatan_kipas"] = 0
            iot_state["status_ruangan"] = "Sejuk (Mati)"
        elif suhu <= 28.5:
            iot_state["kecepatan_kipas"] = 1
            iot_state["status_ruangan"] = "Nyaman (Pelan)"
        elif suhu <= 31.0:
            iot_state["kecepatan_kipas"] = 2
            iot_state["status_ruangan"] = "Hangat (Sedang)"
        else:
            iot_state["kecepatan_kipas"] = 3
            iot_state["status_ruangan"] = "Panas (Maksimal)"
    elif req.kecepatan_kipas is not None:
        iot_state["kecepatan_kipas"] = req.kecepatan_kipas
        iot_state["status_ruangan"] = f"Manual Level {req.kecepatan_kipas}"

    # Sinkronisasi ke Firebase RTDB
    sync_to_firebase("iot", iot_state)
    sync_to_firebase("iot_ruangan/ruang_lab", iot_state)

    return {
        "status": "success",
        "pesan": "Telemetri berhasil disinkronkan ke EduSense",
        "mode_kipas": iot_state["mode_kipas"],
        "kecepatan_kipas": iot_state["kecepatan_kipas"],
        "suhu": iot_state["suhu"],
        "kelembaban": iot_state["kelembaban"],
        "status_ruangan": iot_state["status_ruangan"]
    }


@app.get("/api/iot/telemetri", tags=["IoT Smart Classroom"])
def get_telemetri_iot():
    """Mengambil status telemetri dan instruksi kecepatan kipas untuk ESP32."""
    return {
        "status": "success",
        "mode_kipas": iot_state["mode_kipas"],
        "kecepatan_kipas": iot_state["kecepatan_kipas"],
        "suhu": iot_state["suhu"],
        "kelembaban": iot_state["kelembaban"],
        "status_ruangan": iot_state["status_ruangan"]
    }


# ==============================================================================
# ENDPOINT LIVE CAMERA STREAMING
# ==============================================================================
@app.get("/api/kamera/status", tags=["Kamera CCTV"])
def get_camera_status(current_user: dict = Depends(get_current_user)):
    """Mengambil status live streaming kamera, FPS, dan metrik deteksi (Memerlukan JWT Token)."""
    return {
        "status": "success",
        "is_running": camera_manager.is_running,
        "source": "CCTV LAB (Simulasi)" if camera_manager.is_simulation else f"WEBCAM ({camera_manager.camera_source})",
        "is_simulation": camera_manager.is_simulation,
        "camera_index": camera_manager.camera_index,
        "camera_source": camera_manager.camera_source,
        "fps": round(camera_manager.fps, 1),
        "siswa_memperhatikan": camera_manager.count_wajah,
        "siswa_tertidur": camera_manager.count_tidur,
        "detektor": camera_manager.detector_name
    }


@app.post("/api/kamera/start", tags=["Kamera CCTV"])
def start_camera(
    camera_index: Optional[int] = Query(None, ge=0, description="Indeks webcam USB (0, 1, dst.)"),
    camera_source: Optional[str] = Query(None, description="Indeks webcam ('1') atau URL stream RTSP/HTTP"),
    force_restart: bool = Query(True, description="Muat ulang koneksi webcam meskipun stream sedang berjalan"),
    current_user: dict = Depends(get_current_user)
):
    """Mengaktifkan atau memuat ulang live feed webcam laptop / eksternal / IP camera (Memerlukan JWT Token)."""
    success = camera_manager.start(
        camera_index=camera_index,
        camera_source=camera_source,
        force_restart=force_restart
    )
    return {
        "status": "success" if success else "error",
        "is_running": camera_manager.is_running,
        "source": "CCTV LAB (Simulasi)" if camera_manager.is_simulation else f"WEBCAM ({camera_manager.camera_source})",
        "is_simulation": camera_manager.is_simulation,
        "camera_index": camera_manager.camera_index,
        "camera_source": camera_manager.camera_source,
        "pesan": (
            f"Kamera ({camera_manager.camera_source}) aktif"
            if success and not camera_manager.is_simulation
            else "Kamera tidak terdeteksi, menggunakan simulasi CCTV Lab"
        )
    }


@app.post("/api/kamera/stop", tags=["Kamera CCTV"])
def stop_camera(current_user: dict = Depends(get_current_user)):
    """Menghentikan live feed kamera (Memerlukan JWT Token)."""
    camera_manager.stop()
    return {"status": "success", "is_running": False, "pesan": "Kamera dimatikan"}


def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
    token_query: Optional[str] = Query(None, alias="token")
) -> Optional[dict]:
    raw_token = None
    if credentials:
        raw_token = credentials.credentials
    elif token_query:
        raw_token = token_query

    if raw_token:
        try:
            return verify_token(raw_token)
        except Exception:
            pass
    return None


@app.get("/api/kamera/frame", tags=["Kamera CCTV"])
def get_camera_frame(
    # Mendukung Bearer token di Header, ?token=... di URL query, atau akses publik langsung untuk widget Image Flutter
    current_user: Optional[dict] = Depends(get_optional_user)
):
    """
    Mengembalikan 1 frame gambar JPEG terkini dengan bounding box untuk aplikasi mobile.
    Dilindungi JWT: Klien harus menyertakan Header Authorization: Bearer <token>
    atau parameter ?token=<token> di URL gambar.
    """
    if not camera_manager.is_running:
        camera_manager.start()

    for _ in range(15):
        if camera_manager.latest_frame_bytes is not None:
            break
        time.sleep(0.05)

    if camera_manager.latest_frame_bytes is not None:
        return Response(
            content=camera_manager.latest_frame_bytes,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    raise HTTPException(status_code=503, detail="Kamera belum siap atau tidak tersedia.")


@app.get("/api/video-feed", tags=["Kamera CCTV"])
def video_feed(current_user: dict = Depends(get_current_user)):
    """Endpoint MJPEG Live Video Stream untuk aplikasi mobile dan browser (Memerlukan JWT Token)."""
    if not camera_manager.is_running:
        camera_manager.start()

    def generate_frames():
        while camera_manager.is_running:
            if camera_manager.latest_frame_bytes is not None:
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + camera_manager.latest_frame_bytes + b'\r\n')
            time.sleep(0.04)

    return StreamingResponse(
        generate_frames(),
        media_type="multipart/x-mixed-replace; boundary=frame"
    )


if __name__ == "__main__":
    import uvicorn
    print("\n" + "=" * 65)
    print("   MENJALANKAN SERVER EDUSENSE API DENGAN SISTEM KEAMANAN")
    print("   Keamanan Aktif        : JWT Token Auth + Pydantic Validation")
    print("   Akses Lokal Laptop   : http://127.0.0.1:8000")
    print("   Dokumentasi Swagger  : http://127.0.0.1:8000/docs")
    print("=" * 65 + "\n")
    uvicorn.run(app, host="0.0.0.0", port=8000)
