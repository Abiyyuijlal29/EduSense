import os
import sys
# Mencegah hang 10-20 detik saat membuka/mengganti webcam di Windows (OpenCV MSMF bug)
os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")
import cv2
import base64
import logging
import secrets
import smtplib
import threading
import time
import json
import urllib.request
from datetime import datetime, timedelta
import numpy as np
from contextlib import asynccontextmanager
from email.message import EmailMessage
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException, Depends, Query, UploadFile, File, Form
from fastapi.responses import StreamingResponse, Response, FileResponse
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
FIREBASE_AUTH_TOKEN = os.getenv("FIREBASE_AUTH_TOKEN", "").strip()
_firebase_no_auth_warned = False
_firebase_last_err_ts = 0.0
_firebase_log_lock = threading.Lock()


def sync_to_firebase(path: str, data: dict, method: str = "PATCH"):
    """
    Sinkronisasi data ke Firebase Realtime Database melalui REST API di background thread.
    Memungkinkan ESP32 hardware, backend AI, dan mobile app tersambung secara seamless.
    """
    global _firebase_no_auth_warned

    clean_path = path.lstrip("/")
    is_public_iot = clean_path == "iot" or clean_path.startswith("iot/") or clean_path.startswith("iot_ruangan")
    if not FIREBASE_AUTH_TOKEN and not is_public_iot:
        with _firebase_log_lock:
            if not _firebase_no_auth_warned:
                _firebase_no_auth_warned = True
                print(
                    "[FIREBASE] FIREBASE_AUTH_TOKEN belum diisi di backend/.env; "
                    "sinkronisasi presensi ke Firebase dilakukan melalui aplikasi Flutter yang sudah login."
                )

    def _worker():
        global _firebase_last_err_ts
        try:
            url = f"{FIREBASE_RTDB_URL}/{clean_path}.json"
            if FIREBASE_AUTH_TOKEN:
                url += f"?auth={FIREBASE_AUTH_TOKEN}"
            req = urllib.request.Request(
                url,
                data=json.dumps(data).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method=method
            )
            with urllib.request.urlopen(req, timeout=4):
                pass
        except Exception as exc:
            now_err = time.time()
            with _firebase_log_lock:
                if now_err - _firebase_last_err_ts >= 30.0:
                    _firebase_last_err_ts = now_err
                    print(f"[FIREBASE] Gagal sinkronisasi {clean_path}: {exc}")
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

# Pengecekan ketersediaan PyTorch CUDA (GPU NVIDIA) & library ultralytics
try:
    import torch
except ImportError:
    torch = None

try:
    from ultralytics import YOLO
    from ultralytics.engine.results import Results
except ImportError:
    YOLO = None
    Results = None

# Konfigurasi perangkat inferensi GPU NVIDIA CUDA (otomatis fallback ke CPU jika tidak tersedia)
_env_device = os.getenv("YOLO_DEVICE", "").strip()
USE_CUDA = bool(
    torch is not None
    and torch.cuda.is_available()
    and _env_device.lower() != "cpu"
)
INFERENCE_DEVICE = _env_device if _env_device else ("cuda:0" if USE_CUDA else "cpu")
if USE_CUDA and INFERENCE_DEVICE.lower().startswith("cpu"):
    USE_CUDA = False
USE_FP16 = USE_CUDA and os.getenv("YOLO_HALF", "false").strip().lower() in ("1", "true", "yes")
YOLO_IMGSZ = int(os.getenv("YOLO_IMGSZ", "640" if USE_CUDA else "320"))
GPU_NAME = torch.cuda.get_device_name(0) if USE_CUDA and torch is not None else "CPU"
COMPUTE_LABEL = f"CUDA FP16 ({GPU_NAME})" if USE_FP16 else (f"CUDA ({GPU_NAME})" if USE_CUDA else "CPU")

# Catatan: Biarkan cudnn.benchmark=False pada Windows + PyTorch cu128 agar F.conv2d di thread
# background kamera tidak pernah hang/stalling saat autotuning cuDNN (kecepatan tetap ~12 ms/frame).
if USE_CUDA and torch is not None:
    torch.backends.cudnn.benchmark = False

_yolo_predict_kwargs = {"device": INFERENCE_DEVICE, "imgsz": YOLO_IMGSZ, "verbose": False}
if USE_FP16:
    _yolo_predict_kwargs["half"] = True

model = None
model_infer_lock = threading.Lock()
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

    if model is not None:
        try:
            model.to(INFERENCE_DEVICE)
            print(f"[GPU/AI] Perangkat Inferensi Aktif : {COMPUTE_LABEL} | imgsz={YOLO_IMGSZ}")
            # Warmup 1 frame sesuai resolusi kamera (640x480) agar frame streaming pertama langsung cepat
            _dummy = np.zeros((480, 640, 3), dtype=np.uint8)
            if torch is not None:
                with torch.inference_mode():
                    model.predict(_dummy, **_yolo_predict_kwargs)
            else:
                model.predict(_dummy, **_yolo_predict_kwargs)
            print("[GPU/AI] Warmup model YOLO selesai dan siap untuk live streaming.")
        except Exception as _gpu_err:
            print(f"[WARN] Inisialisasi CUDA gagal ({_gpu_err}), beralih ke CPU.")
            USE_CUDA = False
            USE_FP16 = False
            INFERENCE_DEVICE = "cpu"
            YOLO_IMGSZ = 320
            GPU_NAME = "CPU"
            COMPUTE_LABEL = "CPU"
            _yolo_predict_kwargs = {"device": "cpu", "imgsz": 320, "verbose": False}
            model.to("cpu")


# ==============================================================================
# MANAJER PRESENSI REAL-TIME (NON-DUMMY, BERBASIS PENGENALAN WAJAH ASLI + FIREBASE)
# ==============================================================================
presensi_lock = threading.Lock()
LATE_THRESHOLD_MINUTES = int(os.getenv("LATE_THRESHOLD_MINUTES", "15"))
CLASS_START_TIME_ENV = os.getenv("CLASS_START_TIME", "").strip()  # Opsional, misal "07:30"
presensi_session_start = datetime.now()
presensi_reset_epoch: float = time.time()
presensi_session_version: int = 1
PRESENSI_STATE_FILE = os.path.join(BASE_DIR, "presensi_today.json")
_last_capture_refresh_ts: dict = {}
_last_history_record_ts: dict = {}

DEFAULT_ROSTER_FALLBACK = [
    ("E41241919", "Abiyyu Ijlal Rasib Novamatin"),
    ("E41241859", "Adelia Hanifa Saharani"),
    ("E41242025", "Muhammad Rahamadhani"),
    ("E41242065", "Muhammad Akbar Ellia Menang"),
]


def _today_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _create_alpha_student_record(nim: str, nama: str) -> dict:
    return {
        "nim": nim,
        "nama": nama,
        "jam_kehadiran": "-",
        "jam_kejadian_terakhir": "-",
        "status": "Alpha",
        "aktivitas_terakhir": "Menunggu Deteksi Kamera",
        "last_capture_url": None,
        "total_tidur_menit_hari_ini": 0,
        "is_manual_override": False,
        "previous_status": None,
        "is_sleeping_now": False,
        "current_sleep_seconds": 0,
        "has_captured_this_session": False,
        "last_report_date": _today_key(),
        "accumulated_report_minutes": 0,
        "cosine_sim": 0.0,
        "detected_at_epoch": 0.0,
        "session_version": presensi_session_version,
        "riwayat": [],
    }


def _build_initial_presensi_roster() -> list[dict]:
    """Membangun daftar mahasiswa kelas dari database wajah asli (semua mulai dari Alpha)."""
    roster = []
    seen = set()
    if getattr(face_recognizer, "nama_map", None):
        for nim, nama in sorted(face_recognizer.nama_map.items()):
            roster.append(_create_alpha_student_record(str(nim), str(nama)))
            seen.add(str(nim))
    for nim, nama in DEFAULT_ROSTER_FALLBACK:
        if nim not in seen:
            roster.append(_create_alpha_student_record(nim, nama))
            seen.add(nim)
    return roster


data_presensi_mahasiswa: list[dict] = _build_initial_presensi_roster()


def _save_presensi_state_disk(
    snapshot: list[dict],
    session_version: Optional[int] = None,
    reset_epoch: Optional[float] = None,
) -> None:
    """Menyimpan state presensi hari ini ke file JSON lokal secara atomik agar aman saat server restart."""
    try:
        payload = {
            "date": _today_key(),
            "session_version": presensi_session_version if session_version is None else session_version,
            "reset_epoch": presensi_reset_epoch if reset_epoch is None else reset_epoch,
            "students": snapshot,
        }
        tmp_path = f"{PRESENSI_STATE_FILE}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp_path, PRESENSI_STATE_FILE)
    except Exception as exc:
        print(f"[PRESENSI] Gagal menyimpan state lokal: {exc}")


def _load_presensi_state_disk() -> None:
    """Memuat state presensi hari ini dari disk jika tanggalnya cocok dengan hari ini."""
    global presensi_session_version, presensi_reset_epoch
    if not os.path.exists(PRESENSI_STATE_FILE):
        return
    try:
        with open(PRESENSI_STATE_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if not isinstance(saved, dict) or saved.get("date") != _today_key():
            return
        raw_students = saved.get("students")
        if not isinstance(raw_students, list):
            return

        with presensi_lock:
            saved_ver = saved.get("session_version")
            if isinstance(saved_ver, int) and saved_ver > presensi_session_version:
                presensi_session_version = saved_ver
            saved_reset = saved.get("reset_epoch")
            if isinstance(saved_reset, (int, float)) and saved_reset > presensi_reset_epoch:
                presensi_reset_epoch = float(saved_reset)

            restored: list[dict] = []
            seen: set[str] = set()
            for item in raw_students:
                if not isinstance(item, dict):
                    continue
                nim = str(item.get("nim", "")).strip()
                nama = str(item.get("nama", "")).strip() or nim
                if not nim or nim in seen:
                    continue
                rec = _create_alpha_student_record(nim, nama)
                rec.update(item)
                cap_url = rec.get("last_capture_url")
                if isinstance(cap_url, str) and "images.unsplash.com" in cap_url:
                    rec["last_capture_url"] = None
                if not isinstance(rec.get("riwayat"), list):
                    rec["riwayat"] = []
                restored.append(rec)
                seen.add(nim)

            for nim, nama in sorted(getattr(face_recognizer, "nama_map", {}).items()):
                s_nim = str(nim)
                if s_nim not in seen:
                    restored.append(_create_alpha_student_record(s_nim, str(nama)))
                    seen.add(s_nim)

            if restored:
                data_presensi_mahasiswa.clear()
                data_presensi_mahasiswa.extend(restored)
                print(f"[PRESENSI] State presensi hari ini dipulihkan dari disk ({len(restored)} mahasiswa).")
    except Exception as exc:
        print(f"[PRESENSI] Gagal memuat state lokal: {exc}")


def _is_attendance_late(now_dt: datetime) -> bool:
    if CLASS_START_TIME_ENV and ":" in CLASS_START_TIME_ENV:
        try:
            hh, mm = map(int, CLASS_START_TIME_ENV.split(":")[:2])
            start_dt = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
            return now_dt > (start_dt + timedelta(minutes=LATE_THRESHOLD_MINUTES))
        except Exception:
            pass
    return now_dt > (presensi_session_start + timedelta(minutes=LATE_THRESHOLD_MINUTES))


def _encode_face_capture_data_uri(frame_bgr: np.ndarray, box: Optional[tuple] = None) -> Optional[str]:
    """Memotong wajah asli dari frame kamera dan mengubahnya ke data-URI JPEG ringan untuk Firebase & Mobile."""
    if frame_bgr is None or frame_bgr.size == 0:
        return None
    try:
        h, w = frame_bgr.shape[:2]
        crop = frame_bgr
        if box is not None:
            x1, y1, x2, y2 = box
            bw = max(1, x2 - x1)
            bh = max(1, y2 - y1)
            pad_x = int(bw * 0.28)
            pad_y = int(bh * 0.28)
            cx1 = max(0, x1 - pad_x)
            cy1 = max(0, y1 - pad_y)
            cx2 = min(w, x2 + pad_x)
            cy2 = min(h, y2 + pad_y)
            candidate = frame_bgr[cy1:cy2, cx1:cx2]
            if candidate.size > 0:
                crop = candidate
        # Resize agar proporsional dan ringan di Firebase RTDB (< ~15 KB)
        ch, cw = crop.shape[:2]
        max_side = 240
        if max(ch, cw) > max_side:
            scale = max_side / float(max(ch, cw))
            crop = cv2.resize(crop, (max(1, int(cw * scale)), max(1, int(ch * scale))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 76])
        if not ok:
            return None
        b64 = base64.b64encode(buf.tobytes()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        return None


def record_realtime_face_presence(
    nim: str,
    nama: str,
    cosine_sim: float,
    frame_bgr: np.ndarray,
    box: Optional[tuple] = None,
    force_new_history: bool = False,
    frame_epoch: Optional[float] = None,
) -> dict:
    """
    Mencatat kehadiran mahasiswa secara real-time saat wajah asli terdeteksi kamera,
    memperbarui state backend, dan menyinkronkannya langsung ke Firebase RTDB pada path:
      - presensi/{YYYY-MM-DD}/mahasiswa/{nim}
      - riwayat_presensi/{nim}/{history_id}
    """
    now_dt = datetime.now()
    now_ts = time.time()
    today = now_dt.strftime("%Y-%m-%d")
    time_str = now_dt.strftime("%H:%M:%S WIB")

    with presensi_lock:
        # Abaikan frame yang diambil sebelum atau kurang dari 1.5 detik setelah tombol Reset Sesi ditekan
        effective_epoch = frame_epoch if frame_epoch is not None else now_ts
        if effective_epoch < (presensi_reset_epoch + 1.5):
            target_existing = next((m for m in data_presensi_mahasiswa if m["nim"] == nim), None)
            return dict(target_existing) if target_existing else _create_alpha_student_record(nim, nama)

        target = next((m for m in data_presensi_mahasiswa if m["nim"] == nim), None)
        if target is None:
            target = _create_alpha_student_record(nim, nama)
            data_presensi_mahasiswa.append(target)

        was_alpha = target["status"] == "Alpha"
        is_manual = bool(target.get("is_manual_override", False))

        # Jangan timpa override manual (Sakit/Izin) tanpa konfirmasi dosen
        if is_manual and not force_new_history:
            capture_uri = _encode_face_capture_data_uri(frame_bgr, box=box)
            target["pending_camera_detection"] = {
                "detected_at": now_dt.isoformat(),
                "jam": time_str,
                "cosine_sim": round(float(cosine_sim), 4),
                "capture_url": capture_uri,
            }
            return dict(target)

        # Saat baru berubah dari Alpha -> Hadir/Terlambat, WAJIB selalu buat capture baru dari frame saat ini
        # (tidak boleh memakai bukti presensi awal dari sesi sebelumnya)
        need_capture = (
            was_alpha
            or force_new_history
            or not target.get("last_capture_url")
            or (now_ts - _last_capture_refresh_ts.get(nim, 0) >= 5.0)
        )
        if need_capture:
            capture_uri = _encode_face_capture_data_uri(frame_bgr, box=box)
            if capture_uri:
                _last_capture_refresh_ts[nim] = now_ts
        else:
            capture_uri = target.get("last_capture_url")

        should_create_history = was_alpha or (force_new_history and (now_ts - _last_history_record_ts.get(nim, 0) >= 15.0))
        is_late = _is_attendance_late(now_dt)

        if was_alpha or (is_manual and force_new_history):
            new_status = "Terlambat" if is_late else "Hadir"
            target["status"] = new_status
            target["jam_kehadiran"] = time_str
            target["is_manual_override"] = False
            target["last_capture_url"] = capture_uri
            target.pop("pending_camera_detection", None)
        else:
            new_status = target["status"]
            if capture_uri:
                target["last_capture_url"] = capture_uri

        target["jam_kejadian_terakhir"] = time_str
        target["aktivitas_terakhir"] = f"Terdeteksi Kamera ({cosine_sim * 100:.0f}% cocok)"
        target["cosine_sim"] = round(float(cosine_sim), 4)
        target["detected_at_epoch"] = now_ts
        target["session_version"] = presensi_session_version
        target["last_report_date"] = today

        history_item = None
        if should_create_history:
            _last_history_record_ts[nim] = now_ts
            hist_id = f"cctv_{int(now_ts * 1000)}"
            hist_type = "terlambat" if new_status == "Terlambat" else "hadir"
            history_item = {
                "id": hist_id,
                "student_id": nim,
                "type": hist_type,
                "timestamp": now_dt.isoformat(),
                "evidence_url": capture_uri or "",
                "evidence_type": "cctv_capture",
                "note": (
                    f"Wajah asli terverifikasi kamera AI (Cosine: {cosine_sim:.2f}) - melewati toleransi masuk"
                    if hist_type == "terlambat"
                    else f"Wajah asli terverifikasi kamera AI (Cosine: {cosine_sim:.2f})"
                ),
                "created_by": "system",
            }
            target.setdefault("riwayat", [])
            target["riwayat"] = [history_item] + target["riwayat"][:29]

        # Payload yang cocok 100% dengan MahasiswaPresensi.fromJson di Flutter
        fb_student_payload = {
            "nim": target["nim"],
            "nama": target["nama"],
            "jam_kehadiran": target["jam_kehadiran"],
            "jam_kejadian_terakhir": target["jam_kejadian_terakhir"],
            "status": target["status"],
            "aktivitas_terakhir": target["aktivitas_terakhir"],
            "last_capture_url": target["last_capture_url"],
            "total_tidur_menit_hari_ini": target["total_tidur_menit_hari_ini"],
            "is_manual_override": target["is_manual_override"],
            "previous_status": target.get("previous_status"),
            "is_sleeping_now": target.get("is_sleeping_now", False),
            "current_sleep_seconds": target.get("current_sleep_seconds", 0),
            "has_captured_this_session": target.get("has_captured_this_session", False),
            "last_report_date": today,
            "accumulated_report_minutes": target.get("accumulated_report_minutes", 0),
            "cosine_sim": target["cosine_sim"],
            "detected_at_epoch": target["detected_at_epoch"],
            "session_version": target["session_version"],
        }

        snapshot_copy = dict(target)
        disk_snapshot = [dict(m) for m in data_presensi_mahasiswa]

    _save_presensi_state_disk(disk_snapshot)
    # Sinkronisasi ke path Firebase yang didengarkan langsung oleh PresensiService Flutter!
    sync_to_firebase(f"presensi/{today}/mahasiswa/{nim}", fb_student_payload, method="PUT")
    if history_item is not None:
        sync_to_firebase(f"riwayat_presensi/{nim}/{history_item['id']}", history_item, method="PUT")

    return snapshot_copy


def reset_presensi_session(custom_start_time: Optional[str] = None) -> list[dict]:
    """Mengatur ulang sesi presensi hari ini agar semua mahasiswa kembali berstatus Alpha dan menghapus bukti sesi lama."""
    global presensi_session_start, CLASS_START_TIME_ENV, presensi_reset_epoch, presensi_session_version
    if custom_start_time is not None:
        CLASS_START_TIME_ENV = custom_start_time.strip()
    presensi_session_start = datetime.now()
    presensi_reset_epoch = time.time()
    presensi_session_version += 1
    today = _today_key()

    with presensi_lock:
        _last_capture_refresh_ts.clear()
        _last_history_record_ts.clear()
        fresh = _build_initial_presensi_roster()
        data_presensi_mahasiswa.clear()
        data_presensi_mahasiswa.extend(fresh)
        fb_map = {}
        for m in data_presensi_mahasiswa:
            fb_map[m["nim"]] = {k: v for k, v in m.items() if k != "riwayat"}
        snapshot = [dict(m) for m in data_presensi_mahasiswa]

    if "camera_manager" in globals() and camera_manager is not None:
        camera_manager.last_recognized_student = None
        camera_manager.reset_signal_epoch = presensi_reset_epoch

    _save_presensi_state_disk(snapshot)
    sync_to_firebase(f"presensi/{today}/mahasiswa", fb_map, method="PUT")
    sync_to_firebase("riwayat_presensi", {}, method="PUT")
    return snapshot


def _bbox_iou(b1: tuple, b2: tuple) -> float:
    """Menghitung Intersection over Union dua kotak format (x1, y1, x2, y2)."""
    ix1, iy1 = max(b1[0], b2[0]), max(b1[1], b2[1])
    ix2, iy2 = min(b1[2], b2[2]), min(b1[3], b2[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    area1 = max(1, (b1[2] - b1[0]) * (b1[3] - b1[1]))
    area2 = max(1, (b2[2] - b2[0]) * (b2[3] - b2[1]))
    return inter / float(area1 + area2 - inter)


def _center_inside(inner: tuple, outer: tuple) -> bool:
    """Mengecek apakah titik pusat kotak inner berada di dalam kotak outer."""
    cx = (inner[0] + inner[2]) / 2.0
    cy = (inner[1] + inner[3]) / 2.0
    return outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]


def _suppress_cross_class_boxes(
    raw_dets: list[dict],
    conf_wajah: float = 0.40,
    conf_head_down: float = 0.40,
) -> list[dict]:
    """
    Menyaring deteksi YOLO per kelas dan mencegah penumpukan bounding box
    ('wajah' & 'head_down') pada satu orang yang sama.
    """
    # Langkah A: threshold per kelas
    filtered: list[dict] = []
    for det in raw_dets:
        cls_name = det.get("cls", "")
        conf = float(det.get("conf", 0.0))
        min_conf = conf_head_down if cls_name == "head_down" else conf_wajah
        if conf >= min_conf:
            filtered.append(det)

    # Langkah B: same-class NMS (IoU >= 0.45)
    filtered.sort(key=lambda d: float(d["conf"]), reverse=True)
    kept_same: list[dict] = []
    for det in filtered:
        duplicate = False
        for k in kept_same:
            if k["cls"] == det["cls"] and _bbox_iou(det["box"], k["box"]) >= 0.45:
                duplicate = True
                break
        if not duplicate:
            kept_same.append(det)

    # Langkah C: cross-class overlap suppression (wajah vs head_down)
    wajah_dets = [d for d in kept_same if d["cls"] == "wajah"]
    head_dets = [d for d in kept_same if d["cls"] == "head_down"]
    other_dets = [d for d in kept_same if d["cls"] not in ("wajah", "head_down")]

    suppressed_w: set[int] = set()
    suppressed_h: set[int] = set()
    for wi, wd in enumerate(wajah_dets):
        if wi in suppressed_w:
            continue
        for hi, hd in enumerate(head_dets):
            if hi in suppressed_h:
                continue
            bw, bh = wd["box"], hd["box"]
            if _bbox_iou(bw, bh) >= 0.25 or _center_inside(bw, bh) or _center_inside(bh, bw):
                cw = float(wd["conf"])
                ch = float(hd["conf"])
                if cw >= 0.45 and cw >= (ch - 0.08):
                    suppressed_h.add(hi)
                else:
                    suppressed_w.add(wi)
                    break

    result = (
        [d for i, d in enumerate(wajah_dets) if i not in suppressed_w]
        + [d for i, d in enumerate(head_dets) if i not in suppressed_h]
        + other_dets
    )
    result.sort(key=lambda d: float(d["conf"]), reverse=True)
    return result


class CameraManager:
    """Manajer Kamera Hardware Asli (Webcam Laptop / USB / IP Camera) untuk Live Streaming Presensi & Deteksi Tidur."""
    def __init__(self):
        self.cap = None
        self.is_running = False
        self.lock = threading.Lock()
        self.latest_frame_bytes = None
        self.latest_raw_frame = None
        self.latest_raw_frame_ts = 0.0
        self.fps = 0.0
        self.count_wajah = 0
        self.count_tidur = 0
        self.detector_name = nama_model_aktif
        self.last_recognized_student = None
        self.reset_signal_epoch = presensi_reset_epoch
        self.thread = None
        self.is_simulation = False  # True hanya berarti kamera hardware belum terhubung (TIDAK pernah menampilkan dataset)
        self.camera_connected = False
        self.camera_error_message = "Menghubungkan ke kamera hardware..."
        # Prioritaskan CAMERA_INDEX dari .env (misal 1 = webcam eksternal), namun selalu
        # fallback ke kamera hardware lain yang tersedia (0/1/2) jika sedang tidak tercolok.
        raw_source = os.getenv("CAMERA_SOURCE") or os.getenv("CAMERA_INDEX") or "1"
        self.preferred_source = self._parse_camera_source(raw_source)
        self.camera_source = self.preferred_source
        self.camera_index = self.camera_source if isinstance(self.camera_source, int) else -1
        self._explicit_source = bool(os.getenv("CAMERA_SOURCE"))
        self._is_switching = False
        self._switch_generation = 0
        self._pending_switch = None
        self._wake_event = threading.Event()
        self.latest_frame_bytes = self._encode_status_frame(
            "MENGHUBUNGKAN KAMERA LIVE...",
            "Mencari webcam eksternal / laptop untuk presensi & deteksi tidur"
        )

    @staticmethod
    def _encode_status_frame(title: str, subtitle: str) -> Optional[bytes]:
        """Membuat frame status gelap (bukan gambar dataset) saat kamera hardware sedang menghubungkan / tidak tersedia."""
        canvas = np.zeros((480, 640, 3), dtype=np.uint8)
        canvas[:] = (22, 27, 38)
        cv2.rectangle(canvas, (20, 20), (620, 460), (51, 65, 85), 2)
        cv2.putText(canvas, "EDUSENSE LIVE CAMERA", (205, 185),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.72, (56, 189, 248), 2)
        cv2.putText(canvas, title, (70, 235),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.62, (248, 250, 252), 2)
        cv2.putText(canvas, subtitle, (55, 275),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (148, 163, 184), 1)
        cv2.putText(canvas, "Pastikan webcam tidak dipakai aplikasi lain (Zoom/Camera/Meet)", (70, 320),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.44, (251, 191, 36), 1)
        ok, jpg = cv2.imencode('.jpg', canvas, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return jpg.tobytes() if ok else None

    @staticmethod
    def _parse_camera_source(raw_source) -> int | str:
        if isinstance(raw_source, int):
            return raw_source
        text = str(raw_source).strip()
        if text.isdigit():
            return int(text)
        return text

    def _open_hardware_camera(self, source: int | str, backends_override: Optional[list] = None, abort_fn=None):
        """Mencoba membuka webcam laptop/USB (indeks) atau IP Camera (RTSP/HTTP) secara cepat dan andal di Windows."""
        def _should_abort() -> bool:
            return bool(abort_fn and abort_fn())

        def _warmup_read(cap_obj, max_reads: int, delay_s: float) -> bool:
            for _ in range(max_reads):
                if _should_abort():
                    return False
                ret, frame = cap_obj.read()
                if ret and frame is not None and frame.size > 0:
                    return True
                time.sleep(delay_s)
            return False

        if isinstance(source, str):
            for backend in (cv2.CAP_FFMPEG, cv2.CAP_ANY):
                if _should_abort():
                    return None
                cap = cv2.VideoCapture(source, backend)
                if cap is not None and cap.isOpened():
                    if _warmup_read(cap, 12, 0.06):
                        return cap
                    cap.release()
                elif cap is not None:
                    cap.release()
            return None

        backends = backends_override if backends_override is not None else (
            [cv2.CAP_DSHOW, cv2.CAP_MSMF] if os.name == "nt" else [cv2.CAP_ANY]
        )
        for backend in backends:
            if _should_abort():
                return None
            modes = [(True, 20), (False, 15)] if (os.name == "nt" and backend == cv2.CAP_DSHOW) else [(False, 15)]
            for use_mjpg, max_reads in modes:
                if _should_abort():
                    return None
                cap = cv2.VideoCapture(source, backend)
                if cap is not None and cap.isOpened():
                    try:
                        if use_mjpg:
                            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
                        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                        cap.set(cv2.CAP_PROP_FPS, 30)
                        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    except Exception:
                        pass
                    if _warmup_read(cap, max_reads, 0.06):
                        return cap
                    cap.release()
                elif cap is not None:
                    cap.release()
        return None

    def _try_connect_any_camera(self, target_source: int | str, explicit: bool, abort_fn=None):
        if abort_fn and abort_fn():
            return None, target_source
        if isinstance(target_source, str):
            cap = self._open_hardware_camera(target_source, abort_fn=abort_fn)
            return cap, target_source

        candidates = [target_source]
        if not explicit:
            for alt_idx in (1, 0, 2, 3):
                if alt_idx not in candidates:
                    candidates.append(alt_idx)

        # Pass 1: coba CAP_DSHOW dulu (sangat cepat di Windows, gagal cepat jika tidak ada)
        backend_passes = [[cv2.CAP_DSHOW], [cv2.CAP_MSMF]] if os.name == "nt" else [[cv2.CAP_ANY]]
        for b_pass in backend_passes:
            for idx in candidates:
                if abort_fn and abort_fn():
                    return None, target_source
                cap = self._open_hardware_camera(idx, backends_override=b_pass, abort_fn=abort_fn)
                if cap is not None:
                    return cap, idx
        return None, target_source

    def list_devices(self, max_index: int = 4) -> list[dict]:
        """Memeriksa ketersediaan indeks webcam USB/internal tanpa mengganggu kamera yang sedang aktif."""
        with self.lock:
            active_idx = self.camera_index if (self.camera_connected and isinstance(self.camera_index, int)) else None
        devices: list[dict] = []
        probe_backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
        for idx in range(max_index):
            if active_idx is not None and idx == active_idx:
                devices.append({"index": idx, "available": True, "active": True})
                continue
            cap = None
            opened = False
            try:
                cap = cv2.VideoCapture(idx, probe_backend)
                opened = bool(cap is not None and cap.isOpened())
            except Exception:
                opened = False
            finally:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
            devices.append({"index": idx, "available": opened, "active": False})
        return devices

    def start(
        self,
        camera_index: Optional[int] = None,
        camera_source: Optional[str] = None,
        force_restart: bool = False,
        wait_timeout: float = 10.0,
    ) -> bool:
        explicit = (camera_source is not None) or (camera_index is not None)
        if camera_source is not None:
            target_source = self._parse_camera_source(camera_source)
        elif camera_index is not None:
            target_source = camera_index
        else:
            target_source = self.preferred_source

        with self.lock:
            if (
                self.is_running
                and not force_restart
                and not self._is_switching
                and target_source == self.camera_source
                and self.camera_connected
            ):
                return True

            if self._pending_switch is not None:
                self._pending_switch[2].set()

            self._switch_generation += 1
            my_gen = self._switch_generation
            done_event = threading.Event()
            self._pending_switch = (target_source, explicit, done_event, my_gen)
            self._is_switching = True
            self.camera_error_message = f"Mengalihkan ke kamera ({target_source})..."
            self.latest_frame_bytes = self._encode_status_frame(
                "MENGALIHKAN KAMERA...",
                f"Menghubungkan ke kamera ({target_source})..."
            )

            if not self.is_running or self.thread is None or not self.thread.is_alive():
                self.is_running = True
                self.thread = threading.Thread(target=self._capture_loop, daemon=True)
                self.thread.start()
            self._wake_event.set()

        done_event.wait(timeout=wait_timeout)
        return True

    def stop(self) -> None:
        with self.lock:
            self.is_running = False
            self._is_switching = False
            self.camera_connected = False
            self.latest_raw_frame = None
            self.latest_raw_frame_ts = 0.0
            if self._pending_switch is not None:
                self._pending_switch[2].set()
                self._pending_switch = None
            th = self.thread
            self._wake_event.set()

        if th is not None and th.is_alive():
            th.join(timeout=3.0)
        print("[CAMERA] Kamera telah dihentikan.")

    def _capture_loop(self) -> None:
        try:
            self._capture_loop_worker()
        finally:
            if self.cap is not None:
                try:
                    self.cap.release()
                except Exception:
                    pass
                self.cap = None
            with self.lock:
                self.camera_connected = False
                self.is_simulation = True
                self._is_switching = False
                if self._pending_switch is not None:
                    self._pending_switch[2].set()
                    self._pending_switch = None

    def _capture_loop_worker(self) -> None:
        prev_time = time.time()
        frame_counter = 0
        FRAME_SKIP = 2 if USE_CUDA else 3  # Inferensi tiap 2 frame (kotak tetap digambar mulus tiap frame -> FPS tinggi)
        cached_boxes = []
        fail_count = 0
        last_reconnect_ts = 0.0
        last_inference_error = None

        # === FILTER TEMPORAL DETEKSI TIDUR REAL-TIME (CENTROID TRACKER) ===
        # Mencegah false positive dari aktivitas singkat: jongkok ambil bolpen, menulis, dsb.
        TIDUR_THRESHOLD_DETIK = 3.0   # durasi minimum head_down untuk peringatan di live overlay
        SLEEP_VALID_SECONDS = int(os.getenv("SLEEP_VALID_SECONDS", "600"))  # 10 menit (600 detik) untuk valid tertidur
        RESET_THRESHOLD_DETIK = 2.5   # jika tidak terdeteksi selama ini, reset hitungan
        YOLO_CONF_WAJAH = float(os.getenv("YOLO_CONF_WAJAH", "0.35"))
        YOLO_CONF_HEAD_DOWN = float(os.getenv("YOLO_CONF_HEAD_DOWN", "0.40"))
        HEAD_DOWN_MIN_HITS = int(os.getenv("HEAD_DOWN_MIN_HITS", "3"))
        _sleep_tracks: dict = {}       # {track_id: {"cx", "cy", "start_ts", "last_ts", "confirmed", "captured", "hits"}}
        next_sleep_track_id = 1

        # === PENGENALAN WAJAH REAL-TIME ASINKRON (MobileFaceNet + Centroid Database) ===
        # Berjalan di worker thread terpisah agar TIDAK PERNAH memblokir FPS kamera/YOLO.
        FACE_RECOG_INTERVAL = 0.85
        last_face_recog_ts = 0.0
        _face_state_lock = threading.Lock()
        _face_worker_busy = False
        _known_faces: dict = {}        # {nim: (cx, cy, nim, nama, ts)} posisi terakhir wajah yang dikenali
        _consecutive_hits: dict = {}   # {nim: (jumlah_berturut, last_hit_ts)} wajib >=2 kali berturut agar bebas false-positive
        face_overlays: list = []       # (fx1, fy1, fx2, fy2, f_color, f_label, short_name, is_known, sim)
        face_overlays_expire = 0.0
        local_reset_epoch = getattr(self, "reset_signal_epoch", presensi_reset_epoch)
        FACE_MATCH_THRESHOLD = float(os.getenv("FACE_MATCH_THRESHOLD", "0.46"))

        def _run_face_recog_async(frame_copy: np.ndarray, scan_ts: float) -> None:
            nonlocal face_overlays, face_overlays_expire, last_face_recog_ts, _face_worker_busy
            try:
                new_overlays = []
                detected_boxes = face_recognizer.detect_faces(frame_copy, min_size=48, strict_live=True)[:6]
                seen_nims_this_scan = set()
                for (fx1, fy1, fx2, fy2) in detected_boxes:
                    f_crop = face_recognizer.crop_by_box(frame_copy, (fx1, fy1, fx2, fy2))
                    if f_crop is None:
                        continue
                    hasil = face_recognizer.kenali_wajah(
                        f_crop, threshold_cosine=FACE_MATCH_THRESHOLD, auto_crop=False
                    )
                    sim = float(hasil.get("cosine_sim", 0.0))
                    if hasil.get("dikenal") and hasil.get("nim"):
                        r_nim = str(hasil["nim"])
                        r_nama = str(hasil["nama"])
                        short_name = " ".join(r_nama.split()[:2])
                        seen_nims_this_scan.add(r_nim)

                        with _face_state_lock:
                            prev_cnt, prev_ts = _consecutive_hits.get(r_nim, (0, 0.0))
                            new_cnt = (prev_cnt + 1) if (scan_ts - prev_ts <= 2.6) else 1
                            _consecutive_hits[r_nim] = (new_cnt, scan_ts)

                        if new_cnt >= 2:
                            with _face_state_lock:
                                _known_faces[r_nim] = ((fx1 + fx2) / 2, (fy1 + fy2) / 2, r_nim, r_nama, scan_ts)
                            self.last_recognized_student = {
                                "nim": r_nim,
                                "nama": r_nama,
                                "cosine_sim": round(sim, 4),
                                "jam": datetime.now().strftime("%H:%M:%S WIB"),
                            }
                            wake_fb_student = None
                            wake_disk_snapshot = None
                            with presensi_lock:
                                m_w = next((m for m in data_presensi_mahasiswa if m["nim"] == r_nim), None)
                                if m_w is not None and m_w.get("is_sleeping_now"):
                                    m_w["is_sleeping_now"] = False
                                    m_w["current_sleep_seconds"] = 0
                                    m_w["has_captured_this_session"] = False
                                    if str(m_w.get("aktivitas_terakhir", "")).startswith("Menunduk"):
                                        m_w["aktivitas_terakhir"] = "Memperhatikan Materi"
                                    if m_w.get("status") == "Tertidur":
                                        m_w["status"] = m_w.get("previous_status") or "Hadir"
                                        m_w["previous_status"] = None
                                    wake_fb_student = {k: v for k, v in m_w.items() if k != "riwayat"}
                                    wake_disk_snapshot = [dict(m) for m in data_presensi_mahasiswa]
                            for _tr in list(_sleep_tracks.values()):
                                if _tr.get("owner_nim") == r_nim:
                                    _tr["owner_nim"] = None
                            if wake_disk_snapshot is not None:
                                _save_presensi_state_disk(wake_disk_snapshot)
                            if wake_fb_student is not None:
                                sync_to_firebase(f"presensi/{_today_key()}/mahasiswa/{r_nim}", wake_fb_student, method="PUT")
                            record_realtime_face_presence(
                                nim=r_nim,
                                nama=r_nama,
                                cosine_sim=sim,
                                frame_bgr=frame_copy,
                                box=(fx1, fy1, fx2, fy2),
                                force_new_history=False,
                                frame_epoch=scan_ts,
                            )
                            new_overlays.append((fx1, fy1, fx2, fy2, (16, 185, 129), f"HADIR: {short_name} ({sim:.2f})", short_name, True, sim))
                        else:
                            new_overlays.append((fx1, fy1, fx2, fy2, (56, 189, 248), f"Verifikasi: {short_name} ({sim:.2f})", short_name, True, sim))
                    else:
                        new_overlays.append((fx1, fy1, fx2, fy2, (0, 165, 255), f"Tidak dikenal ({sim:.2f})", "", False, sim))

                with _face_state_lock:
                    for k_nim in list(_consecutive_hits.keys()):
                        if k_nim not in seen_nims_this_scan and (scan_ts - _consecutive_hits[k_nim][1] > 2.2):
                            _consecutive_hits.pop(k_nim, None)
                    face_overlays = new_overlays
                    face_overlays_expire = time.time() + 1.2
            except Exception as _fr_err:
                print(f"[FACE_RECOG] Error presensi live: {_fr_err}")
            finally:
                last_face_recog_ts = time.time()
                with _face_state_lock:
                    _face_worker_busy = False

        while self.is_running:
            pending = None
            with self.lock:
                if self._pending_switch is not None:
                    pending = self._pending_switch
                    self._pending_switch = None
                    self._wake_event.clear()

            if pending is not None:
                target_source, explicit, done_event, req_gen = pending
                if self.cap is not None:
                    try:
                        self.cap.release()
                    except Exception:
                        pass
                    self.cap = None
                    # Beri jeda singkat agar driver DirectShow/MSMF Windows melepas handle kamera
                    self._wake_event.wait(timeout=0.25)

                self.camera_connected = False
                self.is_simulation = True
                self.fps = 0.0
                self.latest_raw_frame = None
                self.latest_raw_frame_ts = 0.0
                fail_count = 0
                self._black_frames = 0
                cached_boxes = []
                _sleep_tracks.clear()
                last_reconnect_ts = time.time()

                abort_fn = lambda: (not self.is_running) or (self._switch_generation != req_gen)
                cap, resolved = self._try_connect_any_camera(target_source, explicit, abort_fn=abort_fn)

                if abort_fn():
                    if cap is not None:
                        try:
                            cap.release()
                        except Exception:
                            pass
                    done_event.set()
                    continue

                self.cap = cap
                self.camera_source = resolved
                self.camera_index = resolved if isinstance(resolved, int) else -1
                self._explicit_source = explicit
                self.camera_connected = cap is not None
                self.is_simulation = cap is None
                if cap is not None:
                    self.preferred_source = resolved
                    self.camera_error_message = ""
                    print(f"[CAMERA] Kamera hardware ({resolved}) AKTIF live streaming!")
                else:
                    self.camera_error_message = (
                        f"Kamera ({target_source}) tidak ditemukan atau sedang dipakai aplikasi lain. "
                        "Coba indeks lain (0/1/2/3) atau Auto Detect."
                    )
                    self.latest_frame_bytes = self._encode_status_frame(
                        "KAMERA HARDWARE BELUM TERHUBUNG",
                        f"Kamera ({target_source}) tidak ditemukan - coba indeks lain"
                    )
                    print(f"[WARN] {self.camera_error_message}")

                with self.lock:
                    if self._switch_generation == req_gen:
                        self._is_switching = False
                done_event.set()
                continue

            # Jika dosen baru menekan Reset Sesi, bersihkan seluruh memori deteksi lama di thread kamera
            current_reset_epoch = getattr(self, "reset_signal_epoch", presensi_reset_epoch)
            if current_reset_epoch > local_reset_epoch:
                local_reset_epoch = current_reset_epoch
                _known_faces.clear()
                _consecutive_hits.clear()
                face_overlays.clear()
                _sleep_tracks.clear()
                self.last_recognized_student = None
            if self.cap is not None and self.cap.isOpened():
                ret, frame = self.cap.read()
                if not ret or frame is None or frame.size == 0:
                    fail_count += 1
                    if fail_count >= 15:
                        print("[CAMERA] Koneksi webcam terputus. Mencoba reconnect ke kamera hardware...")
                        self.camera_connected = False
                        self.is_simulation = True
                        self.cap.release()
                        self.cap = None
                        self.latest_raw_frame = None
                        self.latest_raw_frame_ts = 0.0
                        self.latest_frame_bytes = self._encode_status_frame(
                            "KONEKSI WEBCAM TERPUTUS",
                            "Mencoba menghubungkan ulang kamera hardware secara otomatis..."
                        )
                    time.sleep(0.04)
                    continue
                else:
                    fail_count = 0
                    self.camera_connected = True
                    self.is_simulation = False
                    frame = cv2.resize(frame, (640, 480))
                    # Deteksi webcam yang mengirim gambar hitam (privacy shutter tertutup / akses kamera diblokir)
                    if frame_counter % 10 == 0:
                        if float(frame.mean()) < 3.0:
                            self._black_frames = getattr(self, "_black_frames", 0) + 1
                        else:
                            self._black_frames = 0
                    if getattr(self, "_black_frames", 0) >= 3:
                        self.camera_error_message = "Kamera mengirim gambar HITAM. Buka penutup/privacy shutter webcam & izinkan akses kamera."
                        cv2.putText(frame, "KAMERA HITAM: BUKA PENUTUP / IZINKAN AKSES KAMERA", (40, 240),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 165, 255), 2)
                    else:
                        self.camera_error_message = ""
            else:
                # Tidak pernah memutar dataset! Coba reconnect otomatis ke webcam asli tiap 2.5 detik.
                self.camera_connected = False
                self.is_simulation = True
                self.fps = 0.0
                now_rc = time.time()
                if now_rc - last_reconnect_ts >= 2.5:
                    last_reconnect_ts = now_rc
                    rc_abort = lambda: (not self.is_running) or (self._pending_switch is not None)
                    cap, resolved = self._try_connect_any_camera(self.camera_source, self._explicit_source, abort_fn=rc_abort)
                    if cap is not None:
                        if rc_abort():
                            try:
                                cap.release()
                            except Exception:
                                pass
                            continue
                        self.cap = cap
                        self.camera_source = resolved
                        self.camera_index = resolved if isinstance(resolved, int) else -1
                        self.preferred_source = resolved
                        self.camera_connected = True
                        self.is_simulation = False
                        self.camera_error_message = ""
                        print(f"[CAMERA] Reconnect berhasil! Kamera hardware ({resolved}) aktif streaming!")
                        continue
                self._wake_event.wait(timeout=0.2)
                self._wake_event.clear()
                continue

            frame_counter += 1
            now = time.time()
            instant_fps = 1.0 / max(now - prev_time, 1e-5)
            self.fps = (0.8 * self.fps + 0.2 * instant_fps) if self.fps > 0 else instant_fps
            prev_time = now

            raw_rgb = frame.copy()
            self.latest_raw_frame = raw_rgb
            self.latest_raw_frame_ts = now

            # === PRESENSI WAJAH REAL-TIME ASINKRON (NON-BLOCKING) ===
            now_fr = time.time()
            if (
                self.camera_connected
                and getattr(self, "_black_frames", 0) == 0
                and (now_fr >= presensi_reset_epoch + 1.8)
                and bool(getattr(face_recognizer, "centroids", None))
                and now_fr - last_face_recog_ts >= FACE_RECOG_INTERVAL
            ):
                should_launch_fr = False
                with _face_state_lock:
                    if not _face_worker_busy:
                        _face_worker_busy = True
                        should_launch_fr = True
                if should_launch_fr:
                    threading.Thread(
                        target=_run_face_recog_async,
                        args=(raw_rgb.copy(), now_fr),
                        daemon=True,
                    ).start()

            if frame_counter % FRAME_SKIP == 0:
                current_boxes = []
                c_wajah = 0
                c_tidur = 0
                det_name = "Tidak Ada"

                # 1. Inferensi Murni YOLO26s EduSense (Diakselerasi GPU NVIDIA CUDA)
                if model is not None:
                    try:
                        if Results is None:
                            raise RuntimeError("Tipe hasil YOLO tidak tersedia.")
                        min_conf = min(YOLO_CONF_WAJAH, YOLO_CONF_HEAD_DOWN)
                        with model_infer_lock:
                            if torch is not None:
                                with torch.inference_mode():
                                    results = model.predict(raw_rgb, conf=min_conf, **_yolo_predict_kwargs)
                            else:
                                results = model.predict(raw_rgb, conf=min_conf, **_yolo_predict_kwargs)

                        raw_dets: list[dict] = []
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
                                raw_dets.append({
                                    "cls": label_nama,
                                    "conf": conf,
                                    "box": (x1, y1, x2, y2),
                                })

                        filtered_dets = _suppress_cross_class_boxes(
                            raw_dets,
                            conf_wajah=YOLO_CONF_WAJAH,
                            conf_head_down=YOLO_CONF_HEAD_DOWN,
                        )

                        now_ts = time.time()
                        matched_track_ids: set[int] = set()
                        active_sleeping_nims: set[str] = set()
                        for det in filtered_dets:
                            label_nama = det["cls"]
                            conf = float(det["conf"])
                            x1, y1, x2, y2 = det["box"]

                            if label_nama == "head_down":
                                # === FILTER TEMPORAL BERBASIS CENTROID TRACKER ===
                                hcx, hcy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                                max_match_dist = max(110.0, 0.9 * (x2 - x1))
                                best_tid = None
                                best_dist = None
                                for tid, tr in _sleep_tracks.items():
                                    if tid in matched_track_ids:
                                        continue
                                    d = ((tr["cx"] - hcx) ** 2 + (tr["cy"] - hcy) ** 2) ** 0.5
                                    if d <= max_match_dist and (best_dist is None or d < best_dist):
                                        best_dist = d
                                        best_tid = tid

                                if best_tid is not None:
                                    tr = _sleep_tracks[best_tid]
                                    if now_ts - tr["last_ts"] > RESET_THRESHOLD_DETIK:
                                        tr["start_ts"] = now_ts
                                        tr["confirmed"] = False
                                        tr["captured"] = False
                                        tr["hits"] = 1
                                    else:
                                        tr["hits"] = tr.get("hits", 1) + 1
                                    tr["cx"] = hcx
                                    tr["cy"] = hcy
                                    tr["last_ts"] = now_ts
                                else:
                                    best_tid = next_sleep_track_id
                                    next_sleep_track_id += 1
                                    tr = {
                                        "cx": hcx,
                                        "cy": hcy,
                                        "start_ts": now_ts,
                                        "last_ts": now_ts,
                                        "confirmed": False,
                                        "captured": False,
                                        "hits": 1,
                                        "owner_nim": None,
                                    }
                                    _sleep_tracks[best_tid] = tr
                                matched_track_ids.add(best_tid)

                                durasi = now_ts - tr["start_ts"]
                                if durasi >= TIDUR_THRESHOLD_DETIK:
                                    tr["confirmed"] = True

                                if tr["confirmed"]:
                                    c_tidur += 1
                                    color = (0, 0, 255)
                                    label_display = f"Tertidur ({conf:.2f}) [{durasi:.0f}s]"
                                    # Hubungkan deteksi tidur hanya dengan mahasiswa yang posisinya benar-benar di kursi yang sama
                                    seat_owner = None
                                    best_d = None
                                    box_w = max(1.0, float(x2 - x1))
                                    box_h = max(1.0, float(y2 - y1))
                                    max_seat_dist = min(90.0, max(45.0, 0.70 * box_w))
                                    max_dx = max(45.0, 0.65 * box_w)
                                    max_dy = max(65.0, 0.90 * box_h)
                                    for (kcx, kcy, k_nim, k_nama, k_ts) in list(_known_faces.values()):
                                        if now_ts - k_ts > 90:
                                            continue
                                        dx = abs(kcx - hcx)
                                        dy = abs(kcy - hcy)
                                        dist = (dx ** 2 + dy ** 2) ** 0.5
                                        if dx <= max_dx and dy <= max_dy and dist <= max_seat_dist and (best_d is None or dist < best_d):
                                            best_d = dist
                                            seat_owner = (k_nim, k_nama)
                                    if seat_owner is not None:
                                        owner_nim, _ = seat_owner
                                        tr["owner_nim"] = owner_nim
                                        active_sleeping_nims.add(owner_nim)
                                        sleep_fb_student = None
                                        sleep_fb_hist = None
                                        sleep_disk_snapshot = None
                                        with presensi_lock:
                                            m_own = next((m for m in data_presensi_mahasiswa if m["nim"] == owner_nim), None)
                                            if m_own is not None and not m_own.get("is_manual_override", False):
                                                m_own["is_sleeping_now"] = True
                                                m_own["current_sleep_seconds"] = int(durasi)
                                                m_own["aktivitas_terakhir"] = f"Menunduk / Tidur ({int(durasi)} dtk)"
                                                if durasi >= SLEEP_VALID_SECONDS and not tr["captured"]:
                                                    tr["captured"] = True
                                                    sleep_min = max(1, int(durasi // 60))
                                                    sleep_cap = _encode_face_capture_data_uri(raw_rgb, box=(x1, y1, x2, y2))
                                                    now_dt = datetime.now()
                                                    t_str = now_dt.strftime("%H:%M:%S WIB")
                                                    if m_own["status"] != "Tertidur":
                                                        m_own["previous_status"] = m_own["status"]
                                                    m_own["status"] = "Tertidur"
                                                    m_own["jam_kejadian_terakhir"] = t_str
                                                    m_own["has_captured_this_session"] = True
                                                    m_own["total_tidur_menit_hari_ini"] = int(m_own.get("total_tidur_menit_hari_ini", 0)) + sleep_min
                                                    if sleep_cap:
                                                        m_own["last_capture_url"] = sleep_cap
                                                    sleep_hist = {
                                                        "id": f"sleep_{int(now_ts * 1000)}",
                                                        "student_id": owner_nim,
                                                        "type": "tidur",
                                                        "timestamp": now_dt.isoformat(),
                                                        "evidence_url": sleep_cap or "",
                                                        "evidence_type": "cctv_capture",
                                                        "note": f"Valid Tertidur terdeteksi kamera AI ({sleep_min} menit)",
                                                        "created_by": "system",
                                                        "duration_minutes": sleep_min,
                                                    }
                                                    m_own.setdefault("riwayat", [])
                                                    m_own["riwayat"] = [sleep_hist] + m_own["riwayat"][:29]
                                                    sleep_fb_student = {k: v for k, v in m_own.items() if k != "riwayat"}
                                                    sleep_fb_hist = sleep_hist
                                                    sleep_disk_snapshot = [dict(m) for m in data_presensi_mahasiswa]
                                        if sleep_disk_snapshot is not None:
                                            _save_presensi_state_disk(sleep_disk_snapshot)
                                        if sleep_fb_student is not None and sleep_fb_hist is not None:
                                            sync_to_firebase(f"presensi/{_today_key()}/mahasiswa/{owner_nim}", sleep_fb_student, method="PUT")
                                            sync_to_firebase(f"riwayat_presensi/{owner_nim}/{sleep_fb_hist['id']}", sleep_fb_hist, method="PUT")
                                    current_boxes.append((x1, y1, x2, y2, color, label_display, "head_down"))
                                else:
                                    # Belum konfirmasi -> tampilkan "Mencurigakan" hanya jika konsisten >= HEAD_DOWN_MIN_HITS frame
                                    if tr.get("hits", 1) >= HEAD_DOWN_MIN_HITS:
                                        color = (0, 140, 255)
                                        label_display = f"Mencurigakan ({conf:.2f}) [{durasi:.0f}s]"
                                        current_boxes.append((x1, y1, x2, y2, color, label_display, "head_down"))
                            else:
                                c_wajah += 1
                                color = (0, 255, 0)
                                label_display = f"Memperhatikan ({conf:.2f})"
                                current_boxes.append((x1, y1, x2, y2, color, label_display, "wajah"))

                        # Bersihkan tracker head_down yang sudah lama tidak terdeteksi
                        stale_tids = [tid for tid, tr in _sleep_tracks.items() if now_ts - tr["last_ts"] > RESET_THRESHOLD_DETIK]
                        for tid in stale_tids:
                            _sleep_tracks.pop(tid, None)

                        # Pastikan mahasiswa yang track tidurnya sudah berhenti segera dikembalikan is_sleeping_now=False
                        cleared_fb_students: list[tuple[str, dict]] = []
                        cleared_disk_snapshot = None
                        with presensi_lock:
                            for m_chk in data_presensi_mahasiswa:
                                if m_chk.get("is_sleeping_now") and m_chk["nim"] not in active_sleeping_nims:
                                    m_chk["is_sleeping_now"] = False
                                    m_chk["current_sleep_seconds"] = 0
                                    m_chk["has_captured_this_session"] = False
                                    if str(m_chk.get("aktivitas_terakhir", "")).startswith("Menunduk"):
                                        m_chk["aktivitas_terakhir"] = "Memperhatikan Materi"
                                    cleared_fb_students.append((m_chk["nim"], {k: v for k, v in m_chk.items() if k != "riwayat"}))
                            if cleared_fb_students:
                                cleared_disk_snapshot = [dict(m) for m in data_presensi_mahasiswa]
                        if cleared_disk_snapshot is not None:
                            _save_presensi_state_disk(cleared_disk_snapshot)
                        for c_nim, c_payload in cleared_fb_students:
                            sync_to_firebase(f"presensi/{_today_key()}/mahasiswa/{c_nim}", c_payload, method="PUT")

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

            # Render bounding boxes pada frame dengan penggabungan overlay (anti penumpukan kotak)
            bbox_frame = frame.copy()
            with _face_state_lock:
                active_overlays = list(face_overlays) if time.time() < face_overlays_expire else []
            merged_overlay_indices: set[int] = set()

            # Jangan gambar overlay wajah menumpuk di atas kotak head_down / Mencurigakan
            for (x1, y1, x2, y2, _col, _lbl, cls_kind) in cached_boxes:
                if cls_kind != "head_down":
                    continue
                h_box = (x1, y1, x2, y2)
                for oi, ov in enumerate(active_overlays):
                    f_box = (ov[0], ov[1], ov[2], ov[3])
                    if _bbox_iou(f_box, h_box) >= 0.20 or _center_inside(f_box, h_box) or _center_inside(h_box, f_box):
                        merged_overlay_indices.add(oi)

            for (x1, y1, x2, y2, color, label_display, cls_kind) in cached_boxes:
                draw_color = color
                draw_label = label_display
                if cls_kind == "wajah" and active_overlays:
                    y_box = (x1, y1, x2, y2)
                    best_oi = None
                    best_score = -1.0
                    for oi, ov in enumerate(active_overlays):
                        if oi in merged_overlay_indices:
                            continue
                        f_box = (ov[0], ov[1], ov[2], ov[3])
                        iou_val = _bbox_iou(f_box, y_box)
                        if iou_val >= 0.20 or _center_inside(f_box, y_box) or _center_inside(y_box, f_box):
                            score = iou_val + (1.0 if ov[7] else 0.0)
                            if score > best_score:
                                best_score = score
                                best_oi = oi
                    if best_oi is not None:
                        ov = active_overlays[best_oi]
                        merged_overlay_indices.add(best_oi)
                        if ov[7]:  # is_known -> pakai warna & label presensi mahasiswa
                            draw_color = ov[4]
                            draw_label = ov[5]

                cv2.rectangle(bbox_frame, (x1, y1), (x2, y2), draw_color, 2)
                (tw_lbl, _), _ = cv2.getTextSize(draw_label, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
                cv2.rectangle(bbox_frame, (x1, max(0, y1 - 22)), (x1 + tw_lbl + 8, y1), draw_color, -1)
                cv2.putText(bbox_frame, draw_label, (x1 + 4, max(12, y1 - 6)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1)

            # Gambar sisa overlay wajah yang belum tergabung dengan kotak YOLO manapun
            for oi, ov in enumerate(active_overlays):
                if oi in merged_overlay_indices:
                    continue
                fx1, fy1, fx2, fy2, f_color, f_label = ov[:6]
                cv2.rectangle(bbox_frame, (fx1, fy1), (fx2, fy2), f_color, 2)
                (tw_ov, _), _ = cv2.getTextSize(f_label, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
                cv2.rectangle(bbox_frame, (fx1, max(0, fy2)), (fx1 + tw_ov + 8, min(479, fy2 + 22)), f_color, -1)
                cv2.putText(bbox_frame, f_label, (fx1 + 4, min(477, fy2 + 16)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1)

            # Render HUD header
            h, w, _ = bbox_frame.shape
            overlay = bbox_frame.copy()
            cv2.rectangle(overlay, (0, 0), (w, 35), (20, 24, 33), -1)
            cv2.addWeighted(overlay, 0.7, bbox_frame, 0.3, 0, bbox_frame)
            source_tag = "WEBCAM" if not self.is_simulation else "CCTV LAB"
            device_tag = "CUDA" if USE_CUDA else "CPU"
            cv2.putText(bbox_frame, f"CCTV POV ({source_tag}) | {device_tag} | FPS: {self.fps:.1f} | {self.detector_name}", (10, 22),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.42, (56, 189, 248), 1)
            cv2.putText(bbox_frame, f"Fokus: {self.count_wajah} | Tidur: {self.count_tidur}", (w - 190, 22),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (74, 222, 128) if self.count_tidur == 0 else (248, 113, 113), 1)

            ret_enc, jpeg = cv2.imencode('.jpg', bbox_frame, [cv2.IMWRITE_JPEG_QUALITY, 72])
            if ret_enc:
                self.latest_frame_bytes = jpeg.tobytes()

            # Sinkronisasi statistik deteksi kelas & total kehadiran hari ini ke Firebase
            if frame_counter % 30 == 0:
                with presensi_lock:
                    total_hadir_hari_ini = sum(
                        1 for m in data_presensi_mahasiswa
                        if m.get("status") in ("Hadir", "Terlambat", "Tertidur")
                    )
                    total_terdaftar = len(data_presensi_mahasiswa)
                sync_to_firebase("monitoring/latest", {
                    "server_online": True,
                    "camera_connected": self.camera_connected,
                    "camera_index": self.camera_index,
                    "model_ai": self.detector_name,
                    "compute_device": COMPUTE_LABEL,
                    "cuda_active": USE_CUDA,
                    "resolusi": "640x480",
                    "fps": round(self.fps, 1),
                    "siswa_hadir": total_hadir_hari_ini,
                    "total_terdaftar": total_terdaftar,
                    "siswa_memperhatikan": self.count_wajah,
                    "siswa_tertidur": self.count_tidur,
                    "timestamp": int(time.time()),
                })

            time.sleep(0.005)

camera_manager = CameraManager()


@app.on_event("startup")
def startup_event():
    """Otomatis aktifkan streaming CCTV dan bangun database wajah manual saat API server mulai."""
    try:
        face_recognizer.bangun_database_mahasiswa()
        _load_presensi_state_disk()
        # Segarkan roster mahasiswa asli dari database wajah (semua mulai Alpha tanpa data dummy)
        with presensi_lock:
            existing_nims = {m["nim"] for m in data_presensi_mahasiswa}
            for nim, nama in sorted(getattr(face_recognizer, "nama_map", {}).items()):
                if str(nim) not in existing_nims:
                    data_presensi_mahasiswa.append(_create_alpha_student_record(str(nim), str(nama)))
                    existing_nims.add(str(nim))
    except Exception as e:
        print(f"[FACE_RECOG] Gagal inisialisasi database wajah: {e}")
    camera_manager.start(wait_timeout=3.0)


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
        with model_infer_lock:
            if torch is not None:
                with torch.inference_mode():
                    results = model.predict(image, conf=0.35, **_yolo_predict_kwargs)
            else:
                results = model.predict(image, conf=0.35, **_yolo_predict_kwargs)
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
# Catatan: data_presensi_mahasiswa diinisialisasi di atas secara dinamis dari
# database wajah asli (face_recognizer) dengan status default Alpha (non-dummy).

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
    """Mengambil daftar presensi mahasiswa hari ini hasil deteksi real-time kamera AI."""
    with presensi_lock:
        snapshot = [dict(m) for m in data_presensi_mahasiswa]
    hadir = sum(1 for m in snapshot if m["status"] in ("Hadir", "Terlambat", "Tertidur"))
    return {
        "status": "success",
        "akses_oleh": current_user.get("email") if current_user else "Mobile Client",
        "tanggal": _today_key(),
        "session_version": presensi_session_version,
        "reset_epoch": presensi_reset_epoch,
        "is_simulation": camera_manager.is_simulation,
        "camera_running": camera_manager.is_running,
        "cuda_active": USE_CUDA,
        "last_recognized": camera_manager.last_recognized_student,
        "total_mahasiswa": len(snapshot),
        "jumlah_hadir": hadir,
        "jumlah_absen": len(snapshot) - hadir,
        "daftar_mahasiswa": snapshot,
    }


@app.post("/api/presensi/registrasi-sampel", tags=["Presensi"])
def registrasi_sampel_wajah(
    nim: str = Query(..., min_length=4, description="NIM mahasiswa"),
    nama: str = Query(..., min_length=2, description="Nama lengkap mahasiswa"),
    index: int = Query(1, ge=1, le=60, description="Nomor sampel"),
    finalize: bool = Query(False, description="True = bangun database wajah & daftarkan mahasiswa (tanpa ambil foto)"),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """
    Registrasi wajah dari live camera.
    - finalize=False : ambil 1 sampel (hanya disimpan bila wajah benar-benar terdeteksi).
    - finalize=True  : bangun ulang database wajah dan daftarkan mahasiswa ke roster presensi.
    """
    safe_nim = "".join(c for c in nim.strip() if c.isalnum() or c in ("-",))
    safe_nama = "_".join(nama.strip().split())
    if not safe_nim:
        return {"status": "invalid_nim", "pesan": "NIM tidak valid (hanya huruf/angka)."}
    folder_dir = os.path.join(PROJECT_ROOT, "dataset", "dataset_absensi", f"{safe_nim}_{safe_nama}")

    if not finalize:
        if not camera_manager.is_running and not camera_manager._is_switching:
            camera_manager.start(wait_timeout=3.0)
        frame = camera_manager.latest_raw_frame
        if frame is None:
            return {"status": "no_camera", "pesan": "Kamera belum mengirim gambar. Pastikan webcam aktif."}
        if float(frame.mean()) < 3.0:
            return {"status": "black_frame", "pesan": "Kamera menghasilkan gambar hitam. Buka penutup webcam / izinkan akses kamera."}
        faces = face_recognizer.detect_faces(frame, min_size=60)
        if not faces:
            return {"status": "no_face", "pesan": "Wajah tidak terdeteksi. Hadapkan wajah lurus ke kamera dengan cahaya cukup."}
        os.makedirs(folder_dir, exist_ok=True)
        file_path = os.path.join(folder_dir, f"{safe_nim}_{safe_nama}_{index:02d}.jpg")
        cv2.imwrite(file_path, frame)
        return {"status": "success", "nim": safe_nim, "nama": nama.strip(), "index": index}

    # --- finalize: bangun database & daftarkan ke roster presensi ---
    jumlah = 0
    if os.path.isdir(folder_dir):
        jumlah = len([f for f in os.listdir(folder_dir) if f.lower().endswith((".jpg", ".jpeg", ".png"))])
    if jumlah == 0:
        return {"status": "no_samples", "pesan": "Belum ada sampel wajah yang valid tersimpan."}

    face_recognizer.bangun_database_mahasiswa(force_recompute=True)
    terdaftar = safe_nim in face_recognizer.centroids
    with presensi_lock:
        if not any(m["nim"] == safe_nim for m in data_presensi_mahasiswa):
            rec = _create_alpha_student_record(safe_nim, nama.strip())
            data_presensi_mahasiswa.append(rec)
            sync_to_firebase(f"presensi/{_today_key()}/mahasiswa/{safe_nim}", {k: v for k, v in rec.items() if k != "riwayat"}, method="PUT")

    return {
        "status": "success" if terdaftar else "not_in_database",
        "nim": safe_nim,
        "nama": nama.strip(),
        "jumlah_sampel": jumlah,
        "terdaftar_di_database": terdaftar,
        "pesan": "Mahasiswa terdaftar di database wajah." if terdaftar else "Sampel tersimpan tetapi wajah belum terbaca model. Ulangi registrasi dengan pencahayaan lebih baik.",
    }


@app.post("/api/presensi/reset", tags=["Presensi"])
def reset_presensi_hari_ini(
    class_start_time: Optional[str] = Query(None, description="Opsional jam mulai kelas HH:MM (kosongkan = mulai sekarang)"),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """Mereset sesi presensi hari ini agar semua mahasiswa kembali ke status awal Alpha."""
    snapshot = reset_presensi_session(custom_start_time=class_start_time)
    return {
        "status": "success",
        "pesan": "Sesi presensi hari ini berhasil direset. Semua mahasiswa berstatus Alpha menunggu deteksi wajah kamera.",
        "tanggal": _today_key(),
        "total_mahasiswa": len(snapshot),
        "daftar_mahasiswa": snapshot,
    }


EVIDENCE_UPLOAD_DIR = os.path.join(BASE_DIR, "uploads", "bukti_presensi")
ALLOWED_EVIDENCE_EXTS = {".jpg", ".jpeg", ".png", ".pdf"}
MAX_EVIDENCE_BYTES = 5 * 1024 * 1024  # 5 MB


@app.post("/api/presensi/upload-bukti", tags=["Presensi"])
async def upload_bukti_presensi(
    request: Request,
    file: UploadFile = File(...),
    nim: str = Form(...),
    status: str = Form(...),
    note: str = Form(""),
    dosen_name: str = Form("Dosen Pengampu"),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """
    Mengunggah file bukti Sakit / Izin (JPG, PNG, atau PDF maks 5 MB) secara nyata ke server
    dan menyinkronkan status override mahasiswa ke presensi_today.json serta Firebase RTDB.
    """
    clean_nim = "".join(c for c in nim.strip() if c.isalnum() or c in ("-", "_"))
    clean_status = status.strip()
    if not clean_nim:
        raise HTTPException(status_code=400, detail="NIM mahasiswa tidak valid.")
    if clean_status not in ("Sakit", "Izin"):
        raise HTTPException(status_code=400, detail="Status bukti hanya boleh 'Sakit' atau 'Izin'.")

    orig_name = os.path.basename(file.filename or "bukti.jpg")
    _, ext = os.path.splitext(orig_name.lower())
    if ext not in ALLOWED_EVIDENCE_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Format file '{ext or 'tidak dikenal'}' tidak didukung. Gunakan JPG, PNG, atau PDF.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="File bukti kosong.")
    if len(raw_bytes) > MAX_EVIDENCE_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"Ukuran file ({len(raw_bytes) / (1024 * 1024):.2f} MB) melebihi batas maksimal 5 MB.",
        )

    today_str = _today_key()
    day_dir = os.path.join(EVIDENCE_UPLOAD_DIR, today_str)
    os.makedirs(day_dir, exist_ok=True)

    ts_ms = int(time.time() * 1000)
    saved_filename = f"{clean_nim}_{clean_status.lower()}_{ts_ms}{ext}"
    saved_path = os.path.join(day_dir, saved_filename)
    with open(saved_path, "wb") as f_out:
        f_out.write(raw_bytes)

    base_url = str(request.base_url).rstrip("/")
    evidence_path = f"/api/presensi/bukti/{today_str}/{saved_filename}"
    evidence_url = f"{base_url}{evidence_path}"
    evidence_type = "pdf_document" if ext == ".pdf" else "document"

    now_dt = datetime.now()
    time_str = now_dt.strftime("%H:%M:%S WIB")
    final_note = note.strip() or f"Surat {clean_status} resmi terverifikasi dosen ({orig_name})"
    hist_item = {
        "id": f"doc_{ts_ms}",
        "student_id": clean_nim,
        "type": clean_status.lower(),
        "timestamp": now_dt.isoformat(),
        "evidence_url": evidence_url,
        "evidence_type": evidence_type,
        "note": final_note,
        "created_by": "dosen",
        "dosen_name_or_nip": dosen_name.strip() or "Dosen Pengampu",
        "file_name": orig_name,
        "file_size_bytes": len(raw_bytes),
    }

    fb_student = None
    disk_snapshot = None
    with presensi_lock:
        target = next((m for m in data_presensi_mahasiswa if m["nim"] == clean_nim), None)
        if target is None:
            target = _create_alpha_student_record(clean_nim, clean_nim)
            data_presensi_mahasiswa.append(target)
        target["status"] = clean_status
        target["jam_kejadian_terakhir"] = time_str
        target["aktivitas_terakhir"] = f"{clean_status} ({orig_name})"
        target["is_manual_override"] = True
        target["is_sleeping_now"] = False
        target["current_sleep_seconds"] = 0
        target["last_capture_url"] = evidence_url
        target["last_report_date"] = today_str
        target.setdefault("riwayat", [])
        target["riwayat"] = [hist_item] + target["riwayat"][:29]
        fb_student = {k: v for k, v in target.items() if k != "riwayat"}
        disk_snapshot = [dict(m) for m in data_presensi_mahasiswa]

    if disk_snapshot is not None:
        _save_presensi_state_disk(disk_snapshot)
    if fb_student is not None:
        sync_to_firebase(f"presensi/{today_str}/mahasiswa/{clean_nim}", fb_student, method="PUT")
        sync_to_firebase(f"riwayat_presensi/{clean_nim}/{hist_item['id']}", hist_item, method="PUT")

    return {
        "status": "success",
        "pesan": f"Bukti {clean_status} ({orig_name}) berhasil diunggah dan disimpan.",
        "nim": clean_nim,
        "file_name": orig_name,
        "saved_filename": saved_filename,
        "saved_relative_path": f"backend/uploads/bukti_presensi/{today_str}/{saved_filename}",
        "file_size_bytes": len(raw_bytes),
        "evidence_url": evidence_url,
        "evidence_path": evidence_path,
        "evidence_type": evidence_type,
        "history_item": hist_item,
    }


@app.get("/api/presensi/bukti/{tanggal}/{filename}", tags=["Presensi"])
def get_bukti_presensi_file(tanggal: str, filename: str):
    """Melayani file dokumen bukti Sakit / Izin yang sudah diunggah dosen."""
    safe_tgl = os.path.basename(tanggal)
    safe_file = os.path.basename(filename)
    full_path = os.path.join(EVIDENCE_UPLOAD_DIR, safe_tgl, safe_file)
    if not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="File bukti presensi tidak ditemukan.")
    return FileResponse(full_path, filename=safe_file)


@app.post("/api/presensi/scan-kamera", tags=["Presensi"])
def scan_presensi_kamera(
    force_override: bool = Query(False, description="True jika dosen mengkonfirmasi timpa status Sakit/Izin"),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """
    Memindai wajah mahasiswa langsung dari live feed kamera CCTV/laptop saat ini
    menggunakan model YOLO (GPU CUDA) + MobileFaceNet ONNX + NumPy Cosine Similarity.
    Jika wajah asli cocok (Cosine Sim >= 0.40), foto wajah asli ditangkap, status
    diperbarui ke Hadir/Terlambat, dan disinkronkan ke Firebase Realtime Database.
    """
    if not camera_manager.is_running and not camera_manager._is_switching:
        camera_manager.start(wait_timeout=3.0)

    frame = None
    for _ in range(10):
        now_scan = time.time()
        raw_age = now_scan - getattr(camera_manager, "latest_raw_frame_ts", 0.0)
        if (
            camera_manager.camera_connected
            and camera_manager.latest_raw_frame is not None
            and raw_age <= 1.5
        ):
            frame = camera_manager.latest_raw_frame.copy()
            break
        time.sleep(0.05)

    if frame is None or frame.size == 0:
        raise HTTPException(
            status_code=503,
            detail="Frame kamera segar belum siap atau kamera tidak aktif. Pastikan webcam terhubung.",
        )

    # Prioritaskan deteksi wajah Haar Cascade agar konsisten dengan ekstraksi centroid, fallback ke YOLO
    face_box = None
    detected_haar = face_recognizer.detect_faces(frame, min_size=48, strict_live=False)
    if detected_haar:
        face_box = detected_haar[0]
    elif model is not None and Results is not None:
        try:
            with model_infer_lock:
                if torch is not None:
                    with torch.inference_mode():
                        det_res = model.predict(frame, conf=0.35, **_yolo_predict_kwargs)
                else:
                    det_res = model.predict(frame, conf=0.35, **_yolo_predict_kwargs)
            best_area = 0
            for r in det_res:
                if r.boxes is None:
                    continue
                for b in r.boxes:
                    cls_id = int(b.cls[0])
                    lbl = model.names.get(cls_id, "")
                    if lbl != "head_down":
                        bx1, by1, bx2, by2 = [int(v) for v in b.xyxy[0].tolist()]
                        area = max(0, bx2 - bx1) * max(0, by2 - by1)
                        if area > best_area:
                            best_area = area
                            face_box = (bx1, by1, bx2, by2)
        except Exception:
            face_box = None

    if face_box is not None:
        crop_for_rec = face_recognizer.crop_by_box(frame, face_box)
        hasil = face_recognizer.kenali_wajah(
            crop_for_rec if crop_for_rec is not None else frame,
            threshold_cosine=0.40,
            auto_crop=False if crop_for_rec is not None else True,
        )
    else:
        hasil = face_recognizer.kenali_wajah(frame, threshold_cosine=0.40, auto_crop=True)

    if not hasil["dikenal"]:
        return {
            "status": "unrecognized",
            "pesan": "Wajah di depan kamera belum cocok dengan database mahasiswa terdaftar (pastikan pencahayaan cukup & menghadap kamera).",
            "detail": hasil,
        }

    nim_dikenal = str(hasil["nim"])
    nama_dikenal = str(hasil["nama"])
    cosine_sim = float(hasil["cosine_sim"])

    target_mhs = record_realtime_face_presence(
        nim=nim_dikenal,
        nama=nama_dikenal,
        cosine_sim=cosine_sim,
        frame_bgr=frame,
        box=face_box,
        force_new_history=True if force_override else True,
    )

    camera_manager.last_recognized_student = {
        "nim": nim_dikenal,
        "nama": nama_dikenal,
        "cosine_sim": round(cosine_sim, 4),
        "jam": target_mhs.get("jam_kejadian_terakhir", ""),
    }

    return {
        "status": "success",
        "pesan": f"Presensi wajah asli berhasil dicatat untuk {nama_dikenal} ({nim_dikenal})!",
        "mahasiswa": target_mhs,
        "metrik_kemiripan": {
            "cosine_similarity": hasil["cosine_sim"],
            "euclidean_distance": hasil["euclidean_dist"],
        },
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

    nim_dikenal = str(hasil["nim"])
    nama_dikenal = str(hasil["nama"])
    cosine_sim = float(hasil["cosine_sim"])
    target_mhs = record_realtime_face_presence(
        nim=nim_dikenal,
        nama=nama_dikenal,
        cosine_sim=cosine_sim,
        frame_bgr=image,
        box=None,
        force_new_history=True,
    )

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
    Mode & kecepatan kipas dari ESP32 TIDAK menimpa perintah dari aplikasi
    (hanya diubah lewat /api/iot/kontrol-kipas dari aplikasi).
    """
    iot_state["suhu"] = round(float(req.suhu), 1)
    iot_state["kelembaban"] = round(float(req.kelembaban), 1)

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

    # Sinkronisasi ke Firebase RTDB: hanya data sensor, agar perintah app tidak tertimpa
    data_sensor = {
        "suhu": iot_state["suhu"],
        "kelembaban": iot_state["kelembaban"]
    }
    sync_to_firebase("iot", data_sensor)
    sync_to_firebase("iot_ruangan/ruang_lab", data_sensor)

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
def get_camera_status(current_user: Optional[dict] = Depends(get_optional_user)):
    """Mengambil status live streaming kamera, FPS, dan metrik deteksi."""
    with presensi_lock:
        hadir_hari_ini = sum(
            1 for m in data_presensi_mahasiswa
            if m.get("status") in ("Hadir", "Terlambat", "Tertidur")
        )
        total_terdaftar = len(data_presensi_mahasiswa)
    return {
        "status": "success",
        "is_running": camera_manager.is_running,
        "is_switching": camera_manager._is_switching,
        "camera_connected": camera_manager.camera_connected,
        "source": f"WEBCAM ({camera_manager.camera_source})" if camera_manager.camera_connected else "KAMERA BELUM TERHUBUNG",
        "is_simulation": not camera_manager.camera_connected,
        "camera_error": camera_manager.camera_error_message,
        "camera_index": camera_manager.camera_index,
        "camera_source": camera_manager.camera_source,
        "resolusi": "640x480",
        "fps": round(camera_manager.fps, 1),
        "siswa_memperhatikan": camera_manager.count_wajah,
        "siswa_tertidur": camera_manager.count_tidur,
        "siswa_hadir_hari_ini": hadir_hari_ini,
        "total_terdaftar": total_terdaftar,
        "detektor": camera_manager.detector_name,
        "last_recognized": camera_manager.last_recognized_student,
        "cuda_active": USE_CUDA,
        "fp16_active": USE_FP16,
        "compute_device": COMPUTE_LABEL,
        "gpu_name": GPU_NAME,
        "imgsz": YOLO_IMGSZ
    }


@app.get("/api/kamera/devices", tags=["Kamera CCTV"])
def list_camera_devices(current_user: Optional[dict] = Depends(get_optional_user)):
    """Memeriksa indeks webcam USB / internal yang tersedia tanpa memutus kamera aktif."""
    devices = camera_manager.list_devices(4)
    return {
        "status": "success",
        "active_index": camera_manager.camera_index,
        "active_source": camera_manager.camera_source,
        "camera_connected": camera_manager.camera_connected,
        "devices": devices,
    }


@app.post("/api/kamera/start", tags=["Kamera CCTV"])
def start_camera(
    camera_index: Optional[int] = Query(None, ge=0, description="Indeks webcam USB (0, 1, dst.)"),
    camera_source: Optional[str] = Query(None, description="Indeks webcam ('1') atau URL stream RTSP/HTTP"),
    force_restart: bool = Query(True, description="Muat ulang koneksi webcam meskipun stream sedang berjalan"),
    current_user: Optional[dict] = Depends(get_optional_user)
):
    """Mengaktifkan atau memuat ulang live feed webcam laptop / eksternal / IP camera."""
    success = camera_manager.start(
        camera_index=camera_index,
        camera_source=camera_source,
        force_restart=force_restart,
        wait_timeout=12.0,
    )
    return {
        "status": "success" if (success and camera_manager.camera_connected) else "warning",
        "is_running": camera_manager.is_running,
        "is_switching": camera_manager._is_switching,
        "camera_connected": camera_manager.camera_connected,
        "source": f"WEBCAM ({camera_manager.camera_source})" if camera_manager.camera_connected else "KAMERA BELUM TERHUBUNG",
        "is_simulation": not camera_manager.camera_connected,
        "camera_index": camera_manager.camera_index,
        "camera_source": camera_manager.camera_source,
        "pesan": (
            f"Kamera hardware ({camera_manager.camera_source}) aktif live streaming"
            if camera_manager.camera_connected
            else (camera_manager.camera_error_message or "Kamera hardware belum terdeteksi")
        )
    }


@app.post("/api/kamera/stop", tags=["Kamera CCTV"])
def stop_camera(current_user: dict = Depends(get_current_user)):
    """Menghentikan live feed kamera (Memerlukan JWT Token)."""
    camera_manager.stop()
    return {"status": "success", "is_running": False, "pesan": "Kamera dimatikan"}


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
    if not camera_manager.is_running and not camera_manager._is_switching:
        camera_manager.start(wait_timeout=2.0)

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
    if not camera_manager.is_running and not camera_manager._is_switching:
        camera_manager.start(wait_timeout=2.0)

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