"""
Skrip Pelatihan YOLO26s EduSense (Smart Classroom Monitoring)
============================================================
Skrip ini digunakan untuk melatih model deteksi objek YOLO26s
untuk mendeteksi 2 kelas perilaku siswa:
  - Kelas 0: wajah (Siswa Memperhatikan)
  - Kelas 1: head_down (Siswa Tertidur / Menunduk)

Dapat dijalankan secara lokal di laptop atau di Google Colab.
"""

import os
import sys

# 1. Menentukan path direktori proyek
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(BASE_DIR, ".."))

# Path konfigurasi dataset dan hyperparameter
DATASET_YAML = os.path.join(PROJECT_ROOT, "dataset", "dataset.yaml")
TRAIN_CONFIG = os.path.join(BASE_DIR, "train_config.yaml")

def main():
    print("=" * 65)
    print("      MEMULAI PELATIHAN MODEL YOLO26S - EDUSENSE")
    print("=" * 65)
    
    # 2. Cek ketersediaan Ultralytics
    try:
        import torch
        from ultralytics import YOLO
    except ImportError:
        print("[ERROR] Library ultralytics belum terpasang!")
        print("Silakan jalankan: pip install ultralytics>=8.3.0")
        sys.exit(1)

    # 3. Cek keberadaan dataset.yaml
    if not os.path.exists(DATASET_YAML):
        print(f"[ERROR] File dataset.yaml tidak ditemukan di: {DATASET_YAML}")
        sys.exit(1)

    print(f"[*] Menggunakan file konfigurasi dataset: {DATASET_YAML}")
    if os.path.exists(TRAIN_CONFIG):
        print(f"[*] Menggunakan hyperparameter augmentasi: {TRAIN_CONFIG}")
    
    # 4. Inisialisasi Model Pretrained YOLO26 Small (yolo26s.pt)
    print("\n[STEP 1] Mengunduh / memuat bobot dasar pre-trained 'yolo26s.pt'...")
    model = YOLO("yolo26s.pt")

    # 5. Eksekusi Proses Pelatihan (Training)
    print("\n[STEP 2] Memulai iterasi pelatihan (Training Loop)...")
    print("Tekan Ctrl+C jika ingin membatalkan.\n")

    device = "0" if torch.cuda.is_available() else "cpu"
    
    # Parameter utama pelatihan (selaras dengan train_config.yaml & train_compare.py)
    results = model.train(
        data=DATASET_YAML,       # Path file dataset.yaml
        epochs=50,               # Jumlah putaran pelatihan
        patience=15,             # Early stopping: berhenti jika 15 epoch tidak ada kenaikan mAP
        imgsz=640,               # Ukuran resolusi citra input (640x640)
        batch=16,                # Ukuran batch per iterasi
        optimizer="AdamW",       # Optimizer AdamW untuk stabilitas bobot
        lr0=0.001,               # Initial learning rate
        lrf=0.01,                # Final learning rate
        hsv_h=0.015,             # Augmentasi rona warna
        hsv_s=0.7,               # Augmentasi kejenuhan warna (+/- 70%)
        hsv_v=0.4,               # Augmentasi kecerahan cahaya (+/- 40%)
        degrees=10.0,            # Augmentasi rotasi (+/- 10 derajat)
        translate=0.1,           # Augmentasi pergeseran posisi 10%
        scale=0.5,               # Augmentasi skala jarak (zoom in/out 50%)
        fliplr=0.5,              # Augmentasi flip horizontal (tidur kiri/kanan)
        mosaic=1.0,              # Augmentasi mosaik 4 frame (skenario kelas ramai)
        mixup=0.15,              # Augmentasi superposisi 2 citra
        erasing=0.2,             # Augmentasi oklusi acak
        device=device,
        plots=True,              # Otomatis buat grafik loss, PR-curve, confusion matrix
        name="edusense_yolo26s"  # Nama folder hasil training
    )

    print("\n" + "=" * 65)
    print("      PELATIHAN SELESAI DENGAN SUKSES!")
    print("=" * 65)
    print("Bobot terbaik tersimpan di: runs/detect/edusense_yolo26s/weights/best.pt")
    print("Salin file best.pt tersebut ke folder: backend/models/best.pt")

if __name__ == "__main__":
    main()
