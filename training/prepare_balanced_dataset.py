"""Menyiapkan salinan dataset train EduSense yang lebih seimbang secara offline.

Dataset asli di ``dataset/dataset_yolo_tidur`` tidak disentuh sama sekali.
Seluruh hasil balancing dan augmentasi disimpan ke folder terpisah
``dataset/dataset_yolo_tidur_balanced`` beserta konfigurasi
``dataset/dataset_balanced.yaml``.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

import cv2


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_BASE = PROJECT_ROOT / "dataset" / "dataset_yolo_tidur"
SRC_IMG_TRAIN = SRC_BASE / "images" / "train"
SRC_LBL_TRAIN = SRC_BASE / "labels" / "train"

DST_BASE = PROJECT_ROOT / "dataset" / "dataset_yolo_tidur_balanced"
DST_IMG_TRAIN = DST_BASE / "images" / "train"
DST_LBL_TRAIN = DST_BASE / "labels" / "train"
YAML_PATH = PROJECT_ROOT / "dataset" / "dataset_balanced.yaml"


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _parse_yolo_labels(label_path: Path) -> list[tuple[int, float, float, float, float]]:
    """Membaca dan memvalidasi baris label YOLO pada rentang [0, 1]."""
    rows: list[tuple[int, float, float, float, float]] = []
    text = label_path.read_text(encoding="utf-8")
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 5:
            raise ValueError(
                f"Format label tidak valid di {label_path}:{line_no} -> {raw_line!r}"
            )
        cls_id = int(parts[0])
        if cls_id not in (0, 1):
            raise ValueError(
                f"ID kelas tidak dikenal ({cls_id}) di {label_path}:{line_no}"
            )
        cx, cy, w, h = (float(v) for v in parts[1:5])
        for coord_name, coord_val in (("cx", cx), ("cy", cy), ("w", w), ("h", h)):
            if coord_val < -1e-4 or coord_val > 1.0 + 1e-4:
                raise ValueError(
                    f"Koordinat {coord_name}={coord_val} di luar [0, 1] pada {label_path}:{line_no}"
                )
        if w <= 0.0 or h <= 0.0:
            raise ValueError(
                f"Lebar/tinggi box <= 0 di {label_path}:{line_no} -> {raw_line!r}"
            )
        rows.append((cls_id, _clamp01(cx), _clamp01(cy), _clamp01(w), _clamp01(h)))
    return rows


def _format_yolo_labels(
    rows: list[tuple[int, float, float, float, float]], flip_x: bool = False
) -> str:
    """Memformat label YOLO dan membalik cx secara horizontal bila flip_x=True."""
    lines: list[str] = []
    for cls_id, cx, cy, w, h in rows:
        out_cx = _clamp01(1.0 - cx) if flip_x else _clamp01(cx)
        lines.append(
            f"{cls_id} {out_cx:.6f} {_clamp01(cy):.6f} {_clamp01(w):.6f} {_clamp01(h):.6f}"
        )
    return "\n".join(lines) + ("\n" if lines else "")


def _write_sample_pair(
    dst_stem: str,
    image,
    rows: list[tuple[int, float, float, float, float]],
    flip_x: bool = False,
) -> None:
    """Menyimpan pasangan .jpg hasil augmentasi dan .txt tervalidasi."""
    img_out = DST_IMG_TRAIN / f"{dst_stem}.jpg"
    lbl_out = DST_LBL_TRAIN / f"{dst_stem}.txt"
    ok = cv2.imwrite(str(img_out), image, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    if not ok:
        raise RuntimeError(f"Gagal menyimpan gambar augmentasi: {img_out}")
    lbl_out.write_text(_format_yolo_labels(rows, flip_x=flip_x), encoding="utf-8")


def _write_balanced_yaml() -> None:
    """Menulis dataset_balanced.yaml memakai path absolut berformat forward slash."""
    dataset_dir_posix = (PROJECT_ROOT / "dataset").as_posix()
    yaml_content = (
        f"path: {dataset_dir_posix}\n"
        "train: dataset_yolo_tidur_balanced/images/train\n"
        "val: dataset_yolo_tidur/images/val\n"
        "test: dataset_yolo_tidur/images/test\n"
        "nc: 2\n"
        "names:\n"
        "  0: wajah\n"
        "  1: head_down\n"
    )
    YAML_PATH.write_text(yaml_content, encoding="utf-8")


def build_balanced_dataset() -> dict:
    """Membangun dataset train seimbang, memvalidasi hasil, dan mengembalikan ringkasan."""
    if not SRC_IMG_TRAIN.is_dir() or not SRC_LBL_TRAIN.is_dir():
        raise FileNotFoundError(f"Folder train asli tidak ditemukan di {SRC_BASE}")

    if DST_BASE.exists():
        shutil.rmtree(DST_BASE)
    DST_IMG_TRAIN.mkdir(parents=True, exist_ok=True)
    DST_LBL_TRAIN.mkdir(parents=True, exist_ok=True)

    label_files = sorted(
        p for p in SRC_LBL_TRAIN.glob("*.txt") if p.name.lower() != "classes.txt"
    )

    group_close_up: list[tuple[Path, Path, list]] = []
    group_cctv_head_down: list[tuple[Path, Path, list]] = []
    group_cctv_wajah_only: list[tuple[Path, Path, list]] = []

    orig_w_boxes = 0
    orig_h_boxes = 0

    for lbl_path in label_files:
        stem = lbl_path.stem
        img_path = SRC_IMG_TRAIN / f"{stem}.jpg"
        if not img_path.is_file():
            raise FileNotFoundError(f"Gambar pasangan untuk {lbl_path} tidak ditemukan: {img_path}")

        rows = _parse_yolo_labels(lbl_path)
        for cls_id, *_ in rows:
            if cls_id == 0:
                orig_w_boxes += 1
            else:
                orig_h_boxes += 1

        match = re.match(r"cctv_(\d+)", stem)
        frame_num = int(match.group(1)) if match else 999999
        has_head_down = any(r[0] == 1 for r in rows)

        if frame_num <= 825:
            group_close_up.append((img_path, lbl_path, rows))
        elif has_head_down:
            group_cctv_head_down.append((img_path, lbl_path, rows))
        else:
            group_cctv_wajah_only.append((img_path, lbl_path, rows))

    # 1. Salin semua close-up cctv_0001-0825 apa adanya
    for img_path, lbl_path, _ in group_close_up:
        img = cv2.imread(str(img_path))
        if img is None:
            raise ValueError(f"Gagal membaca gambar sumber: {img_path}")
        shutil.copy2(img_path, DST_IMG_TRAIN / img_path.name)
        shutil.copy2(lbl_path, DST_LBL_TRAIN / lbl_path.name)

    # 2. Salin & augmentasi 2x semua cctv_0826+ yang memiliki label head_down
    aug_created = 0
    for idx, (img_path, lbl_path, rows) in enumerate(group_cctv_head_down):
        img = cv2.imread(str(img_path))
        if img is None:
            raise ValueError(f"Gagal membaca gambar sumber: {img_path}")
        shutil.copy2(img_path, DST_IMG_TRAIN / img_path.name)
        shutil.copy2(lbl_path, DST_LBL_TRAIN / lbl_path.name)

        stem = img_path.stem
        # Augmentasi 1: Horizontal flip deterministik
        flipped = cv2.flip(img, 1)
        _write_sample_pair(f"{stem}_aug_hflip", flipped, rows, flip_x=True)
        aug_created += 1

        # Augmentasi 2: Variasi pencahayaan/kontras (genap redup, ganjil terang+flip)
        if idx % 2 == 0:
            lit = cv2.convertScaleAbs(img, alpha=0.82, beta=-12)
            _write_sample_pair(f"{stem}_aug_light", lit, rows, flip_x=False)
        else:
            lit = cv2.convertScaleAbs(img, alpha=1.16, beta=8)
            lit_flipped = cv2.flip(lit, 1)
            _write_sample_pair(f"{stem}_aug_light", lit_flipped, rows, flip_x=True)
        aug_created += 1

    # 3. Undersampling selektif (stride 5) pada cctv_0826+ wajah-only
    kept_cctv_wajah_only = 0
    for idx, (img_path, lbl_path, _) in enumerate(group_cctv_wajah_only):
        if idx % 5 != 0:
            continue
        img = cv2.imread(str(img_path))
        if img is None:
            raise ValueError(f"Gagal membaca gambar sumber: {img_path}")
        shutil.copy2(img_path, DST_IMG_TRAIN / img_path.name)
        shutil.copy2(lbl_path, DST_LBL_TRAIN / lbl_path.name)
        kept_cctv_wajah_only += 1

    # 4. Tulis dataset_balanced.yaml
    _write_balanced_yaml()

    # 5. Verifikasi seluruh pasangan hasil & statistik final
    out_imgs = sorted(DST_IMG_TRAIN.glob("*.jpg"))
    out_lbls = sorted(DST_LBL_TRAIN.glob("*.txt"))
    img_stems = {p.stem for p in out_imgs}
    lbl_stems = {p.stem for p in out_lbls}
    if img_stems != lbl_stems:
        raise RuntimeError(
            f"Ketidakcocokan pasangan gambar vs label: {len(img_stems)} vs {len(lbl_stems)}"
        )

    bal_w_boxes = 0
    bal_h_boxes = 0
    cctv_h_imgs = 0
    for lbl_path in out_lbls:
        rows = _parse_yolo_labels(lbl_path)
        has_h = False
        for cls_id, *_ in rows:
            if cls_id == 0:
                bal_w_boxes += 1
            else:
                bal_h_boxes += 1
                has_h = True
        m = re.match(r"cctv_(\d+)", lbl_path.stem)
        if has_h and m and int(m.group(1)) >= 826:
            cctv_h_imgs += 1

    orig_ratio = orig_w_boxes / max(1, orig_h_boxes)
    bal_ratio = bal_w_boxes / max(1, bal_h_boxes)

    summary = {
        "orig_train_imgs": len(label_files),
        "orig_w_boxes": orig_w_boxes,
        "orig_h_boxes": orig_h_boxes,
        "orig_ratio": orig_ratio,
        "close_up_kept": len(group_close_up),
        "cctv_head_down_orig": len(group_cctv_head_down),
        "cctv_head_down_aug": aug_created,
        "cctv_head_down_total_imgs": cctv_h_imgs,
        "cctv_wajah_only_orig": len(group_cctv_wajah_only),
        "cctv_wajah_only_kept": kept_cctv_wajah_only,
        "bal_train_imgs": len(out_imgs),
        "bal_w_boxes": bal_w_boxes,
        "bal_h_boxes": bal_h_boxes,
        "bal_ratio": bal_ratio,
    }
    return summary


def main() -> int:
    summary = build_balanced_dataset()
    print("=== Ringkasan Dataset Balanced EduSense ===")
    print(f"Dataset asli (train)      : {summary['orig_train_imgs']} gambar | "
          f"wajah={summary['orig_w_boxes']}, head_down={summary['orig_h_boxes']} "
          f"(rasio {summary['orig_ratio']:.2f} : 1)")
    print(f"Close-up 0001-0825 disalin: {summary['close_up_kept']} gambar")
    print(f"CCTV 0826+ head_down      : {summary['cctv_head_down_orig']} asli + "
          f"{summary['cctv_head_down_aug']} augmentasi = {summary['cctv_head_down_total_imgs']} gambar")
    print(f"CCTV 0826+ wajah-only     : {summary['cctv_wajah_only_orig']} -> "
          f"{summary['cctv_wajah_only_kept']} gambar (stride 5)")
    print(f"Dataset balanced (train)  : {summary['bal_train_imgs']} gambar | "
          f"wajah={summary['bal_w_boxes']}, head_down={summary['bal_h_boxes']} "
          f"(rasio {summary['bal_ratio']:.2f} : 1)")
    print(f"Konfigurasi YAML          : {YAML_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
