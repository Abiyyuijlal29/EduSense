"""Evaluasi baseline, fine-tuning offline YOLO26s, kalibrasi threshold, dan promosi model.

Skrip ini berjalan 100% offline pada GPU CUDA:
1. Membackup ``backend/models/best.pt`` ke ``backend/models/best_backup_original.pt`` (jika belum ada).
2. Mengevaluasi model baseline pada split ``val``, ``test``, serta sweep threshold pada ``val`` & subset CCTV ``0826+``.
3. Melakukan fine-tuning YOLO26s dari bobot baseline menggunakan dataset seimbang.
4. Mengevaluasi model baru (Before vs After), memilih threshold terkalibrasi, dan mempromosikan ke ``backend/models/best.pt`` hanya jika gerbang evaluasi terpenuhi.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

# Nonaktifkan integrasi online opsional agar eksekusi offline bersih
os.environ.setdefault("WANDB_DISABLED", "true")
os.environ.setdefault("COMET_MODE", "disabled")
os.environ.setdefault("ULTRALYTICS_AUTOINSTALL", "false")

import cv2
import torch
from ultralytics import YOLO, settings as ultralytics_settings
from ultralytics.utils import USER_CONFIG_DIR


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "backend" / "models"
ACTIVE_MODEL = MODELS_DIR / "best.pt"
BACKUP_MODEL = MODELS_DIR / "best_backup_original.pt"

YAML_PATH = PROJECT_ROOT / "dataset" / "dataset_balanced.yaml"
VAL_IMG_DIR = PROJECT_ROOT / "dataset" / "dataset_yolo_tidur" / "images" / "val"
VAL_LBL_DIR = PROJECT_ROOT / "dataset" / "dataset_yolo_tidur" / "labels" / "val"
TEST_IMG_DIR = PROJECT_ROOT / "dataset" / "dataset_yolo_tidur" / "images" / "test"
TEST_LBL_DIR = PROJECT_ROOT / "dataset" / "dataset_yolo_tidur" / "labels" / "test"

RUNS_PROJECT = PROJECT_ROOT / "training" / "runs"
RUN_NAME = "yolo26s_balanced_ft"
RUN_DIR = RUNS_PROJECT / RUN_NAME
NEW_BEST_MODEL = RUN_DIR / "weights" / "best.pt"
COMPARISON_JSON = RUN_DIR / "evaluation_comparison.json"

CONF_CANDIDATES = [0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65]
CLASS_NAMES = {0: "wajah", 1: "head_down"}


def _f1(precision: float, recall: float) -> float:
    denom = precision + recall
    return (2.0 * precision * recall / denom) if denom > 0.0 else 0.0


def _bbox_iou_xyxy(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def _extract_val_metrics(val_res) -> dict:
    """Mengekstrak metrik global dan per-kelas dari hasil DetMetrics Ultralytics."""
    mp, mr, map50, map50_95 = (float(v) for v in val_res.mean_results())
    out = {
        "all": {
            "precision": round(mp, 5),
            "recall": round(mr, 5),
            "f1": round(_f1(mp, mr), 5),
            "mAP50": round(map50, 5),
            "mAP50_95": round(map50_95, 5),
        }
    }
    ap_indices = [int(c) for c in list(val_res.ap_class_index)]
    for pos, cls_id in enumerate(ap_indices):
        cls_name = CLASS_NAMES.get(cls_id, f"class_{cls_id}")
        p, r, ap50, ap = (float(v) for v in val_res.class_result(pos))
        out[cls_name] = {
            "precision": round(p, 5),
            "recall": round(r, 5),
            "f1": round(_f1(p, r), 5),
            "mAP50": round(ap50, 5),
            "mAP50_95": round(ap, 5),
        }
    return out


def _evaluate_split(yolo_model: YOLO, split_name: str) -> dict:
    res = yolo_model.val(
        data=YAML_PATH.as_posix(),
        split=split_name,
        imgsz=640,
        batch=16,
        device=0,
        workers=0,
        plots=False,
        verbose=False,
    )
    return _extract_val_metrics(res)


def _load_gt_pixel_boxes(lbl_path: Path, width: int, height: int) -> dict[int, list[tuple[float, float, float, float]]]:
    gt: dict[int, list[tuple[float, float, float, float]]] = {0: [], 1: []}
    if not lbl_path.is_file():
        return gt
    for raw in lbl_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        cls_id = int(parts[0])
        cx, cy, w, h = (float(v) for v in parts[1:5])
        x1 = max(0.0, (cx - w / 2.0) * width)
        y1 = max(0.0, (cy - h / 2.0) * height)
        x2 = min(float(width), (cx + w / 2.0) * width)
        y2 = min(float(height), (cy + h / 2.0) * height)
        gt.setdefault(cls_id, []).append((x1, y1, x2, y2))
    return gt


def _is_cctv_0826_plus(stem: str) -> bool:
    m = re.match(r"cctv_(\d+)", stem)
    return bool(m and int(m.group(1)) >= 826)


def sweep_thresholds(
    yolo_model: YOLO,
    val_img_dir: Path = VAL_IMG_DIR,
    val_lbl_dir: Path = VAL_LBL_DIR,
) -> dict:
    """Menyapu threshold confidence [0.25..0.65] pada val penuh dan subset CCTV 0826+."""
    img_paths = sorted(
        p for p in val_img_dir.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png")
    )
    if not img_paths:
        raise RuntimeError(f"Tidak ada gambar validasi di {val_img_dir}")

    # Jalankan inferensi 1x di conf=0.15 untuk semua gambar val
    cached_records: list[dict] = []
    for img_path in img_paths:
        img = cv2.imread(str(img_path))
        if img is None:
            continue
        h_img, w_img = img.shape[:2]
        gt_boxes = _load_gt_pixel_boxes(val_lbl_dir / f"{img_path.stem}.txt", w_img, h_img)

        with torch.inference_mode():
            results = yolo_model.predict(
                source=img,
                conf=0.15,
                imgsz=640,
                device=0,
                verbose=False,
            )

        preds_by_cls: dict[int, list[tuple[float, tuple[float, float, float, float]]]] = {0: [], 1: []}
        for res in results:
            if res.boxes is None:
                continue
            for box in res.boxes:
                cls_id = int(box.cls[0])
                conf = float(box.conf[0])
                x1, y1, x2, y2 = (float(v) for v in box.xyxy[0].tolist())
                preds_by_cls.setdefault(cls_id, []).append((conf, (x1, y1, x2, y2)))

        cached_records.append(
            {
                "stem": img_path.stem,
                "is_cctv_0826": _is_cctv_0826_plus(img_path.stem),
                "gt": gt_boxes,
                "preds": preds_by_cls,
            }
        )

    def _compute_metrics_for_subset(only_cctv_0826: bool) -> dict:
        subset = [r for r in cached_records if (not only_cctv_0826 or r["is_cctv_0826"])]
        sweep_out: dict[str, dict] = {"wajah": {}, "head_down": {}}
        for cls_id, cls_name in CLASS_NAMES.items():
            for th in CONF_CANDIDATES:
                tp = fp = fn = 0
                for rec in subset:
                    gt_list = rec["gt"].get(cls_id, [])
                    pred_list = sorted(
                        (p for p in rec["preds"].get(cls_id, []) if p[0] >= th),
                        key=lambda x: x[0],
                        reverse=True,
                    )
                    matched_gt: set[int] = set()
                    for _, p_box in pred_list:
                        best_idx = -1
                        best_iou = 0.0
                        for g_idx, g_box in enumerate(gt_list):
                            if g_idx in matched_gt:
                                continue
                            iou = _bbox_iou_xyxy(p_box, g_box)
                            if iou >= 0.50 and iou > best_iou:
                                best_iou = iou
                                best_idx = g_idx
                        if best_idx >= 0:
                            matched_gt.add(best_idx)
                            tp += 1
                        else:
                            fp += 1
                    fn += len(gt_list) - len(matched_gt)

                prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
                rec_val = tp / (tp + fn) if (tp + fn) > 0 else 0.0
                f1_val = _f1(prec, rec_val)
                sweep_out[cls_name][f"{th:.2f}"] = {
                    "tp": tp,
                    "fp": fp,
                    "fn": fn,
                    "precision": round(prec, 5),
                    "recall": round(rec_val, 5),
                    "f1": round(f1_val, 5),
                }
        return {"num_images": len(subset), "metrics": sweep_out}

    return {
        "val_all": _compute_metrics_for_subset(only_cctv_0826=False),
        "val_cctv_0826": _compute_metrics_for_subset(only_cctv_0826=True),
    }


def _select_calibrated_thresholds(val_sweep: dict) -> dict:
    """Memilih threshold optimal pada split val sesuai distribusi & kriteria kalibrasi."""
    metrics_all = val_sweep["val_all"]["metrics"]
    metrics_cctv = val_sweep["val_cctv_0826"]["metrics"]

    # wajah: kandidat [0.30, 0.50], prioritaskan Precision >= 0.88, lalu F1 tertinggi
    w_candidates = [
        (th_str, vals)
        for th_str, vals in metrics_all["wajah"].items()
        if 0.30 <= float(th_str) <= 0.50
    ]
    w_prec_ok = [c for c in w_candidates if c[1]["precision"] >= 0.88]
    w_pool = w_prec_ok if w_prec_ok else w_candidates
    best_w = max(w_pool, key=lambda c: (c[1]["f1"], c[1]["precision"], -abs(float(c[0]) - 0.40)))

    # head_down: kandidat [0.30, 0.50], prioritaskan Precision >= 0.90 (fallback >= 0.80), lalu F1 tertinggi
    h_candidates = [
        (th_str, vals)
        for th_str, vals in metrics_all["head_down"].items()
        if 0.30 <= float(th_str) <= 0.50
    ]
    h_p90 = [c for c in h_candidates if c[1]["precision"] >= 0.90]
    h_p80 = [c for c in h_candidates if c[1]["precision"] >= 0.80]
    h_pool = h_p90 if h_p90 else (h_p80 if h_p80 else h_candidates)
    best_h = max(
        h_pool,
        key=lambda c: (
            c[1]["f1"],
            metrics_cctv["head_down"][c[0]]["recall"],
            c[1]["precision"],
        ),
    )

    return {
        "conf_wajah": round(float(best_w[0]), 2),
        "conf_wajah_metrics": best_w[1],
        "conf_head_down": round(float(best_h[0]), 2),
        "conf_head_down_metrics": best_h[1],
    }


def _train_finetune_with_oom_fallback() -> None:
    if RUN_DIR.exists():
        shutil.rmtree(RUN_DIR)

    train_kwargs = {
        "data": YAML_PATH.as_posix(),
        "epochs": 12,
        "patience": 6,
        "imgsz": 640,
        "batch": 16,
        "device": 0,
        "workers": 0,
        "cache": False,
        "amp": True,
        "optimizer": "AdamW",
        "lr0": 0.0002,
        "lrf": 0.05,
        "cos_lr": True,
        "warmup_epochs": 1.0,
        "warmup_bias_lr": 0.001,
        "weight_decay": 0.0005,
        "cls": 0.8,
        "mosaic": 0.3,
        "close_mosaic": 4,
        "mixup": 0.0,
        "copy_paste": 0.0,
        "degrees": 6.0,
        "translate": 0.1,
        "scale": 0.4,
        "fliplr": 0.5,
        "hsv_h": 0.015,
        "hsv_s": 0.5,
        "hsv_v": 0.35,
        "erasing": 0.1,
        "project": RUNS_PROJECT.as_posix(),
        "name": RUN_NAME,
        "exist_ok": True,
        "plots": True,
        "seed": 42,
        "deterministic": True,
    }

    batch_schedule = (16, 12, 8)
    for attempt, batch_size in enumerate(batch_schedule, start=1):
        try:
            train_kwargs["batch"] = batch_size
            print(f"\n[TRAIN] Memulai fine-tuning cepat YOLO26s (percobaan {attempt}, batch={batch_size}, epochs=12)...", flush=True)
            ft_model = YOLO(str(BACKUP_MODEL))
            ft_model.train(**train_kwargs)
            return
        except RuntimeError as err:
            if "out of memory" in str(err).lower() and attempt < len(batch_schedule):
                print(f"[WARN] CUDA OOM pada batch={batch_size}; membersihkan cache GPU dan menurunkan batch...", flush=True)
                torch.cuda.empty_cache()
                continue
            raise


def _check_promotion_gate(baseline_eval: dict, new_eval: dict) -> tuple[bool, list[str]]:
    reasons: list[str] = []

    val_h_base = baseline_eval["val"]["head_down"]
    val_h_new = new_eval["val"]["head_down"]
    test_h_base = baseline_eval["test"]["head_down"]
    test_h_new = new_eval["test"]["head_down"]

    val_w_base = baseline_eval["val"]["wajah"]
    val_w_new = new_eval["val"]["wajah"]
    test_w_base = baseline_eval["test"]["wajah"]
    test_w_new = new_eval["test"]["wajah"]

    val_all_base = baseline_eval["val"]["all"]
    val_all_new = new_eval["val"]["all"]
    test_all_base = baseline_eval["test"]["all"]
    test_all_new = new_eval["test"]["all"]

    cctv_recall_improved = False
    for split_key, label_sp in (("sweep_val", "val"), ("sweep_test", "test")):
        for th in ("0.40", "0.45"):
            b_row = baseline_eval[split_key]["val_cctv_0826"]["metrics"]["head_down"][th]
            n_row = new_eval[split_key]["val_cctv_0826"]["metrics"]["head_down"][th]
            if n_row["recall"] > b_row["recall"] and n_row["precision"] >= 0.90:
                cctv_recall_improved = True
            reasons.append(
                f"{label_sp} CCTV 0826+ head_down @{th}: P={b_row['precision']:.3f}->{n_row['precision']:.3f}, "
                f"R={b_row['recall']:.3f}->{n_row['recall']:.3f}"
            )

    hd_improved = any(
        [
            val_h_new["mAP50"] > val_h_base["mAP50"],
            test_h_new["mAP50"] > test_h_base["mAP50"],
            cctv_recall_improved,
        ]
    )
    wajah_val_ok = val_w_new["mAP50"] >= (val_w_base["mAP50"] - 0.015)
    wajah_test_ok = test_w_new["mAP50"] >= (test_w_base["mAP50"] - 0.015)
    map95_val_ok = val_all_new["mAP50_95"] >= (val_all_base["mAP50_95"] - 0.015)
    map95_test_ok = test_all_new["mAP50_95"] >= (test_all_base["mAP50_95"] - 0.015)

    reasons.append(
        f"head_down mAP50 val={val_h_base['mAP50']:.4f}->{val_h_new['mAP50']:.4f}, "
        f"test={test_h_base['mAP50']:.4f}->{test_h_new['mAP50']:.4f}"
    )
    reasons.append(
        f"wajah mAP50 val={val_w_base['mAP50']:.4f}->{val_w_new['mAP50']:.4f} (ok={wajah_val_ok}), "
        f"test={test_w_base['mAP50']:.4f}->{test_w_new['mAP50']:.4f} (ok={wajah_test_ok})"
    )
    reasons.append(
        f"all mAP50_95 val={val_all_base['mAP50_95']:.4f}->{val_all_new['mAP50_95']:.4f} (ok={map95_val_ok}), "
        f"test={test_all_base['mAP50_95']:.4f}->{test_all_new['mAP50_95']:.4f} (ok={map95_test_ok})"
    )

    promoted = bool(hd_improved and wajah_val_ok and wajah_test_ok and map95_val_ok and map95_test_ok)
    return promoted, reasons


def _print_comparison_table(baseline_eval: dict, new_eval: dict, calib: dict) -> None:
    print("\n=== TABEL PERBANDINGAN BEFORE vs AFTER ===")
    print("| Split | Kelas | P (Before -> After) | R (Before -> After) | F1 (Before -> After) | mAP50 (Before -> After) | mAP50-95 (Before -> After) |")
    print("|---|---|---:|---:|---:|---:|---:|")
    for split in ("val", "test"):
        for cls in ("wajah", "head_down", "all"):
            b = baseline_eval[split][cls]
            n = new_eval[split][cls]
            print(
                f"| {split} | {cls} | {b['precision']:.4f} -> {n['precision']:.4f} | "
                f"{b['recall']:.4f} -> {n['recall']:.4f} | "
                f"{b['f1']:.4f} -> {n['f1']:.4f} | "
                f"{b['mAP50']:.4f} -> {n['mAP50']:.4f} | "
                f"{b['mAP50_95']:.4f} -> {n['mAP50_95']:.4f} |"
            )

    th_h = f"{calib['conf_head_down']:.2f}"
    th_w = f"{calib['conf_wajah']:.2f}"
    for sweep_key, label_sp in (("sweep_val", "val CCTV 0826+"), ("sweep_test", "test CCTV 0826+")):
        cb_w = baseline_eval[sweep_key]["val_cctv_0826"]["metrics"]["wajah"][th_w]
        cn_w = new_eval[sweep_key]["val_cctv_0826"]["metrics"]["wajah"][th_w]
        cb_h = baseline_eval[sweep_key]["val_cctv_0826"]["metrics"]["head_down"][th_h]
        cn_h = new_eval[sweep_key]["val_cctv_0826"]["metrics"]["head_down"][th_h]
        print(
            f"| {label_sp} (@{th_w}) | wajah | {cb_w['precision']:.4f} -> {cn_w['precision']:.4f} | "
            f"{cb_w['recall']:.4f} -> {cn_w['recall']:.4f} | "
            f"{cb_w['f1']:.4f} -> {cn_w['f1']:.4f} | - | - |"
        )
        print(
            f"| {label_sp} (@{th_h}) | head_down | {cb_h['precision']:.4f} -> {cn_h['precision']:.4f} | "
            f"{cb_h['recall']:.4f} -> {cn_h['recall']:.4f} | "
            f"{cb_h['f1']:.4f} -> {cn_h['f1']:.4f} | - | - |"
        )


def _prepare_offline_ultralytics() -> None:
    """Memastikan Ultralytics berjalan 100% offline tanpa mengunduh font/telemetri."""
    ultralytics_settings.update({"sync": False})
    target_font = Path(USER_CONFIG_DIR) / "Arial.ttf"
    win_arial = Path("C:/Windows/Fonts/arial.ttf")
    if not target_font.exists() and win_arial.is_file():
        target_font.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(win_arial, target_font)


def main() -> int:
    t_start = time.time()
    _prepare_offline_ultralytics()

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU tidak tersedia; fine-tuning membutuhkan GPU CUDA agar berjalan cepat.")
    torch.backends.cudnn.benchmark = False

    if not YAML_PATH.is_file():
        raise FileNotFoundError(f"YAML dataset seimbang belum dibuat: {YAML_PATH}")

    # Backup model asli bila belum ada
    if not BACKUP_MODEL.is_file():
        if not ACTIVE_MODEL.is_file():
            raise FileNotFoundError(f"Model aktif tidak ditemukan di {ACTIVE_MODEL}")
        shutil.copy2(ACTIVE_MODEL, BACKUP_MODEL)
        print(f"[BACKUP] Model asli dibackup ke: {BACKUP_MODEL}", flush=True)
    else:
        print(f"[BACKUP] Menggunakan backup model asli: {BACKUP_MODEL}", flush=True)

    # Fase A: Evaluasi Baseline
    print("\n[FASE A] Mengevaluasi baseline best_backup_original.pt pada val, test, & sweep threshold...", flush=True)
    base_model = YOLO(str(BACKUP_MODEL))
    baseline_eval = {
        "val": _evaluate_split(base_model, "val"),
        "test": _evaluate_split(base_model, "test"),
        "sweep_val": sweep_thresholds(base_model, VAL_IMG_DIR, VAL_LBL_DIR),
        "sweep_test": sweep_thresholds(base_model, TEST_IMG_DIR, TEST_LBL_DIR),
    }
    base_calib = _select_calibrated_thresholds(baseline_eval["sweep_val"])
    print(
        f"[FASE A] Baseline val head_down mAP50={baseline_eval['val']['head_down']['mAP50']:.4f} | "
        f"test head_down mAP50={baseline_eval['test']['head_down']['mAP50']:.4f}",
        flush=True,
    )
    for sp_key, sp_label in (("sweep_val", "val CCTV 0826+"), ("sweep_test", "test CCTV 0826+")):
        summary_parts = []
        for th in ("0.35", "0.40", "0.45", "0.50"):
            row = baseline_eval[sp_key]["val_cctv_0826"]["metrics"]["head_down"][th]
            summary_parts.append(f"@{th}: P={row['precision']:.3f}/R={row['recall']:.3f}/F1={row['f1']:.3f}")
        print(f"[FASE A] Baseline {sp_label} head_down -> " + " | ".join(summary_parts), flush=True)

    # Free GPU memory before training
    del base_model
    torch.cuda.empty_cache()

    # Fase B: Fine-tuning
    _train_finetune_with_oom_fallback()

    if not NEW_BEST_MODEL.is_file():
        raise FileNotFoundError(f"Bobot hasil fine-tuning tidak ditemukan di {NEW_BEST_MODEL}")

    # Fase C: Evaluasi Model Baru & Kalibrasi
    print("\n[FASE C] Mengevaluasi model baru hasil fine-tuning...", flush=True)
    new_model = YOLO(str(NEW_BEST_MODEL))
    new_eval = {
        "val": _evaluate_split(new_model, "val"),
        "test": _evaluate_split(new_model, "test"),
        "sweep_val": sweep_thresholds(new_model, VAL_IMG_DIR, VAL_LBL_DIR),
        "sweep_test": sweep_thresholds(new_model, TEST_IMG_DIR, TEST_LBL_DIR),
    }
    new_calib = _select_calibrated_thresholds(new_eval["sweep_val"])

    promoted, gate_reasons = _check_promotion_gate(baseline_eval, new_eval)
    if promoted:
        shutil.copy2(NEW_BEST_MODEL, ACTIVE_MODEL)
        print(f"\n[PROMOTE] Model baru LOLOS gerbang evaluasi dan dipromosikan ke {ACTIVE_MODEL}!", flush=True)
    else:
        shutil.copy2(BACKUP_MODEL, ACTIVE_MODEL)
        print(
            "\n[NO-PROMOTE] Model baru TIDAK lolos gerbang evaluasi. "
            f"{ACTIVE_MODEL} dipastikan tetap memakai {BACKUP_MODEL.name}.",
            flush=True,
        )

    elapsed_sec = round(time.time() - t_start, 2)
    active_calib = new_calib if promoted else base_calib
    report = {
        "elapsed_seconds": elapsed_sec,
        "gpu_name": torch.cuda.get_device_name(0),
        "promoted": promoted,
        "gate_reasons": gate_reasons,
        "baseline": baseline_eval,
        "baseline_calibrated_thresholds": base_calib,
        "finetuned": new_eval,
        "calibrated_thresholds": new_calib,
    }
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    COMPARISON_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    _print_comparison_table(baseline_eval, new_eval, active_calib)
    print(f"\nThreshold terkalibrasi (baseline): wajah={base_calib['conf_wajah']:.2f}, "
          f"head_down={base_calib['conf_head_down']:.2f}", flush=True)
    print(f"Threshold terkalibrasi (model baru): wajah={new_calib['conf_wajah']:.2f}, "
          f"head_down={new_calib['conf_head_down']:.2f}", flush=True)
    print(f"Alasan gerbang evaluasi: {gate_reasons}", flush=True)
    print(f"Laporan JSON tersimpan di: {COMPARISON_JSON} (total waktu: {elapsed_sec}s)", flush=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
