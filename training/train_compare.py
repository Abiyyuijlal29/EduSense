"""
Skrip Training Perbandingan Multi-Model YOLO (EduSense)
=======================================================
Melatih dan membandingkan 3 model YOLO secara berurutan:
  - YOLOv5s  (anchor-based, C3 backbone)
  - YOLOv8s  (anchor-free, C2f backbone, DFL loss)
  - YOLO26s  (DFL-free regression, native NMS-free E2E)

Semua model dilatih dengan hyperparameter identik untuk
perbandingan yang adil (apple-to-apple comparison).
"""

import os
import sys
import time
import json
from pathlib import Path

# ─── Path Setup ──────────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
DATASET_YAML = PROJECT_ROOT / "dataset" / "dataset.yaml"
TRAIN_CONFIG = BASE_DIR / "train_config.yaml"
RESULTS_DIR  = PROJECT_ROOT / "runs" / "compare"
RESULTS_JSON = RESULTS_DIR / "comparison_results.json"

# ─── Konfigurasi 3 Model yang Dibandingkan ───────────────────────────────────
MODELS = [
    {
        "name"    : "YOLOv5s",
        "weights" : "yolov5su.pt",   # 'u' = ultralytics unified format
        "run_name": "compare_v5s",
    },
    {
        "name"    : "YOLOv8s",
        "weights" : "yolov8s.pt",
        "run_name": "compare_v8s",
    },
    {
        "name"    : "YOLO26s",
        "weights" : "yolo26s.pt",
        "run_name": "compare_yolo26s",
    },
]

# ─── Hyperparameter Shared (apple-to-apple) ──────────────────────────────────
SHARED_PARAMS = dict(
    data      = str(DATASET_YAML),
    epochs    = 50,
    patience  = 15,          # early stopping
    imgsz     = 640,
    batch     = 16,
    optimizer = "AdamW",
    lr0       = 0.001,
    lrf       = 0.01,
    # Augmentasi (sama dengan train_config.yaml)
    hsv_h     = 0.015,
    hsv_s     = 0.7,
    hsv_v     = 0.4,
    degrees   = 10.0,
    translate = 0.1,
    scale     = 0.5,
    fliplr    = 0.5,
    mosaic    = 1.0,
    mixup     = 0.15,
    erasing   = 0.2,
    # Output
    plots     = True,
    save      = True,
    exist_ok  = True,
)


def check_prerequisites():
    """Cek semua dependensi dan file sebelum training dimulai."""
    print("=" * 65)
    print("   CEK PRASYARAT TRAINING")
    print("=" * 65)

    # 1. Ultralytics
    try:
        import ultralytics
        print(f"[✓] ultralytics {ultralytics.__version__}")
    except ImportError:
        print("[✗] Library ultralytics belum terpasang!")
        print("    Jalankan: pip install ultralytics>=8.3.0")
        sys.exit(1)

    # 2. dataset.yaml
    if not DATASET_YAML.exists():
        print(f"[✗] dataset.yaml tidak ditemukan: {DATASET_YAML}")
        sys.exit(1)
    print(f"[✓] dataset.yaml ditemukan")

    # 3. Cek GPU
    try:
        import torch
        if torch.cuda.is_available():
            gpu_name = torch.cuda.get_device_name(0)
            vram = torch.cuda.get_device_properties(0).total_memory / 1e9
            print(f"[✓] GPU: {gpu_name} ({vram:.1f} GB VRAM)")
            device = "0"
        else:
            print("[!] GPU tidak tersedia — training di CPU (akan lambat)")
            device = "cpu"
    except Exception:
        device = "cpu"

    print()
    return device


def print_model_info(model, model_name: str):
    """Tampilkan jumlah parameter dan GFLOPs model."""
    try:
        model.info()
    except Exception as e:
        print(f"    (info: {e})")


def extract_results(results) -> dict:
    """Ekstrak metrik penting dari hasil training Ultralytics."""
    metrics = {}
    try:
        # Ambil dari results.results_dict (Ultralytics format)
        rd = results.results_dict
        metrics["mAP50"]       = round(rd.get("metrics/mAP50(B)", 0) * 100, 2)
        metrics["mAP50_95"]    = round(rd.get("metrics/mAP50-95(B)", 0) * 100, 2)
        metrics["precision"]   = round(rd.get("metrics/precision(B)", 0) * 100, 2)
        metrics["recall"]      = round(rd.get("metrics/recall(B)", 0) * 100, 2)
        metrics["fitness"]     = round(rd.get("fitness", 0), 4)
    except Exception as e:
        print(f"    [!] Gagal ekstrak metrik: {e}")

    # Ukuran model
    try:
        best_pt = Path(results.save_dir) / "weights" / "best.pt"
        if best_pt.exists():
            metrics["model_size_mb"] = round(best_pt.stat().st_size / 1e6, 2)
    except Exception:
        pass

    return metrics


def run_comparison():
    from ultralytics import YOLO

    device = check_prerequisites()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    all_results = {}
    total_start = time.time()

    for i, cfg in enumerate(MODELS, 1):
        print("=" * 65)
        print(f"  [{i}/{len(MODELS)}] MELATIH {cfg['name']}")
        print("=" * 65)

        print(f"\n  Memuat model: {cfg['weights']}")
        try:
            model = YOLO(cfg["weights"])
        except Exception as e:
            print(f"  [✗] Gagal memuat {cfg['weights']}: {e}")
            print(f"      Pastikan nama weights benar atau koneksi internet tersedia.")
            all_results[cfg["name"]] = {"error": str(e)}
            continue

        print(f"  Arsitektur model:")
        print_model_info(model, cfg["name"])

        t_start = time.time()
        print(f"\n  Memulai training...\n")

        try:
            results = model.train(
                **SHARED_PARAMS,
                device  = device,
                name    = cfg["run_name"],
                project = str(RESULTS_DIR),
            )
            elapsed = time.time() - t_start

            metrics = extract_results(results)
            metrics["training_time_min"] = round(elapsed / 60, 1)
            metrics["save_dir"] = str(results.save_dir)
            all_results[cfg["name"]] = metrics

            print(f"\n  ✅ Selesai dalam {elapsed/60:.1f} menit")
            print(f"     mAP@50     : {metrics.get('mAP50', '?')}%")
            print(f"     mAP@50-95  : {metrics.get('mAP50_95', '?')}%")
            print(f"     Precision  : {metrics.get('precision', '?')}%")
            print(f"     Recall     : {metrics.get('recall', '?')}%")

        except KeyboardInterrupt:
            print(f"\n  [!] Training {cfg['name']} dibatalkan oleh user.")
            all_results[cfg["name"]] = {"error": "cancelled"}
            break
        except Exception as e:
            print(f"\n  [✗] Error saat training {cfg['name']}: {e}")
            all_results[cfg["name"]] = {"error": str(e)}

    # ─── Simpan Hasil ke JSON ─────────────────────────────────────────────────
    with open(RESULTS_JSON, "w", encoding="utf-8") as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False)

    total_time = (time.time() - total_start) / 60

    # ─── Tabel Perbandingan Final ─────────────────────────────────────────────
    print("\n" + "=" * 65)
    print("  HASIL PERBANDINGAN AKHIR")
    print("=" * 65)
    print(f"  {'Model':<12} {'mAP@50':>8} {'mAP50-95':>10} {'Precision':>11} {'Recall':>8} {'Waktu':>8}")
    print(f"  {'-'*12} {'-'*8} {'-'*10} {'-'*11} {'-'*8} {'-'*8}")
    for model_name, m in all_results.items():
        if "error" in m:
            print(f"  {model_name:<12}  ERROR: {m['error']}")
        else:
            print(
                f"  {model_name:<12}"
                f"  {m.get('mAP50','?'):>6}%"
                f"  {m.get('mAP50_95','?'):>8}%"
                f"  {m.get('precision','?'):>9}%"
                f"  {m.get('recall','?'):>6}%"
                f"  {m.get('training_time_min','?'):>6} min"
            )

    print(f"\n  Total waktu training: {total_time:.1f} menit")
    print(f"  Hasil disimpan di: {RESULTS_DIR}")
    print(f"  JSON summary: {RESULTS_JSON}")
    print("=" * 65)

    # Rekomendasi otomatis
    valid = {k: v for k, v in all_results.items() if "mAP50" in v}
    if valid:
        best = max(valid, key=lambda k: valid[k]["mAP50"])
        fastest = min(valid, key=lambda k: valid[k].get("training_time_min", 9999))
        print(f"\n  🏆 Akurasi tertinggi : {best} (mAP@50: {valid[best]['mAP50']}%)")
        print(f"  ⚡ Training tercepat : {fastest} ({valid[fastest].get('training_time_min')} menit)")
        print(f"\n  📂 Salin best.pt dari:")
        for model_name, m in valid.items():
            best_path = Path(m.get("save_dir", "")) / "weights" / "best.pt"
            print(f"     {model_name}: {best_path}")


if __name__ == "__main__":
    run_comparison()
