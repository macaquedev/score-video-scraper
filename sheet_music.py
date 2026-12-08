#!/usr/bin/env python3
import argparse
import io
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import yt_dlp
from PIL import Image, ImageDraw, ImageFont

from scraper import download_video, extract_unique_frames

DEFAULT_LIBRARY = Path.home() / "Shared" / "Sheet Music"
INVALID_FILENAME_CHARS = '<>:"/\\|?*'


def cmd_info(args):
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(args.url, download=False)
    description = info.get("description") or ""
    print(json.dumps({
        "title": info.get("title"),
        "uploader": info.get("uploader"),
        "channel": info.get("channel"),
        "duration": info.get("duration"),
        "width": info.get("width"),
        "height": info.get("height"),
        "chapters": [
            {"start": c.get("start_time"), "end": c.get("end_time"), "title": c.get("title")}
            for c in info.get("chapters") or []
        ],
        "description": description[:1500],
    }, indent=2, ensure_ascii=False))


def frame_paths(frames_dir):
    return sorted(Path(frames_dir).glob("frame_*.png"))


def cmd_extract(args):
    workdir = Path(args.workdir)
    frames_dir = workdir / "frames"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    workdir.mkdir(parents=True, exist_ok=True)
    video = workdir / "video.mp4"
    if not video.exists() or args.redownload:
        download_video(args.url, str(video))
    interval = None if args.interval == 0 else args.interval
    extract_unique_frames(str(video), str(frames_dir), args.threshold, interval, args.start, args.end)
    summarize(frames_dir)


def summarize(frames_dir):
    paths = frame_paths(frames_dir)
    sizes = []
    for p in paths:
        with Image.open(p) as img:
            sizes.append(img.size)
    print(json.dumps({
        "frames_dir": str(frames_dir),
        "count": len(paths),
        "sizes": {p.name: f"{w}x{h}" for p, (w, h) in zip(paths, sizes)},
    }, indent=2))


def cmd_sheet(args):
    paths = frame_paths(args.frames_dir)
    if not paths:
        sys.exit(f"No frames in {args.frames_dir}")
    start = args.offset
    chunk = paths[start:start + args.per_sheet]
    cols = args.cols
    rows = math.ceil(len(chunk) / cols)
    cell_w = args.cell_width
    thumbs = []
    sizes = []
    for p in chunk:
        img = Image.open(p).convert("RGB")
        sizes.append(img.size)
        scale = cell_w / img.width
        thumbs.append(img.resize((cell_w, max(1, int(img.height * scale)))))
    label_h = 22
    cell_h = max(t.height for t in thumbs) + label_h
    sheet = Image.new("RGB", (cols * (cell_w + 10) + 10, rows * (cell_h + 10) + 10), (128, 128, 128))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 16)
    except OSError:
        font = ImageFont.load_default()
    for i, (t, (w, h)) in enumerate(zip(thumbs, sizes)):
        x = 10 + (i % cols) * (cell_w + 10)
        y = 10 + (i // cols) * (cell_h + 10)
        draw.text((x, y), f"#{start + i}  {w}x{h}", fill=(255, 255, 0), font=font)
        sheet.paste(t, (x, y + label_h))
    out = Path(args.output)
    sheet.save(out)
    remaining = len(paths) - (start + len(chunk))
    print(f"Wrote {out} (frames {start}-{start + len(chunk) - 1} of {len(paths)}; {remaining} remaining)")


def cmd_bounds(args):
    paths = frame_paths(args.frames_dir)
    results = {}
    for i, p in enumerate(paths):
        gray = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        h, w = gray.shape
        ink = gray < args.ink_threshold
        rows = np.where(ink.any(axis=1))[0]
        cols = np.where(ink.any(axis=0))[0]
        if rows.size == 0:
            results[i] = {"size": f"{w}x{h}", "content": None}
            continue
        results[i] = {
            "size": f"{w}x{h}",
            "margins": {
                "top": int(rows[0]), "bottom": int(h - 1 - rows[-1]),
                "left": int(cols[0]), "right": int(w - 1 - cols[-1]),
            },
        }
    for i, r in results.items():
        print(i, json.dumps(r))


def parse_indices(spec):
    result = set()
    if not spec:
        return result
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            result.update(range(int(a), int(b) + 1))
        elif part:
            result.add(int(part))
    return result


def flatten_background(image, white_point=215, black_point=60):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    column_paper = np.maximum(np.percentile(gray, 90, axis=0), 1).astype(np.float32)
    gray = np.clip(gray.astype(np.float32) * 255 / column_paper[None, :], 0, 255).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (31, 31))
    background = cv2.medianBlur(cv2.dilate(gray, kernel), 51)
    normalized = cv2.divide(gray, background, scale=255)
    stretched = (normalized.astype(np.float32) - black_point) * 255 / (white_point - black_point)
    cleaned = np.clip(stretched, 0, 255).astype(np.uint8)
    return whiten_edge_lines(cleaned)


def whiten_edge_lines(gray, strip_fraction=0.04, max_thickness=30, min_length_fraction=0.15, min_fill=0.5, dark_level=245):
    h, w = gray.shape
    strip_x, strip_y = int(w * strip_fraction), int(h * strip_fraction)
    count, labels, stats, _ = cv2.connectedComponentsWithStats((gray < dark_level).astype(np.uint8), connectivity=8)
    for i in range(1, count):
        x, y, cw, ch, area = stats[i]
        solid = area >= min_fill * cw * ch
        in_side = x + cw <= strip_x or x >= w - strip_x
        in_end = y + ch <= strip_y or y >= h - strip_y
        vertical_line = in_side and cw <= max_thickness and ch >= max(h * min_length_fraction, 6 * cw)
        horizontal_line = in_end and ch <= max_thickness and cw >= max(w * min_length_fraction, 6 * ch)
        if solid and (vertical_line or horizontal_line):
            gray[labels == i] = 255
    return gray


def staff_spacing(gray, max_spacing=80, ink_threshold=225):
    dark = gray < ink_threshold
    border = np.zeros((1, dark.shape[1]), bool)
    edges = np.diff(np.vstack([border, dark, border]).astype(np.int8), axis=0)
    columns = range(0, dark.shape[1], 2)
    runs = []
    for col in columns:
        starts = np.flatnonzero(edges[:, col] == 1)
        ends = np.flatnonzero(edges[:, col] == -1)
        runs.append((starts, ends - starts))
    lengths = np.concatenate([r[1] for r in runs])
    if lengths.size == 0:
        return None
    thickness = int(np.bincount(lengths).argmax())
    hist = np.zeros(max_spacing + 1)
    for starts, lens in runs:
        thin = lens <= thickness + 1
        pair = thin[:-1] & thin[1:]
        gaps = np.diff(starts)[pair]
        np.add.at(hist, gaps[gaps <= max_spacing], 1)
    hist[:thickness + 3] = 0
    if not hist.any():
        return None
    k = int(np.argmax(np.convolve(hist, np.ones(3), mode="same")))
    lo, hi = max(k - 1, 0), k + 2
    return float(np.dot(np.arange(lo, hi), hist[lo:hi]) / hist[lo:hi].sum())


def ink_bbox(gray, ink_threshold=160, min_area=20, margin=12):
    count, _, stats, _ = cv2.connectedComponentsWithStats((gray < ink_threshold).astype(np.uint8), connectivity=8)
    boxes = [s for s in stats[1:] if s[4] >= min_area]
    if not boxes:
        return 0, 0, gray.shape[1], gray.shape[0]
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    h, w = gray.shape
    return max(x0 - margin, 0), max(y0 - margin, 0), min(x1 + margin, w), min(y1 + margin, h)


def apply_crop(image, crop):
    h, w = image.shape[:2]
    return image[crop["top"]:h - crop["bottom"], crop["left"]:w - crop["right"]]


def staff_extent(gray, spacing):
    dark = (gray < 225).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(int(8 * spacing), 20), 1))
    coverage = cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel).sum(axis=0)
    used = coverage[coverage > 0]
    if used.size == 0:
        return None
    cols = np.flatnonzero(coverage >= 0.5 * np.median(used))
    return int(cols.min()), int(cols.max())


def system_cuts(gray, spacing, min_area=12, min_band=1.2, min_system=26):
    ink = (gray < 200).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    keep = np.zeros(count, bool)
    keep[1:] = stats[1:, 4] >= min_area
    inked = keep[labels].any(axis=1)
    height = len(inked)
    cuts = [0]
    blank = np.flatnonzero(~inked)
    if blank.size:
        for band in np.split(blank, np.flatnonzero(np.diff(blank) > 1) + 1):
            if band[0] > 0 and band[-1] < height - 1 and len(band) >= min_band * spacing:
                cuts.append(int(band[len(band) // 2]))
    cuts.append(height)
    chunks = list(zip(cuts, cuts[1:]))
    big = [(b - a) >= min_system * spacing for a, b in chunks]
    if not any(big):
        return [(0, height)]
    first = big.index(True)
    merged = [[chunks[0][0], chunks[first][1]]]
    for (a, b), is_big in zip(chunks[first + 1:], big[first + 1:]):
        if is_big:
            merged.append([a, b])
        else:
            merged[-1][1] = b
    return [tuple(m) for m in merged]


def prepare_blocks(images, grays, normalize, split_systems=True):
    spacings = [staff_spacing(g) for g in grays] if normalize else [None] * len(grays)
    found = [s for s in spacings if s]
    target = float(np.median(found)) if found else None
    blocks = []
    for pos, (img, gray, spacing) in enumerate(zip(images, grays, spacings)):
        x0, _, x1, _ = ink_bbox(gray)
        extent = staff_extent(gray, spacing) if spacing else None
        left, right = extent if extent else (x0, x1)
        factor = target / spacing if spacing else 1.0
        spans = system_cuts(gray, spacing) if split_systems and spacing else [(0, gray.shape[0])]
        for top, bottom in spans:
            _, y0, _, y1 = ink_bbox(gray[top:bottom, x0:x1])
            piece = img[top + y0:top + y1, x0:x1]
            if abs(factor - 1) > 0.01:
                interp = cv2.INTER_AREA if factor < 1 else cv2.INTER_CUBIC
                piece = cv2.resize(piece, None, fx=factor, fy=factor, interpolation=interp)
            blocks.append({
                "image": piece,
                "frame": pos,
                "staff_left": (left - x0) * factor,
                "staff_right": (right - x0) * factor,
            })
    return blocks


def paginate(heights, usable, min_gap, forced_breaks):
    pages, page, used = [], [], 0.0
    for i, h in enumerate(heights):
        needed = h + (min_gap if page else 0)
        if page and used + needed > usable:
            pages.append(page)
            page, used = [], 0.0
            needed = h
        page.append(i)
        used += needed
        if i in forced_breaks:
            pages.append(page)
            page, used = [], 0.0
    if page:
        pages.append(page)
    return pages


def render_pdf(blocks, output, orientation, forced_breaks, jpeg_quality, page_numbers=True, systems_per_page=4):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    page_w, page_h = A4 if orientation == "portrait" else A4[::-1]
    margin_x, margin_top, margin_bottom = 34.0, 34.0, 40.0
    usable_w = page_w - 2 * margin_x
    usable_h = page_h - margin_top - margin_bottom
    pad_left = max(b["staff_left"] for b in blocks)
    pad_right = max(b["image"].shape[1] - b["staff_right"] for b in blocks)
    staff_width = max(b["staff_right"] - b["staff_left"] for b in blocks)
    scale = usable_w / (pad_left + staff_width + pad_right)
    min_gap = 10.0
    typical = float(np.percentile([b["image"].shape[0] for b in blocks], 80))
    for per_page in range(systems_per_page, 0, -1):
        fit = (usable_h - (per_page - 1) * min_gap) / (per_page * typical)
        if fit >= 0.8 * scale:
            scale = min(scale, fit)
            break
    tallest = max(b["image"].shape[0] for b in blocks) * scale
    if tallest > usable_h:
        scale *= usable_h / tallest
    heights = [b["image"].shape[0] * scale for b in blocks]
    origin_x = margin_x + (usable_w - (pad_left + staff_width + pad_right) * scale) / 2
    pages = paginate(heights, usable_h, min_gap, forced_breaks)
    natural_gaps = []
    c = canvas.Canvas(output, pagesize=(page_w, page_h))
    for number, page in enumerate(pages, 1):
        content = sum(heights[i] for i in page)
        is_last = number == len(pages) or page[-1] in forced_breaks
        if len(page) > 1 and not is_last:
            gap = (usable_h - content) / (len(page) - 1)
            natural_gaps.append(gap)
        else:
            gap = min(np.median(natural_gaps), 3 * min_gap) if natural_gaps else 2 * min_gap
            if len(page) > 1 and content + gap * (len(page) - 1) > usable_h:
                gap = (usable_h - content) / (len(page) - 1)
        y = page_h - margin_top
        for i in page:
            block = blocks[i]
            h_px, w_px = block["image"].shape[:2]
            y -= heights[i]
            ok, buf = cv2.imencode(".jpg", block["image"], [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
            x = origin_x + (pad_left - block["staff_left"]) * scale
            c.drawImage(ImageReader(io.BytesIO(buf.tobytes())), x, y, width=w_px * scale, height=heights[i])
            y -= gap
        if page_numbers and number > 1:
            c.setFont("Times-Roman", 10)
            c.drawCentredString(page_w / 2, margin_bottom / 2, str(number))
        c.showPage()
    c.save()
    print(f"PDF created: {output} ({len(pages)} pages)")


def cmd_pdf(args):
    paths = frame_paths(args.frames_dir)
    drop = parse_indices(args.drop)
    break_after = parse_indices(args.break_after)
    kept = [(i, p) for i, p in enumerate(paths) if i not in drop]
    if not kept:
        sys.exit("No frames left after dropping")
    crop = dict(zip(("top", "bottom", "left", "right"), (int(v) for v in args.crop.split(","))))
    forced_breaks = {pos for pos, (orig, _) in enumerate(kept) if orig in break_after}
    images, grays = [], []
    for _, p in kept:
        raw = apply_crop(cv2.imread(str(p)), crop)
        cleaned = flatten_background(raw)
        images.append(raw if args.no_clean else cleaned)
        grays.append(cleaned)
    blocks = prepare_blocks(images, grays, not args.no_normalize, not args.no_split)
    last_block = {b["frame"]: i for i, b in enumerate(blocks)}
    block_breaks = {last_block[f] for f in forced_breaks if f in last_block}
    render_pdf(blocks, args.output, args.orientation, block_breaks, args.quality, not args.no_page_numbers, args.systems_per_page)


def sanitize(name):
    cleaned = "".join("-" if c in INVALID_FILENAME_CHARS else c for c in name).strip().strip(".")
    return " ".join(cleaned.split())


def cmd_publish(args):
    src = Path(args.pdf)
    library = Path(args.library).expanduser()
    library.mkdir(parents=True, exist_ok=True)
    stem = sanitize(args.name.removesuffix(".pdf"))
    dest = library / f"{stem}.pdf"
    n = 2
    while dest.exists() and not args.overwrite:
        dest = library / f"{stem} ({n}).pdf"
        n += 1
    shutil.copy(src, dest)
    print(f"Saved: {dest}")
    if not args.no_open:
        subprocess.Popen(
            ["sioyek", str(dest)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        print("Opened in sioyek")


def main():
    parser = argparse.ArgumentParser(description="Non-interactive sheet music pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("info", help="Print video metadata as JSON")
    p.add_argument("url")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("extract", help="Download video and extract unique frames into WORKDIR/frames")
    p.add_argument("url")
    p.add_argument("--workdir", required=True)
    p.add_argument("--threshold", type=float, default=0.95)
    p.add_argument("--interval", type=float, default=1.5)
    p.add_argument("--start", type=float)
    p.add_argument("--end", type=float)
    p.add_argument("--redownload", action="store_true")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("sheet", help="Render a labelled contact sheet of frames")
    p.add_argument("frames_dir")
    p.add_argument("--output", required=True)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--per-sheet", type=int, default=24)
    p.add_argument("--cols", type=int, default=3)
    p.add_argument("--cell-width", type=int, default=420)
    p.set_defaults(func=cmd_sheet)

    p = sub.add_parser("bounds", help="Report per-frame margins around dark content")
    p.add_argument("frames_dir")
    p.add_argument("--ink-threshold", type=int, default=160)
    p.set_defaults(func=cmd_bounds)

    p = sub.add_parser("pdf", help="Build a PDF from frames")
    p.add_argument("frames_dir")
    p.add_argument("--output", required=True)
    p.add_argument("--orientation", choices=["portrait", "landscape"], default="portrait")
    p.add_argument("--crop", default="0,0,0,0", help="top,bottom,left,right pixels")
    p.add_argument("--drop", default="", help="Frame indices to omit, e.g. 0,1,40-42")
    p.add_argument("--break-after", default="", help="Frame indices (original numbering) to end a page after")
    p.add_argument("--quality", type=int, default=85, help="JPEG quality for embedded images")
    p.add_argument("--no-clean", action="store_true", help="Skip background flattening (scan shadows, yellowed paper)")
    p.add_argument("--no-normalize", action="store_true", help="Keep each frame's own scale instead of matching staff sizes")
    p.add_argument("--no-page-numbers", action="store_true")
    p.add_argument("--systems-per-page", type=int, default=4, help="Shrink up to 20%% so this many typical systems fit on a page")
    p.add_argument("--no-split", action="store_true", help="Keep frames whole instead of splitting them into systems")
    p.set_defaults(func=cmd_pdf)

    p = sub.add_parser("publish", help="Copy PDF into the library and open it in sioyek")
    p.add_argument("pdf")
    p.add_argument("--name", required=True, help='e.g. "Vierne - Carillon de Westminster"')
    p.add_argument("--library", default=str(DEFAULT_LIBRARY))
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--no-open", action="store_true")
    p.set_defaults(func=cmd_publish)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
