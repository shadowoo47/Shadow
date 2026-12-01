"""Tools/OCR — fully local text extraction from images (Tesseract + adaptive
image processing).

Isolation rules (Prompt 2, Task A):
  - This tool never imports from NLUI, never makes network calls, never
    downloads anything, and never stores images (processing is in-memory;
    the image bytes are streamed to the tesseract process over stdin).
  - Language data lives in a configurable data directory supplied by the
    backend adapter (the project's central Models/ store); the tool only
    reads from it.
  - Resource limits are enforced here: bounded input size, bounded working
    image size, one job at a time is enforced by the adapter, per-request
    timeout, and the engine subprocess runs at reduced priority.

Engine choice: Tesseract. A classic OCR engine with no separate AI model
to manage (its language traineddata files are data, not neural weights),
CPU-only, single-threaded by design (no internal oversubscription to
throttle), and predictable on the target hardware class (Ryzen 5700U,
16 GB, CPU-only). The adaptive pipeline below is what makes it usable on
SHADOW's own dark UI captures and terminal screenshots.
"""

from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------- constants
MAX_INPUT_BYTES = 15 * 1024 * 1024      # 15 MB upload ceiling
MAX_WORK_SIDE = 4096                    # hard cap on the working image (px)
TARGET_WIDTH = 2400                     # ~300-dpi equivalent for typical captures
MIN_UPSCALE_WIDTH = 1200                # below this, upscale so small text is legible
MAX_UPSCALE_FACTOR = 3.0
CONFIDENCE_RETRY_THRESHOLD = 0.65       # below this, try enhanced variants
MAX_VARIANTS = 3                        # bounded search: baseline + at most 3
DEFAULT_TIMEOUT_S = 60.0
NICE_LEVEL = 10                         # reduced priority vs the voice loop

DOCS_LINK = "https://tesseract-ocr.github.io/tessdoc/Installation.html"

#: Content type -> tesseract page segmentation mode.
PSM_BY_CONTENT = {
    "terminal": 6,    # uniform block of text; keeps line structure
    "ui": 11,         # sparse text of any size (buttons, badges, banners)
    "document": 3,    # fully automatic, up to layout analysis
}

#: Box-drawing / block characters OCR engines mangle into garbage letters.
_BOX_CHARS = re.compile(
    "[\u2500-\u257f\u2580-\u259f\u25a0-\u25cf\u2e3a-\u2e3b]"
)
_C1 = re.compile("[\x80-\x9f]")

# ---------------------------------------------------------------- data model


@dataclass
class OcrOptions:
    content_type: str = "auto"          # auto | terminal | ui | document
    language: str = "eng"
    include_boxes: bool = False
    preprocessing: str = "auto"         # auto | none
    timeout_s: float = DEFAULT_TIMEOUT_S
    tessdata_dir: str | None = None     # supplied by the backend adapter


@dataclass
class LineResult:
    text: str
    conf: float                         # 0..1 (weighted mean of word confs)
    box: list[int] | None = None        # [x, y, w, h] when include_boxes


@dataclass
class OcrResult:
    ok: bool
    text: str = ""
    lines: list[LineResult] = field(default_factory=list)
    overall_conf: float = 0.0
    content_type: str = "auto"
    variant: str = "baseline"
    steps: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "text": self.text,
            "lines": [
                {"text": l.text, "conf": round(l.conf, 3), "box": l.box}
                for l in self.lines
            ],
            "overall_conf": round(self.overall_conf, 3),
            "content_type": self.content_type,
            "variant": self.variant,
            "steps": self.steps,
            "timings": {k: round(v, 3) for k, v in self.timings.items()},
            "warnings": self.warnings,
            "message": self.message,
        }


# ---------------------------------------------------------------- preflight


def _candidate_paths() -> list[str]:
    base = [
        "tesseract",
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
        "/opt/homebrew/bin/tesseract",
    ]
    if sys.platform == "win32":
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(env)
            if root:
                base.append(str(Path(root) / "Tesseract-OCR" / "tesseract.exe"))
        local = os.environ.get("LOCALAPPDATA")
        if local:
            base.append(str(Path(local) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))
    return base


def detect_engine(tessdata_dir: str | None = None, force_refresh: bool = False) -> dict[str, Any]:
    """Locate the tesseract executable; version + installed languages.

    No auto-install: when missing, the caller shows the official
    documentation link and a Retry path (mirrors the Claude Code preflight).
    """
    if force_refresh:
        _engine_cache.clear()
    hit = _engine_cache.get(tessdata_dir)
    if hit:
        return dict(hit)

    path = None
    for cand in _candidate_paths():
        if shutil.which(cand) or (Path(cand).is_file() and os.access(cand, os.X_OK)):
            path = shutil.which(cand) or cand
            break

    result: dict[str, Any] = {
        "found": bool(path),
        "path": path,
        "version": None,
        "languages": [],
        "tessdata_dir": tessdata_dir,
        "docs_link": DOCS_LINK,
        "error": None,
    }
    if path:
        try:
            out = subprocess.run(
                [path, "--version"], capture_output=True, text=True, timeout=15
            ).stdout or ""
            result["version"] = out.splitlines()[0].strip() if out.strip() else None
        except Exception as exc:  # noqa: BLE001
            result["error"] = f"tesseract --version failed: {exc}"
        try:
            args = [path, "--list-langs"]
            if tessdata_dir:
                args += ["--tessdata-dir", tessdata_dir]
            out = subprocess.run(args, capture_output=True, text=True, timeout=15)
            text = (out.stdout or "") + (out.stderr or "")
            lines = [ln.strip() for ln in text.splitlines()]
            start = next((i for i, ln in enumerate(lines) if "List of available" in ln), None)
            result["languages"] = [
                ln.strip() for ln in lines[start + 1:] if ln.strip() and not ln.startswith("Tesseract")
            ] if start is not None else []
        except Exception as exc:  # noqa: BLE001
            result["error"] = result["error"] or f"tesseract --list-langs failed: {exc}"
    else:
        result["error"] = (
            "Tesseract is not installed on this machine. Install it using the official "
            "instructions, then use Retry. Nothing is installed automatically."
        )

    _engine_cache[tessdata_dir] = result
    return dict(result)


_engine_cache: dict[str | None, dict[str, Any]] = {}


# ------------------------------------------------------------- image pipeline


def _lower_priority_posix() -> None:  # pragma: no cover - trivial
    try:
        os.nice(NICE_LEVEL)
    except Exception:  # noqa: BLE001
        pass


def _run_tesseract(engine: str, png_bytes: bytes, psm: int, language: str,
                   tessdata_dir: str | None, timeout_s: float) -> tuple[str, float]:
    """Run tesseract over stdin (no temp file); returns (tsv, elapsed).

    Argument order matters: every --option must come BEFORE the trailing
    ``tsv`` config word. Tesseract's legacy parser treats anything after a
    config word as parameters for that config, so a --tessdata-dir placed
    after ``tsv`` is silently ignored.
    """
    args = [engine, "stdin", "stdout", "--psm", str(psm), "-l", language]
    if tessdata_dir:
        args += ["--tessdata-dir", tessdata_dir]
    args += ["tsv"]
    started = time.monotonic()
    kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["preexec_fn"] = _lower_priority_posix
    proc = subprocess.Popen(args, **kwargs)
    try:
        if sys.platform == "win32":
            try:
                import ctypes

                # BELOW_NORMAL_PRIORITY_CLASS — keeps the CPU for the voice loop.
                ctypes.windll.kernel32.SetPriorityClass(
                    proc.handle, 0x00004000
                )
            except Exception:  # noqa: BLE001
                pass
        out, err = proc.communicate(input=png_bytes, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise TimeoutError(f"tesseract timed out after {timeout_s:.0f}s")
    elapsed = time.monotonic() - started
    err_text = (err.decode("utf-8", "replace") or "").strip()
    if proc.returncode not in (0, 1):  # 1 = page(s) produced no text
        raise RuntimeError(f"tesseract failed (rc={proc.returncode}): {err_text[:300]}")
    # rc 1 is also used for fatal init errors (e.g. a language file that
    # cannot be loaded) — those must surface, not masquerade as "no text".
    if proc.returncode == 1 and any(
        marker in err_text
        for marker in (
            "Failed loading language",
            "Error opening data file",
            "Couldn't load",
            "could not load",
            "No language model found",
        )
    ):
        raise RuntimeError(f"tesseract failed to initialize: {err_text[:300]}")
    return out.decode("utf-8", "replace"), elapsed


def _png_bytes(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _load_normalized(data: bytes) -> tuple:
    """EXIF orientation, alpha flattening, grayscale. Returns (img, steps, warnings)."""
    from PIL import Image, ImageOps

    warnings: list[str] = []
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)  # correct orientation from metadata
    if img.mode in ("RGBA", "LA", "PA"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        img = bg.convert("RGBA").paste(img, mask=img.split()[-1])
    elif img.mode == "P":
        img = img.convert("RGBA" if "transparency" in img.info else "RGB")
        if img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            img = bg.convert("RGBA").paste(img, mask=img.split()[-1])
    elif img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    steps: list[str] = []
    if img.mode != "L":
        img = img.convert("L")
        steps.append("grayscale")
    return img, steps, warnings


def _normalize_scale(img):
    """Scale small text up to a readable size; cap huge images (memory bound)."""
    from PIL import Image

    w, h = img.size
    cap = max(w, h)
    if cap > MAX_WORK_SIDE:
        f = MAX_WORK_SIDE / cap
        return img.resize((max(1, int(w * f)), max(1, int(h * f))), Image.LANCZOS)
    if w < MIN_UPSCALE_WIDTH:
        f = min(MAX_UPSCALE_FACTOR, TARGET_WIDTH / max(w, 1))
        if f > 1.02:
            return img.resize((int(w * f), int(h * f)), Image.LANCZOS)
    return img


def _measure(img) -> dict[str, float]:
    """Cheap statistics that drive the adaptive choices."""
    import numpy as np

    a = np.asarray(img, dtype=np.float32)
    mean = float(a.mean())
    std = float(a.std())
    # Local background unevenness: std of per-block means (8x8 blocks).
    h, w = a.shape
    bh = max(8, h // 16)
    bw = max(8, w // 16)
    padded = a[: (h // bh) * bh, :(w // bw) * bw].reshape(h // bh, bh, w // bw, bw)
    block_means = padded.mean(axis=(1, 3))
    uneven = float(block_means.std())
    # Blur: variance of the Laplacian.
    lap = np.zeros_like(a)
    lap[1:-1, 1:-1] = (
        4 * a[1:-1, 1:-1] - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:]
    )
    blur = float(lap.var())
    # Bright-pixel share (text ink after polarity is unknown).
    ink = float((a > 128).mean())
    return {"mean": mean, "std": std, "uneven": uneven, "blur": blur, "ink": ink}


def _polarity_normalize(img, m, steps: list[str]):
    """Dark text on light background (what OCR engines read best)."""
    if m["mean"] < 127:
        import numpy as np

        from PIL import ImageOps

        img = ImageOps.invert(img)
        steps.append("polarity-invert")
        m = dict(m, mean=255 - m["mean"], ink=1 - m["ink"])
    return img, m


def _histogram_stretch(img, lo_pct: float = 1.0, hi_pct: float = 99.0):
    import numpy as np

    from PIL import Image

    a = np.asarray(img, dtype=np.uint8)
    lo = int(np.percentile(a, lo_pct))
    hi = int(np.percentile(a, hi_pct))
    if hi - lo < 8:
        return img
    a = np.clip((a.astype(np.int32) - lo) * 255 // max(1, hi - lo), 0, 255).astype(np.uint8)
    return Image.fromarray(a, mode="L")


def _otsu(img):
    import numpy as np

    from PIL import Image

    a = np.asarray(img, dtype=np.uint8)
    hist = np.bincount(a.ravel(), minlength=256).astype(np.float64)
    total = a.size
    sum_total = float(np.dot(np.arange(256), hist))
    w0 = np.cumsum(hist)
    s0 = np.cumsum(hist * np.arange(256))
    w1 = total - w0
    with np.errstate(divide="ignore", invalid="ignore"):
        mu0 = np.where(w0 > 0, s0 / np.maximum(w0, 1), 0)
        mu1 = np.where(w1 > 0, (sum_total - s0) / np.maximum(w1, 1), 0)
        var_between = w0 * w1 * (mu0 - mu1) ** 2
    valid = (w0 > 0) & (w1 > 0)
    if not valid.any():
        return Image.fromarray((a < 128).astype(np.uint8) * 255, mode="L")
    t = int(np.argmax(np.where(valid, var_between, -1)))
    return Image.fromarray((a > t).astype(np.uint8) * 255, mode="L")


def _box_blur(a, window: int):
    """Box blur via integral image (no scipy dependency; fast and exact)."""
    import numpy as np

    p = window // 2
    ap = np.pad(a, p, mode="edge")
    II = np.zeros((ap.shape[0] + 1, ap.shape[1] + 1), dtype=np.float64)
    II[1:, 1:] = ap.cumsum(axis=0).cumsum(axis=1)
    h, w = a.shape
    local = (
        II[window: window + h, window: window + w]
        - II[0: h, window: window + w]
        - II[window: window + h, 0: w]
        + II[0: h, 0: w]
    )
    return local / (window * window)


def _adaptive_binarize(img, m):
    """Local-mean threshold: robust to uneven lighting."""
    import numpy as np

    from PIL import Image

    a = np.asarray(img, dtype=np.float32)
    window = max(31, min(img.size) // 24)
    if window % 2 == 0:
        window += 1
    la = _box_blur(a, window)
    offset = 8.0 + min(24.0, 0.12 * m.get("std", 40.0))
    out = np.where(a > la - offset, 255, 0).astype(np.uint8)
    return Image.fromarray(out, mode="L")


def _estimate_skew(bw_img, max_angle: float = 7.5) -> float:
    """Projection-profile skew estimate on a downsampled copy (cheap)."""
    import numpy as np

    from PIL import Image

    small = bw_img
    if max(small.size) > 900:
        f = 900.0 / max(small.size)
        small = small.resize((max(1, int(small.width * f)), max(1, int(small.height * f))), Image.LANCZOS)
    a = np.asarray(small, dtype=np.float32) / 255.0
    best_angle, best_score = 0.0, -1.0
    for angle_10 in range(-int(max_angle * 2), int(max_angle * 2) + 1, 1):
        ang = angle_10 / 2.0
        if ang == 0:
            rotated = a
        else:
            rotated = np.asarray(
                small.rotate(ang, resample=Image.BILINEAR, fillcolor=255), dtype=np.float32
            ) / 255.0
        row_sums = rotated.sum(axis=1)
        score = float(row_sums.var())
        if score > best_score:
            best_score, best_angle = score, ang
    return best_angle


def _deskew(img, m, steps: list[str]):
    from PIL import Image

    bw = _otsu(img)
    angle = _estimate_skew(bw)
    if abs(angle) >= 0.4:
        img = img.rotate(-angle, resample=Image.BILINEAR, expand=False, fillcolor=255)
        steps.append(f"deskew({angle:+.1f})")
    return img


def _detect_content_type(img, m) -> str:
    """Heuristic auto-detection; the caller can always override."""
    w, h = img.size
    # Terminal: high contrast, fairly uniform background, landscape-ish,
    # moderate ink coverage in thin horizontal runs.
    if m["std"] > 55 and m["uneven"] < 26 and m["ink"] > 0.02 and w >= h * 0.8:
        return "terminal"
    # UI: sparse ink (mostly background) or very small image.
    if m["ink"] < 0.03 or max(w, h) < 700:
        return "ui"
    return "document"


def _build_variants(img, m):
    """At most MAX_VARIANTS enhanced variants, each with its step labels."""
    from PIL import ImageFilter

    variants = []
    # v1: global (Otsu) binarization
    variants.append(("binarize-global", _otsu(img), ["binarize-global"]))
    # v2: adaptive binarization (uneven light) + deskew
    v2 = _adaptive_binarize(img, m)
    v2 = _deskew(v2, m, [])
    variants.append(("binarize-adaptive+deskew", v2, ["binarize-adaptive", "deskew"]))
    # v3: denoise, stronger stretch, sharpen, then binarization (blurry captures)
    v3 = img.filter(ImageFilter.MedianFilter(3))
    v3 = _histogram_stretch(v3, 0.5, 99.5)
    v3 = v3.filter(ImageFilter.UnsharpMask(radius=2, percent=90, threshold=2))
    variants.append(
        ("denoise+stretch+sharpen+binarize", _otsu(v3), ["denoise", "stretch", "sharpen", "binarize-global"])
    )
    return variants[:MAX_VARIANTS]


# ------------------------------------------------------------------- tsv parse


def _parse_tsv(tsv: str, include_boxes: bool) -> tuple[str, list[LineResult], float]:
    rows = tsv.splitlines()
    if not rows:
        return "", [], 0.0
    header = rows[0].split("\t")

    def col(name):
        return header.index(name) if name in header else None

    i_left, i_top, i_w, i_h = col("left"), col("top"), col("width"), col("height")
    i_conf, i_text, i_line, i_block = col("conf"), col("text"), col("line_num"), col("block_num")

    lines: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for row in rows[1:]:
        parts = row.split("\t")
        if len(parts) < 12:
            continue
        try:
            conf = float(parts[i_conf])
        except (ValueError, TypeError):
            continue
        text = parts[i_text]
        if conf < 0 or not text.strip():
            continue  # non-word cells (inter-word gaps) — the join adds spaces
        key = (parts[i_block], parts[i_line])
        if key not in lines:
            lines[key] = []
            order.append(key)
        box = None
        if include_boxes and None not in (i_left, i_top, i_w, i_h):
            box = [int(parts[i_left]), int(parts[i_top]), int(parts[i_w]), int(parts[i_h])]
        lines[key].append({"conf": conf, "text": text, "box": box})

    out_lines: list[LineResult] = []
    total_w, total_c = 0, 0.0
    for key in order:
        words = lines[key]
        if not words:
            continue
        text = " ".join(w["text"] for w in words)
        if not text.strip():
            out_lines.append(LineResult(text="", conf=0.0))
            continue
        confs = [w["conf"] for w in words if w["conf"] >= 0]
        line_conf = (sum(confs) / len(confs)) if confs else 0.0
        box = None
        if include_boxes:
            boxes = [w["box"] for w in words if w["box"]]
            if boxes:
                x0 = min(b[0] for b in boxes)
                y0 = min(b[1] for b in boxes)
                x1 = max(b[0] + b[2] for b in boxes)
                y1 = max(b[1] + b[3] for b in boxes)
                box = [x0, y0, x1 - x0, y1 - y0]
        out_lines.append(LineResult(text=text, conf=line_conf, box=box))
        weight = max(1, len(text))
        total_w += weight
        total_c += line_conf * weight
    full_text = "\n".join(l.text for l in out_lines)
    overall = (total_c / total_w) / 100.0 if total_w else 0.0
    return full_text, out_lines, overall


#: Dash/box/bar glyphs that OCR emits for terminal divider lines.
_DIVIDER_GLYPHS = set("─━┄┅╍┈┉—–-|│┃┆╎┊┍┎┖┗┏┐┌└├┤┬┴┼█▌▐░▒▓_")


def _is_divider_line(s: str) -> bool:
    """A line made only of divider glyphs/spaces is a box-drawing rule."""
    meaningful = [c for c in s if not c.isspace()]
    return bool(meaningful) and all(c in _DIVIDER_GLYPHS for c in meaningful)


def _postprocess_terminal(text: str, lines: list[LineResult]) -> str:
    """Drop box-drawing noise (it mangles into garbage letters), keep indentation."""

    def clean_line(s: str) -> str:
        s = _BOX_CHARS.sub("", s)
        s = _C1.sub("", s)
        if _is_divider_line(s):
            return ""  # divider rule -> drop entirely
        # Border runs that bleed into a content line (4+ edge glyphs).
        s = re.sub(r"^[—–\-_|]{4,}\s*", "", s)
        s = re.sub(r"\s*[—–\-_|]{4,}$", "", s)
        return s

    out_lines = [clean_line(ln.text) for ln in lines]
    for i, ln in enumerate(lines):
        ln.text = out_lines[i]
    return "\n".join(out_lines)


# --------------------------------------------------------------------- extract


def extract(image_bytes: bytes, options: OcrOptions | None = None) -> OcrResult:
    """Run the full OCR pipeline. Never raises for expected failures —
    returns a result with ok=False and a clear message instead."""
    from PIL import Image, UnidentifiedImageError

    opts = options or OcrOptions()
    timings: dict[str, float] = {}
    t0 = time.monotonic()
    warnings: list[str] = []

    if len(image_bytes) > MAX_INPUT_BYTES:
        return OcrResult(ok=False, message="image too large",
                         warnings=[f"input {len(image_bytes)} bytes exceeds the {MAX_INPUT_BYTES} byte limit"])
    timings["input_bytes"] = len(image_bytes)

    engine_info = detect_engine(opts.tessdata_dir)
    if not engine_info["found"]:
        return OcrResult(ok=False, message="ocr engine missing",
                         warnings=[engine_info["error"] or "tesseract not found"],
                         timings={"engine_docs": 0.0})

    try:
        img, steps, load_warnings = _load_normalized(image_bytes)
        warnings.extend(load_warnings)
        timings["load"] = time.monotonic() - t0
    except UnidentifiedImageError:
        return OcrResult(ok=False, message="corrupt image",
                         warnings=["the file could not be read as an image"])
    except Exception as exc:  # noqa: BLE001
        return OcrResult(ok=False, message="could not process image",
                         warnings=[f"load failed: {exc}"])

    original_w, original_h = img.size
    if min(original_w, original_h) < 160:
        warnings.append("image is very small; results may be unreliable")

    t1 = time.monotonic()
    img = _normalize_scale(img)
    if (img.width, img.height) != (original_w, original_h):
        steps.append("scale")
    m = _measure(img)
    img, m = _polarity_normalize(img, m, steps)
    img = _histogram_stretch(img)
    steps.append("contrast-stretch")
    timings["preprocess"] = time.monotonic() - t1

    content = opts.content_type if opts.content_type in PSM_BY_CONTENT else _detect_content_type(img, m)
    psm = PSM_BY_CONTENT[content]

    def run_pass(image, label, pass_steps):
        t_start = time.monotonic()
        try:
            tsv, elapsed = _run_tesseract(
                engine_info["path"], _png_bytes(image), psm, opts.language,
                opts.tessdata_dir, opts.timeout_s,
            )
        except TimeoutError:
            return None, ["timeout"]
        except RuntimeError as exc:
            return None, [str(exc)[:200]]
        text, lines, overall = _parse_tsv(tsv, opts.include_boxes)
        if content == "terminal" and text:
            text = _postprocess_terminal(text, lines)
        timings[f"pass:{label}"] = time.monotonic() - t_start
        return {"label": label, "text": text, "lines": lines, "overall": overall,
                "steps": list(pass_steps)}, []

    base_steps = list(steps)
    baseline, base_errors = run_pass(img, "baseline", base_steps)
    if baseline is None:
        return OcrResult(ok=False, message="engine error",
                         warnings=base_errors, timings=timings)

    best = baseline
    if opts.preprocessing == "auto" and baseline["overall"] < CONFIDENCE_RETRY_THRESHOLD:
        for name, vimg, vsteps in _build_variants(img, m):
            pass_res, _errs = run_pass(vimg, name, base_steps + vsteps)
            if pass_res is None:
                continue
            if pass_res["overall"] > best["overall"] + 0.01:
                best = pass_res
            if best["overall"] >= 0.85:  # early stop: good enough
                break
        if best["label"] != "baseline":
            steps = best["steps"]

    timings["total"] = time.monotonic() - t0
    text = best["text"].strip("\n")
    lines = best["lines"]
    overall = best["overall"]

    if not text.strip():
        return OcrResult(
            ok=False,
            text="",
            lines=[],
            overall_conf=overall,
            content_type=content,
            variant=best["label"],
            steps=steps,
            timings=timings,
            warnings=warnings + ["no readable text found"],
            message="no readable text",
        )
    if overall < 0.4:
        warnings.append("low overall confidence; verify the result")

    return OcrResult(
        ok=True,
        text=text,
        lines=lines,
        overall_conf=overall,
        content_type=content,
        variant=best["label"],
        steps=steps,
        timings=timings,
        warnings=warnings,
    )
