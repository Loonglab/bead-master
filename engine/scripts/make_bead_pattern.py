#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


# Automatic mode is intentionally limited to board-friendly mini-bead sizes.
AUTO_MARKET_GRIDS = (52, 78, 104, 156)
MAX_MANUAL_GRID = 512


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create one printable fuse-bead pattern PNG.")
    parser.add_argument("input", type=Path, help="Source raster image")
    parser.add_argument("output", type=Path, help="Output PNG")
    parser.add_argument(
        "--grid",
        default="auto",
        help="'auto', N, or WIDTHxHEIGHT. Auto uses common market board sizes.",
    )
    parser.add_argument("--bead-mm", type=float, default=2.6, help="Peg/bead pitch in millimetres")
    parser.add_argument("--max-colors", type=int, default=26, help="Maximum used colors")
    parser.add_argument(
        "--minimum-max-colors",
        type=int,
        default=16,
        help="Maximum colors for the automatic 52×52 economy companion.",
    )
    parser.add_argument("--palette", default=None, help="Palette JSON path or 'adaptive'")
    parser.add_argument("--subject-max-height", type=int, default=None, help="Maximum subject height in cells")
    parser.add_argument("--alpha-threshold", type=float, default=0.22)
    parser.add_argument("--white-threshold", type=int, default=248)
    parser.add_argument("--rare-color-min", type=int, default=5)
    parser.add_argument("--reserve-percent", type=float, default=10.0)
    parser.add_argument(
        "--cell-px",
        type=int,
        default=None,
        help="Override output cell size. Default scales automatically for a legible single-page chart.",
    )
    parser.add_argument("--ui-scale", type=float, default=1.25, help="Scale header and legend typography")
    parser.add_argument("--auto-min-grid", type=int, default=52, help="Smallest allowed automatic market grid")
    parser.add_argument("--auto-max-grid", type=int, default=156, help="Largest allowed automatic market grid")
    parser.add_argument(
        "--auto-max-cm",
        type=float,
        default=40.6,
        help="Maximum finished edge for automatic mode; use 35 for a 35 cm cap.",
    )
    parser.add_argument(
        "--auto-detail-target",
        type=float,
        default=0.88,
        help="Detail retention target for automatic sizing, from 0 to 1.",
    )
    parser.add_argument(
        "--include-minimum-version",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="In auto mode, also render a 52×52 economy chart when the primary grid is larger.",
    )
    parser.add_argument("--locale", choices=("zh", "en"), default="zh")
    parser.add_argument("--title", default=None)
    parser.add_argument("--font", type=Path, default=None)
    parser.add_argument("--font-bold", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args()


def parse_grid(value: str) -> tuple[int, int] | None:
    if value.strip().lower() == "auto":
        return None
    match = re.fullmatch(r"\s*(\d+)\s*(?:[xX*,]\s*(\d+)\s*)?", value)
    if not match:
        raise ValueError("--grid must be 'auto', N, or WIDTHxHEIGHT")
    width = int(match.group(1))
    height = int(match.group(2) or width)
    if not (16 <= width <= MAX_MANUAL_GRID and 16 <= height <= MAX_MANUAL_GRID):
        raise ValueError(f"Manual grid dimensions must be between 16 and {MAX_MANUAL_GRID}")
    return width, height


def default_palette_path() -> Path:
    return Path(__file__).resolve().parent.parent / "assets" / "palettes" / "mard221.json"


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    raw = value.strip().lstrip("#")
    if len(raw) != 6:
        raise ValueError(f"Invalid HEX color: {value}")
    return tuple(int(raw[i : i + 2], 16) for i in (0, 2, 4))


def load_palette(path_or_mode: str | None) -> tuple[str, list[str], np.ndarray, str | None, str]:
    if path_or_mode == "adaptive":
        return "Adaptive", [], np.empty((0, 3), dtype=np.float64), None, "Image-derived colors"
    path = Path(path_or_mode) if path_or_mode else default_palette_path()
    payload = json.loads(path.read_text(encoding="utf-8"))
    codes: list[str] = []
    colors: list[tuple[int, int, int]] = []
    for item in payload.get("colors", []):
        code = str(item["code"]).strip()
        if not code or code in codes:
            raise ValueError(f"Palette codes must be non-empty and unique: {code}")
        if "rgb" in item:
            rgb = tuple(int(v) for v in item["rgb"])
        else:
            rgb = hex_to_rgb(str(item["hex"]))
        if len(rgb) != 3 or any(v < 0 or v > 255 for v in rgb):
            raise ValueError(f"Invalid RGB for {code}: {rgb}")
        codes.append(code)
        colors.append(rgb)
    if not colors:
        raise ValueError(f"Palette has no colors: {path}")
    return (
        str(payload.get("name") or path.stem),
        codes,
        np.asarray(colors, dtype=np.float64),
        payload.get("source"),
        str(payload.get("note") or "Display colors are references."),
    )


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    arr = np.asarray(rgb, dtype=np.float64) / 255.0
    linear = np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)
    matrix = np.array(
        [[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]]
    )
    xyz = linear @ matrix.T
    xyz = xyz / np.array([0.95047, 1.0, 1.08883])
    delta = 6.0 / 29.0
    f = np.where(xyz > delta**3, np.cbrt(xyz), xyz / (3 * delta**2) + 4 / 29)
    lab = np.empty_like(f)
    lab[..., 0] = 116 * f[..., 1] - 16
    lab[..., 1] = 500 * (f[..., 0] - f[..., 1])
    lab[..., 2] = 200 * (f[..., 1] - f[..., 2])
    return lab


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    value = np.asarray(lab, dtype=np.float64)
    fy = (value[..., 0] + 16) / 116
    fx = fy + value[..., 1] / 500
    fz = fy - value[..., 2] / 200
    delta = 6.0 / 29.0
    inv = lambda t: np.where(t > delta, t**3, 3 * delta**2 * (t - 4 / 29))
    xyz = np.stack([inv(fx), inv(fy), inv(fz)], axis=-1)
    xyz = xyz * np.array([0.95047, 1.0, 1.08883])
    inv_matrix = np.array(
        [[3.2404542, -1.5371385, -0.4985314], [-0.9692660, 1.8760108, 0.0415560], [0.0556434, -0.2040259, 1.0572252]]
    )
    linear = xyz @ inv_matrix.T
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * np.maximum(linear, 0) ** (1 / 2.4) - 0.055)
    return np.clip(np.rint(srgb * 255), 0, 255).astype(np.uint8)


def weighted_kmeans(values: np.ndarray, weights: np.ndarray, k: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    n = len(values)
    k = max(1, min(k, n))
    centers = np.empty((k, values.shape[1]), dtype=np.float64)
    centers[0] = values[rng.choice(n, p=weights / weights.sum())]
    nearest = np.sum((values - centers[0]) ** 2, axis=1)
    for index in range(1, k):
        scores = nearest * weights
        chosen = rng.integers(0, n) if scores.sum() <= 0 else rng.choice(n, p=scores / scores.sum())
        centers[index] = values[chosen]
        nearest = np.minimum(nearest, np.sum((values - centers[index]) ** 2, axis=1))
    labels = np.zeros(n, dtype=np.int32)
    for _ in range(80):
        distances = np.sum((values[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        labels_new = np.argmin(distances, axis=1)
        centers_new = centers.copy()
        for index in range(k):
            mask = labels_new == index
            if np.any(mask):
                centers_new[index] = np.average(values[mask], axis=0, weights=weights[mask])
            else:
                centers_new[index] = values[int(np.argmax(np.min(distances, axis=1) * weights))]
        shift = np.max(np.linalg.norm(centers_new - centers, axis=1))
        centers, labels = centers_new, labels_new
        if shift < 0.02:
            break
    return centers, labels


def background_connected_alpha(image: Image.Image, threshold: int) -> Image.Image:
    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8).copy()
    if np.any(rgba[..., 3] < 250):
        return Image.fromarray(rgba, "RGBA")
    near_white = np.all(rgba[..., :3] >= threshold, axis=2)
    mask = Image.new("L", (image.width + 2, image.height + 2), 255)
    interior = Image.fromarray(np.where(near_white, 255, 0).astype(np.uint8), "L")
    mask.paste(interior, (1, 1))
    ImageDraw.floodfill(mask, (0, 0), 128, thresh=0)
    connected = np.asarray(mask, dtype=np.uint8)[1:-1, 1:-1] == 128
    rgba[connected, 3] = 0
    return Image.fromarray(rgba, "RGBA")


def resize_premultiplied(image: Image.Image, size: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    rgba = np.asarray(image.convert("RGBA"), dtype=np.float32)
    alpha = rgba[..., 3] / 255.0
    premul = rgba[..., :3] * alpha[..., None]
    alpha_out = np.asarray(Image.fromarray(alpha, "F").resize(size, Image.Resampling.LANCZOS), dtype=np.float32)
    channels = [
        np.asarray(Image.fromarray(premul[..., channel], "F").resize(size, Image.Resampling.LANCZOS), dtype=np.float32)
        for channel in range(3)
    ]
    premul_out = np.stack(channels, axis=-1)
    rgb_out = np.clip(premul_out / np.maximum(alpha_out[..., None], 1e-5), 0, 255)
    return rgb_out, np.clip(alpha_out, 0, 1)


def rgba_from_arrays(rgb: np.ndarray, alpha: np.ndarray) -> Image.Image:
    rgba = np.empty((*alpha.shape, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(np.rint(alpha * 255), 0, 255).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def load_subject_crop(source: Path, white_threshold: int) -> Image.Image:
    with Image.open(source) as opened:
        image = background_connected_alpha(opened, white_threshold)
    alpha = np.asarray(image)[..., 3]
    ys, xs = np.where(alpha > 10)
    if len(xs) == 0:
        raise ValueError("No visible subject pixels found")
    pad = max(8, round(max(image.size) * 0.006))
    bounds = (
        max(0, int(xs.min()) - pad),
        max(0, int(ys.min()) - pad),
        min(image.width, int(xs.max()) + 1 + pad),
        min(image.height, int(ys.max()) + 1 + pad),
    )
    return image.crop(bounds)


def fit_subject_size(
    crop_size: tuple[int, int],
    grid_w: int,
    grid_h: int,
    subject_max_height: int | None,
    margin_cells: int = 2,
) -> tuple[int, int]:
    usable_w = max(1, grid_w - margin_cells * 2)
    usable_h = max(1, grid_h - margin_cells * 2)
    if subject_max_height is not None:
        usable_h = min(usable_h, max(1, subject_max_height))
    crop_w, crop_h = crop_size
    scale = min(usable_w / crop_w, usable_h / crop_h)
    return max(1, round(crop_w * scale)), max(1, round(crop_h * scale))


def prepare_cells_from_crop(
    crop: Image.Image,
    grid_w: int,
    grid_h: int,
    subject_max_height: int | None,
    alpha_threshold: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, tuple[int, int], tuple[int, int]]:
    target_w, target_h = fit_subject_size(crop.size, grid_w, grid_h, subject_max_height)
    subject_rgb, subject_alpha = resize_premultiplied(crop, (target_w, target_h))
    xoff = (grid_w - target_w) // 2
    yoff = (grid_h - target_h) // 2
    rgb_grid = np.zeros((grid_h, grid_w, 3), dtype=np.float64)
    alpha_grid = np.zeros((grid_h, grid_w), dtype=np.float64)
    rgb_grid[yoff : yoff + target_h, xoff : xoff + target_w] = subject_rgb
    alpha_grid[yoff : yoff + target_h, xoff : xoff + target_w] = subject_alpha
    occupied = alpha_grid >= alpha_threshold
    padded = np.pad(occupied.astype(np.int16), 1)
    neighbors = np.zeros_like(occupied, dtype=np.int16)
    for dy in range(3):
        for dx in range(3):
            if dx == 1 and dy == 1:
                continue
            neighbors += padded[dy : dy + grid_h, dx : dx + grid_w]
    occupied &= (neighbors >= 1) | (alpha_grid >= 0.72)
    return rgb_grid, alpha_grid, occupied, (target_w, target_h), (xoff, yoff)


def edge_map(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    gray = rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722
    gray = gray * np.clip(alpha, 0, 1)
    gy, gx = np.gradient(gray)
    return np.clip(np.sqrt(gx * gx + gy * gy) / 58.0, 0, 1)


def expand_mask(mask: np.ndarray) -> np.ndarray:
    padded = np.pad(mask, 1)
    expanded = np.zeros_like(mask, dtype=bool)
    for dy in range(3):
        for dx in range(3):
            expanded |= padded[dy : dy + mask.shape[0], dx : dx + mask.shape[1]]
    return expanded


def candidate_fidelity(
    crop: Image.Image,
    grid_size: int,
    subject_max_height: int | None,
    alpha_threshold: float,
) -> dict[str, float]:
    target_w, target_h = fit_subject_size(crop.size, grid_size, grid_size, subject_max_height)
    longest = max(crop.size)
    scale = min(1.0, 420.0 / longest)
    reference_size = (max(16, round(crop.width * scale)), max(16, round(crop.height * scale)))
    source_rgb, source_alpha = resize_premultiplied(crop, reference_size)
    cell_rgb, cell_alpha = resize_premultiplied(crop, (target_w, target_h))
    reconstructed = rgba_from_arrays(cell_rgb, cell_alpha)
    recon_rgb, recon_alpha = resize_premultiplied(reconstructed, reference_size)

    source_mask = source_alpha >= alpha_threshold
    recon_mask = recon_alpha >= alpha_threshold
    union = source_mask | recon_mask
    intersection = source_mask & recon_mask
    shape_iou = float(intersection.sum() / max(1, union.sum()))
    if np.any(intersection):
        color_error = float(np.mean(np.abs(source_rgb[intersection] - recon_rgb[intersection])) / 255.0)
        color_similarity = max(0.0, 1.0 - color_error * 1.75)
    else:
        color_similarity = 0.0

    source_edges = edge_map(source_rgb, source_alpha)
    recon_edges = edge_map(recon_rgb, recon_alpha)
    relevant = expand_mask(union)
    baseline = float(np.mean(source_edges[relevant]) + 0.12)
    edge_error = float(np.mean(np.abs(source_edges[relevant] - recon_edges[relevant])))
    edge_similarity = max(0.0, 1.0 - min(1.0, edge_error / baseline))
    fine_edge_density = float(np.mean(source_edges[source_mask] > 0.24)) if np.any(source_mask) else 0.0
    quality = float(np.clip(0.47 * shape_iou + 0.34 * edge_similarity + 0.19 * color_similarity, 0, 1))
    return {
        "grid": float(grid_size),
        "target_width": float(target_w),
        "target_height": float(target_h),
        "shape_iou": shape_iou,
        "edge_similarity": edge_similarity,
        "color_similarity": color_similarity,
        "fine_edge_density": fine_edge_density,
        "quality": quality,
    }


def market_candidates(bead_mm: float, min_grid: int, max_grid: int, max_cm: float | None) -> list[int]:
    if min_grid > max_grid:
        raise ValueError("--auto-min-grid cannot exceed --auto-max-grid")
    candidates = [size for size in AUTO_MARKET_GRIDS if min_grid <= size <= max_grid]
    if max_cm is not None:
        candidates = [size for size in candidates if size * bead_mm / 10.0 <= max_cm + 1e-9]
    if not candidates:
        raise ValueError("No automatic market grid fits the requested auto limits")
    return candidates


def choose_auto_grid(
    crop: Image.Image,
    bead_mm: float,
    subject_max_height: int | None,
    alpha_threshold: float,
    min_grid: int,
    max_grid: int,
    max_cm: float | None,
    detail_target: float,
) -> dict[str, object]:
    if not 0 < detail_target <= 1:
        raise ValueError("--auto-detail-target must be greater than 0 and at most 1")
    candidates = market_candidates(bead_mm, min_grid, max_grid, max_cm)
    diagnostics = [candidate_fidelity(crop, size, subject_max_height, alpha_threshold) for size in candidates]
    selected_index = next((i for i, item in enumerate(diagnostics) if item["quality"] >= detail_target), len(diagnostics) - 1)
    selected = diagnostics[selected_index]
    reached = selected["quality"] >= detail_target
    return {
        "mode": "auto",
        "grid": [int(selected["grid"]), int(selected["grid"])],
        "candidate_grids": [[size, size] for size in candidates],
        "detail_score": float(selected["quality"]),
        "detail_target": detail_target,
        "fine_edge_density": float(selected["fine_edge_density"]),
        "candidate_scores": diagnostics,
        "at_high_detail_limit": not reached,
        "reason": "smallest market-size grid meeting detail target" if reached else "largest allowed market-size grid; detail target not fully met",
    }


def natural_code_key(code: str) -> tuple[str, int, str]:
    match = re.fullmatch(r"([^0-9]*)([0-9]+)(.*)", code)
    return (match.group(1), int(match.group(2)), match.group(3)) if match else (code, 0, "")


def quantize(
    rgb_grid: np.ndarray,
    alpha_grid: np.ndarray,
    occupied: np.ndarray,
    max_colors: int,
    palette_name: str,
    palette_codes: list[str],
    palette_rgb: np.ndarray,
    rare_min: int,
    seed: int,
) -> tuple[np.ndarray, list[str], np.ndarray, np.ndarray]:
    cell_rgb = rgb_grid[occupied]
    cell_lab = rgb_to_lab(cell_rgb)
    weights = np.clip(alpha_grid[occupied], 0.25, 1.0)
    centers, cluster_labels = weighted_kmeans(cell_lab, weights, max_colors, seed)
    cluster_weights = np.bincount(cluster_labels, weights=weights, minlength=len(centers))

    if palette_name == "Adaptive":
        selected_codes = [f"P{i + 1:02d}" for i in range(len(centers))]
        selected_rgb = lab_to_rgb(centers).astype(np.float64)
        selected_lab = rgb_to_lab(selected_rgb)
    else:
        all_lab = rgb_to_lab(palette_rgb)
        available = set(range(len(palette_codes)))
        selected_indices: list[int] = []
        for cluster in np.argsort(-cluster_weights):
            candidates = np.array(sorted(available), dtype=np.int32)
            distances = np.sum((all_lab[candidates] - centers[cluster]) ** 2, axis=1)
            chosen = int(candidates[int(np.argmin(distances))])
            selected_indices.append(chosen)
            available.remove(chosen)
        selected_codes = [palette_codes[i] for i in selected_indices]
        selected_rgb = palette_rgb[selected_indices]
        selected_lab = all_lab[selected_indices]

    distances = np.sum((cell_lab[:, None, :] - selected_lab[None, :, :]) ** 2, axis=2)
    labels = np.argmin(distances, axis=1)
    pattern = np.full(occupied.shape, -1, dtype=np.int16)
    pattern[occupied] = labels
    counts = np.array([(pattern == i).sum() for i in range(len(selected_codes))], dtype=np.int32)

    retained = np.where(counts >= max(1, rare_min))[0]
    rare = np.where((counts > 0) & (counts < max(1, rare_min)))[0]
    if len(retained) == 0:
        retained = np.where(counts > 0)[0]
        rare = np.array([], dtype=np.int32)
    for index in rare:
        nearest = retained[int(np.argmin(np.sum((selected_lab[retained] - selected_lab[index]) ** 2, axis=1)))]
        pattern[pattern == index] = int(nearest)

    used = sorted(int(v) for v in np.unique(pattern[pattern >= 0]))
    if palette_name != "Adaptive":
        used = sorted(used, key=lambda i: natural_code_key(selected_codes[i]))
    remap = {old: new for new, old in enumerate(used)}
    compact = np.full_like(pattern, -1)
    for old, new in remap.items():
        compact[pattern == old] = new
    codes = [selected_codes[i] for i in used]
    colors = np.asarray([selected_rgb[i] for i in used], dtype=np.uint8)
    final_counts = np.array([(compact == i).sum() for i in range(len(codes))], dtype=np.int32)
    return compact, codes, colors, final_counts


def find_fonts(font: Path | None, font_bold: Path | None) -> tuple[Path, Path]:
    if font:
        regular = font
    else:
        candidates = [
            Path(r"C:\Windows\Fonts\msyh.ttc"),
            Path(r"C:\Windows\Fonts\arial.ttf"),
            Path("/System/Library/Fonts/PingFang.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
        regular = next((p for p in candidates if p.exists()), candidates[-1])
    if font_bold:
        bold = font_bold
    else:
        candidates = [
            Path(r"C:\Windows\Fonts\msyhbd.ttc"),
            Path(r"C:\Windows\Fonts\arialbd.ttf"),
            Path("/System/Library/Fonts/PingFang.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ]
        bold = next((p for p in candidates if p.exists()), regular)
    if not regular.exists() or not bold.exists():
        raise FileNotFoundError("No usable font found; pass --font and --font-bold")
    return regular, bold


def luminance(rgb: np.ndarray | tuple[int, int, int]) -> float:
    values = np.asarray(rgb, dtype=np.float64) / 255.0
    linear = np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)
    return float(0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2])


def labels(locale: str) -> dict[str, str]:
    if locale == "zh":
        return {
            "title": "拼豆图纸 · 完整单图",
            "legend": "配色与用量",
            "legend_sub": "右侧色号与左侧格内标记一一对应",
            "template": "模板规格",
            "size": "成品尺寸",
            "pitch": "拼豆规格",
            "total": "预计用豆",
            "colors": "色",
            "count": "用量",
            "reserve": "建议备量",
            "beads": "颗",
            "board": "推荐底板",
            "auto": "自动适配",
            "manual": "手动尺寸",
            "economy": "52格节省豆版",
            "detail": "细节保留",
            "simplified": "细节简化",
            "note": "说明：空白格不放豆；色块、HEX 与 RGB 为屏幕参考值，实体拼豆请以实物色卡为准。",
        }
    return {
        "title": "Fuse Bead Pattern · Full Chart",
        "legend": "Colors & Quantities",
        "legend_sub": "Legend codes match every occupied cell in the grid",
        "template": "Template",
        "size": "Finished size",
        "pitch": "Bead pitch",
        "total": "Estimated beads",
        "colors": "colors",
        "count": "Count",
        "reserve": "Reserve",
        "beads": "beads",
        "board": "Board setup",
        "auto": "Auto fit",
        "manual": "Manual size",
        "economy": "52-grid economy version",
        "detail": "Detail retention",
        "simplified": "Simplified detail",
        "note": "Blank cells mean no bead. HEX/RGB are screen references; verify physical bead batches with a real color card.",
    }


def board_setup(grid_w: int, grid_h: int, bead_mm: float, locale: str, automatic: bool) -> str:
    if not automatic or grid_w != grid_h or not math.isclose(bead_mm, 2.6, abs_tol=0.01):
        if locale == "zh":
            return f"按 {grid_w} × {grid_h} 格同系统底板拼接（购买前核对间距）"
        return f"Build with compatible {grid_w} × {grid_h}-peg board sections"
    mapping = {
        52: ("1 块 52格迷你底板", "1 × 52-peg mini board"),
        78: ("1 块 78格迷你底板", "1 × 78-peg mini board"),
        104: ("1 块 104格大板 / 4 块 52格拼接", "1 × 104-peg board / 4 × 52-peg boards"),
        156: ("4 块 78格互锁底板（2 × 2）", "4 × 78-peg interlocking boards (2 × 2)"),
    }
    return mapping[grid_w][0 if locale == "zh" else 1]


def resolve_cell_size(grid_w: int, grid_h: int, requested: int | None) -> int:
    if requested is not None:
        return max(16, requested)
    longest = max(grid_w, grid_h)
    return max(18, min(44, round(5800 / longest)))


def render_png(
    output: Path,
    pattern: np.ndarray,
    codes: list[str],
    colors: np.ndarray,
    counts: np.ndarray,
    palette_name: str,
    bead_mm: float,
    reserve_percent: float,
    requested_cell: int | None,
    ui_scale: float,
    locale: str,
    title: str | None,
    selection: dict[str, object],
    font_path: Path,
    bold_path: Path,
) -> None:
    grid_h, grid_w = pattern.shape
    text = labels(locale)
    cell = resolve_cell_size(grid_w, grid_h, requested_cell)
    ui_scale = max(0.85, min(2.0, ui_scale))
    grid_px_w, grid_px_h = grid_w * cell, grid_h * cell
    left, gap, legend_w, right = 150, 130, 2160, 110
    grid_x = left
    legend_x = grid_x + grid_px_w + gap
    content_w = grid_px_w + gap + legend_w
    width = left + content_w + right
    header_h = 194
    cards_y, spec_card_h, card_gap = 220, 158, 20
    status_y, status_h = cards_y + spec_card_h + 20, 58
    grid_y = status_y + status_h + 56
    legend_cards_y = grid_y + 72
    legend_card_h, legend_card_gap = 142, 20
    legend_end = legend_cards_y + len(codes) * (legend_card_h + legend_card_gap) - legend_card_gap
    grid_end = grid_y + grid_px_h
    height = max(grid_end, legend_end) + 170
    image = Image.new("RGB", (width, height), (245, 246, 251))
    draw = ImageDraw.Draw(image)
    font_cache: dict[tuple[int, bool], ImageFont.FreeTypeFont] = {}

    def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        key = (max(6, int(size)), bold)
        if key not in font_cache:
            font_cache[key] = ImageFont.truetype(str(bold_path if bold else font_path), key[0])
        return font_cache[key]

    def centered(x: float, y: float, value: str, face: ImageFont.FreeTypeFont, fill: tuple[int, int, int]) -> None:
        box = draw.textbbox((0, 0), value, font=face)
        draw.text((x - (box[2] - box[0]) / 2, y - (box[3] - box[1]) / 2 - box[1]), value, font=face, fill=fill)

    def fit_font(value: str, max_width: int, preferred: int, minimum: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        for size in range(maximum := max(minimum, preferred), minimum - 1, -1):
            face = font(size, bold)
            box = draw.textbbox((0, 0), value, font=face)
            if box[2] - box[0] <= max_width:
                return face
        return font(minimum, bold)

    finished_w = grid_w * bead_mm / 10.0
    finished_h = grid_h * bead_mm / 10.0
    total = int(counts.sum())
    automatic = selection.get("mode") == "auto"
    economy = selection.get("variant") == "economy"
    detail_score = selection.get("detail_score")
    board = board_setup(grid_w, grid_h, bead_mm, locale, automatic)
    page_title = title or text["title"]

    # Header and information cards are deliberately independent from cell size.
    draw.rectangle((0, 0, width, header_h), fill=(26, 22, 42))
    draw.rectangle((0, 0, width, 12), fill=(231, 37, 117))
    draw.rectangle((0, header_h - 8, width, header_h), fill=(121, 57, 214))
    draw.text((left, 42), page_title, font=font(round(64 * ui_scale), True), fill=(255, 255, 255))
    subtitle = f"{palette_name}  ·  {grid_w} × {grid_h}  ·  {bead_mm:g} mm  ·  {len(codes)} {text['colors']}"
    draw.text((left, 128), subtitle, font=font(round(28 * ui_scale)), fill=(211, 208, 223))
    mode_badge = text["economy"] if economy else (text["auto"] if automatic else text["manual"])
    badge_face = font(round(25 * ui_scale), True)
    badge_box = draw.textbbox((0, 0), mode_badge, font=badge_face)
    badge_w = badge_box[2] - badge_box[0] + 56
    draw.rounded_rectangle((left + content_w - badge_w, 61, left + content_w, 117), radius=26, fill=(231, 37, 117))
    centered(left + content_w - badge_w / 2, 89, mode_badge, badge_face, (255, 255, 255))

    spec_card_w = (content_w - card_gap * 3) // 4
    cards = [
        (text["template"], f"{grid_w} × {grid_h} 格", "低耗用豆 · 细节简化" if economy and locale == "zh" else ("simplified, low-bead chart" if economy else ("完整模板" if locale == "zh" else "full chart")), (121, 57, 214)),
        (text["size"], f"约 {finished_w:.2f} × {finished_h:.2f} cm" if locale == "zh" else f"~ {finished_w:.2f} × {finished_h:.2f} cm", "成品拼接面积" if locale == "zh" else "bead-area estimate", (33, 150, 243)),
        (text["pitch"], f"{bead_mm:g} mm", "迷你拼豆" if locale == "zh" and math.isclose(bead_mm, 2.6, abs_tol=0.01) else "bead pitch", (24, 166, 130)),
        (text["total"], f"{total:,} {text['beads']}", f"{len(codes)} {text['colors']} · {palette_name}", (231, 37, 117)),
    ]
    for index, (label, value, subvalue, accent) in enumerate(cards):
        x = left + index * (spec_card_w + card_gap)
        draw.rounded_rectangle((x, cards_y, x + spec_card_w, cards_y + spec_card_h), radius=26, fill=(255, 255, 255), outline=(222, 225, 236), width=2)
        draw.rounded_rectangle((x, cards_y, x + spec_card_w, cards_y + 9), radius=5, fill=accent)
        draw.text((x + 30, cards_y + 29), label, font=font(round(25 * ui_scale), True), fill=(81, 76, 100))
        value_face = fit_font(value, spec_card_w - 60, round(46 * ui_scale), round(25 * ui_scale), True)
        draw.text((x + 30, cards_y + 65), value, font=value_face, fill=(31, 27, 45))
        sub_face = fit_font(subvalue, spec_card_w - 60, round(21 * ui_scale), 15, False)
        draw.text((x + 30, cards_y + 121), subvalue, font=sub_face, fill=(109, 102, 128))

    if economy and detail_score is not None:
        status_left = f"{text['simplified']} · {text['detail']} {float(detail_score):.0%}"
    elif automatic and detail_score is not None:
        status_left = f"{text['detail']} {float(detail_score):.0%}"
    else:
        status_left = "保留用户指定格数" if locale == "zh" else "User-selected custom grid"
    status_right = f"{text['board']}：{board}" if locale == "zh" else f"{text['board']}: {board}"
    draw.rounded_rectangle((left, status_y, left + content_w, status_y + status_h), radius=20, fill=(230, 232, 243))
    draw.text((left + 28, status_y + 15), status_left, font=font(round(24 * ui_scale), True), fill=(66, 50, 116))
    status_right_face = fit_font(status_right, int(content_w * 0.68), round(24 * ui_scale), 16, True)
    box = draw.textbbox((0, 0), status_right, font=status_right_face)
    draw.text((left + content_w - 28 - (box[2] - box[0]), status_y + 15), status_right, font=status_right_face, fill=(66, 50, 116))

    draw.rounded_rectangle((grid_x - 4, grid_y - 4, grid_x + grid_px_w + 4, grid_y + grid_px_h + 4), radius=4, fill=(255, 255, 255), outline=(32, 28, 45), width=4)
    direct = all(len(code) <= 4 for code in codes)
    cell_labels = codes if direct else [f"{i + 1:02d}" for i in range(len(codes))]
    max_label = max(cell_labels, key=len)
    preferred_cell_font = round(cell * (0.50 if len(max_label) <= 3 else 0.37))
    cell_font = fit_font(max_label, max(4, cell - 6), max(7, preferred_cell_font), 6, True)
    for row in range(grid_h):
        for col in range(grid_w):
            index = int(pattern[row, col])
            if index < 0:
                continue
            x0, y0 = grid_x + col * cell, grid_y + row * cell
            rgb = tuple(int(v) for v in colors[index])
            draw.rectangle((x0, y0, x0 + cell, y0 + cell), fill=rgb)
            ink = (255, 255, 255) if luminance(rgb) < 0.34 else (23, 19, 30)
            centered(x0 + cell / 2, y0 + cell / 2, cell_labels[index], cell_font, ink)

    for pos in range(grid_w + 1):
        if pos in (0, grid_w):
            line_w, color = max(3, round(cell / 10)), (32, 28, 45)
        elif pos % 8 == 0:
            line_w, color = max(2, round(cell / 21)), (101, 94, 118)
        else:
            line_w, color = 1, (204, 204, 216)
        x = grid_x + pos * cell
        draw.line((x, grid_y, x, grid_y + grid_px_h), fill=color, width=line_w)
    for pos in range(grid_h + 1):
        if pos in (0, grid_h):
            line_w, color = max(3, round(cell / 10)), (32, 28, 45)
        elif pos % 8 == 0:
            line_w, color = max(2, round(cell / 21)), (101, 94, 118)
        else:
            line_w, color = 1, (204, 204, 216)
        y = grid_y + pos * cell
        draw.line((grid_x, y, grid_x + grid_px_w, y), fill=color, width=line_w)

    coord_font = font(round(22 * ui_scale), True)
    coord_color = (73, 66, 87)
    for col in range(grid_w):
        if col % 4 == 0 or col == grid_w - 1:
            value = str(col + 1)
            x = grid_x + (col + 0.5) * cell
            centered(x, grid_y - 31, value, coord_font, coord_color)
            centered(x, grid_y + grid_px_h + 34, value, coord_font, coord_color)
    for row in range(grid_h):
        if row % 4 == 0 or row == grid_h - 1:
            value = str(row + 1)
            y = grid_y + (row + 0.5) * cell
            centered(grid_x - 52, y, value, coord_font, coord_color)
            centered(grid_x + grid_px_w + 52, y, value, coord_font, coord_color)

    draw.text((legend_x, grid_y - 108), text["legend"], font=font(round(52 * ui_scale), True), fill=(31, 27, 45))
    draw.text((legend_x, grid_y - 36), text["legend_sub"], font=font(round(25 * ui_scale)), fill=(96, 89, 113))
    for index, (code, rgb, count) in enumerate(zip(codes, colors, counts)):
        x = legend_x
        y = legend_cards_y + index * (legend_card_h + legend_card_gap)
        draw.rounded_rectangle((x, y, x + legend_w, y + legend_card_h), radius=20, fill=(255, 255, 255), outline=(218, 220, 232), width=2)
        color = tuple(int(v) for v in rgb)
        swatch = 108
        draw.rounded_rectangle((x + 18, y + 17, x + 18 + swatch, y + 17 + swatch), radius=17, fill=color)
        ink = (255, 255, 255) if luminance(color) < 0.34 else (24, 20, 30)
        centered(x + 18 + swatch / 2, y + 17 + swatch / 2, cell_labels[index], fit_font(cell_labels[index], swatch - 12, 30, 12, True), ink)
        code_text = f"{palette_name} {code}" if palette_name != "Adaptive" else code
        draw.text((x + 154, y + 14), code_text, font=font(round(34 * ui_scale), True), fill=(35, 30, 47))
        hex_value = "#" + "".join(f"{int(v):02X}" for v in rgb)
        draw.text((x + 154, y + 62), f"HEX  {hex_value}     RGB  {int(rgb[0])}, {int(rgb[1])}, {int(rgb[2])}", font=font(round(23 * ui_scale), True), fill=(94, 87, 112))
        reserve = int(math.ceil(int(count) * (1 + reserve_percent / 100.0) / 10.0) * 10)
        count_text = f"{text['count']}  {int(count):,}{text['beads']}"
        reserve_text = f"{text['reserve']}  {reserve:,}{text['beads']}"
        count_face = font(round(31 * ui_scale), True)
        reserve_face = font(round(24 * ui_scale))
        count_box = draw.textbbox((0, 0), count_text, font=count_face)
        reserve_box = draw.textbbox((0, 0), reserve_text, font=reserve_face)
        draw.text((x + legend_w - 34 - (count_box[2] - count_box[0]), y + 20), count_text, font=count_face, fill=(35, 30, 47))
        draw.text((x + legend_w - 34 - (reserve_box[2] - reserve_box[0]), y + 75), reserve_text, font=reserve_face, fill=(101, 93, 118))
        if not direct:
            draw.text((x + 154, y + 101), f"CELL {cell_labels[index]}", font=font(round(20 * ui_scale), True), fill=(214, 37, 102))

    note_face = fit_font(text["note"], content_w, round(24 * ui_scale), 16)
    draw.text((left, height - 102), text["note"], font=note_face, fill=(96, 88, 112))
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, optimize=True)


def render_chart_variant(
    output: Path,
    crop: Image.Image,
    grid: tuple[int, int],
    selection: dict[str, object],
    args: argparse.Namespace,
    palette_name: str,
    palette_codes: list[str],
    palette_rgb: np.ndarray,
    font_path: Path,
    bold_path: Path,
    max_colors: int | None = None,
) -> dict[str, object]:
    grid_w, grid_h = grid
    rgb_grid, alpha_grid, occupied, subject_size, offsets = prepare_cells_from_crop(
        crop,
        grid_w,
        grid_h,
        args.subject_max_height,
        args.alpha_threshold,
    )
    if not np.any(occupied):
        raise ValueError("Subject vanished after grid fitting; use a larger explicit grid or lower --alpha-threshold")
    pattern, codes, colors, counts = quantize(
        rgb_grid,
        alpha_grid,
        occupied,
        min(max_colors if max_colors is not None else args.max_colors, int(occupied.sum())),
        palette_name,
        palette_codes,
        palette_rgb,
        args.rare_color_min,
        args.seed,
    )
    title = args.title
    if selection.get("variant") == "economy":
        suffix = " · 52格节省豆版" if args.locale == "zh" else " · 52-grid Economy"
        title = f"{title}{suffix}" if title else ("拼豆图纸 · 52格节省豆版" if args.locale == "zh" else "Fuse Bead Pattern · 52-grid Economy")
    render_png(
        output,
        pattern,
        codes,
        colors,
        counts,
        palette_name,
        args.bead_mm,
        args.reserve_percent,
        args.cell_px,
        args.ui_scale,
        args.locale,
        title,
        selection,
        font_path,
        bold_path,
    )
    total = int(counts.sum())
    if total != int((pattern >= 0).sum()):
        raise AssertionError("Legend count does not match occupied cells")
    automatic = selection["mode"] == "auto"
    return {
        "output": str(output.resolve()),
        "grid": [grid_w, grid_h],
        "grid_mode": selection["mode"],
        "market_standard_grid": automatic and grid_w == grid_h and grid_w in AUTO_MARKET_GRIDS,
        "auto_selection": selection,
        "board_setup": board_setup(grid_w, grid_h, args.bead_mm, args.locale, automatic),
        "subject_cells": list(subject_size),
        "subject_offset": list(offsets),
        "bead_mm": args.bead_mm,
        "finished_cm": [round(grid_w * args.bead_mm / 10, 2), round(grid_h * args.bead_mm / 10, 2)],
        "palette": palette_name,
        "colors": len(codes),
        "total_beads": total,
        "codes": codes,
        "counts": [int(v) for v in counts],
    }


def economy_selection(crop: Image.Image, args: argparse.Namespace) -> dict[str, object]:
    metrics = candidate_fidelity(crop, 52, args.subject_max_height, args.alpha_threshold)
    return {
        "mode": "auto",
        "variant": "economy",
        "grid": [52, 52],
        "candidate_grids": [[52, 52]],
        "detail_score": float(metrics["quality"]),
        "detail_target": args.auto_detail_target,
        "fine_edge_density": float(metrics["fine_edge_density"]),
        "at_high_detail_limit": False,
        "reason": "companion 52×52 economy chart requested for lower bead consumption",
    }


def economy_output_path(output: Path, locale: str) -> Path:
    suffix = "_52格节省豆版" if locale == "zh" else "_52grid_economy"
    return output.with_name(f"{output.stem}{suffix}{output.suffix}")


def main() -> None:
    args = parse_args()
    manual_grid = parse_grid(args.grid)
    if args.bead_mm <= 0:
        raise ValueError("--bead-mm must be positive")
    if args.max_colors < 2:
        raise ValueError("--max-colors must be at least 2")
    if args.minimum_max_colors < 2:
        raise ValueError("--minimum-max-colors must be at least 2")
    if args.ui_scale <= 0:
        raise ValueError("--ui-scale must be positive")
    if not args.input.exists():
        raise FileNotFoundError(args.input)

    crop = load_subject_crop(args.input, args.white_threshold)
    if manual_grid is None:
        selection = choose_auto_grid(
            crop,
            args.bead_mm,
            args.subject_max_height,
            args.alpha_threshold,
            args.auto_min_grid,
            args.auto_max_grid,
            args.auto_max_cm,
            args.auto_detail_target,
        )
        grid_w, grid_h = (int(v) for v in selection["grid"])
    else:
        grid_w, grid_h = manual_grid
        selection = {
            "mode": "manual",
            "grid": [grid_w, grid_h],
            "reason": "explicit grid requested by user",
            "detail_score": None,
            "at_high_detail_limit": False,
        }

    palette_name, palette_codes, palette_rgb, source, palette_note = load_palette(args.palette)
    font_path, bold_path = find_fonts(args.font, args.font_bold)
    primary = render_chart_variant(
        args.output,
        crop,
        (grid_w, grid_h),
        selection,
        args,
        palette_name,
        palette_codes,
        palette_rgb,
        font_path,
        bold_path,
    )
    minimum_version = None
    if manual_grid is None and args.include_minimum_version and (grid_w, grid_h) != (52, 52):
        minimum_version = render_chart_variant(
            economy_output_path(args.output, args.locale),
            crop,
            (52, 52),
            economy_selection(crop, args),
            args,
            palette_name,
            palette_codes,
            palette_rgb,
            font_path,
            bold_path,
            min(args.max_colors, args.minimum_max_colors),
        )
    summary = dict(primary)
    summary["palette_source"] = source
    summary["palette_note"] = palette_note
    summary["minimum_52_version"] = minimum_version
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
