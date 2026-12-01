# Tools/OCR — Extract Text from Images with OCR

A **fully local** text-extraction tool: no network calls, no telemetry, no
cloud OCR. It is a standalone tool — it never imports from `NLUI`, never
downloads anything, and is exposed to the app only through the backend
adapter (`NLUI/ocr_adapter.py`) and the `/api/tools/ocr` endpoints.

## What it does

Takes an image (screenshot of the terminal, a UI capture, a document photo)
and returns:

- plain text with preserved line structure,
- per-line and overall confidence,
- optional bounding boxes,
- timing, the preprocessing steps and the winning variant,
- warnings (low confidence, image too small, unreadable).

It never returns an empty success: when nothing is readable it returns a
clear **no readable text** result.

## Engine: Tesseract

A classic OCR engine with no separate AI model to manage — its language
`traineddata` files are data, not neural weights. It is CPU-only,
single-threaded by design (so there is no internal multi-threading to
oversubscribe the CPU), and predictable on the target hardware class
(Ryzen 5700U, 16 GB, CPU-only). No second engine was added: the adaptive
pipeline below already recovers the hard cases, and a second engine would
cost memory for a marginal gain.

### Installing the system dependency

Tesseract is a **system program** (not a Python package). This tool never
installs it. When it is missing, `/api/tools/ocr/status` reports
`found: false` with a clear message and the official installation guide:

- Official documentation (all platforms, current instructions):
  <https://tesseract-ocr.github.io/tessdoc/Installation.html>
- Windows: install from the official GitHub releases (UB Mannheim build) or
  your package manager of choice.
- Linux: `sudo apt-get install tesseract-ocr` (Debian/Ubuntu).
- macOS: `brew install tesseract`.

Then call `/api/tools/ocr/status?refresh=true` (the Retry path) — version
and installed languages are reported.

### Language data and the Models store

Language data follows the project's existing rules: it lives under the
central `Models/ocr-tesseract/` store (flat, engine-named folder), is
resolved and downloaded only through the existing `NLUI/model_paths.py`
explicit downloader, and is confirmed with the existing Yes/No size modal —
there is no second confirmation UI. **The tool itself never downloads:**
the backend adapter supplies the `Models/` location as the tessdata
directory and triggers downloads through `model_paths`. System-installed
languages are used first; the store is used when the system lacks a
language.

## The image-processing pipeline

The pipeline is **adaptive**: each step is small and individually testable,
and the steps that run are chosen from measurements of the actual input
(mean brightness, contrast, background unevenness, blur, ink coverage) —
not a fixed recipe.

| Step | What it does | When it is used |
|---|---|---|
| Orientation | Applies EXIF orientation | Always |
| Color space + transparency | Flattens alpha over white, converts to a consistent grayscale | Always |
| Scale normalization | Upscales small text (≤3×) so the engine reads it well; caps very large images at 4096 px | When width < 1200 px or > 4096 px |
| Polarity | Detects light-on-dark and inverts (OCR reads dark-on-light best) | When mean brightness < 127 — typical for SHADOW's UI and terminals |
| Contrast normalization | Histogram stretch to the 1–99 % percentiles | Always (baseline) |
| Binarization | Otsu (global) or local-mean adaptive threshold | Global for even backgrounds; adaptive when the background is uneven |
| Deskew | Projection-profile angle search (±7.5°) on a downsampled copy, applied to the full image | When the estimate exceeds 0.4° |
| Denoising / speckle | Median filter (gentle — thin strokes survive) | Variant for noisy captures |
| Sharpening | Unsharp mask | Variant for blurry captures |
| Padding / speckle | Binarized variants are edge-safe (no crop); median pass removes speckle | Inside the enhanced variants |

### Maximum working size

4096 px on the long edge. A 4096² grayscale layer is ≈ 16 MB, and at most a
few working copies exist at once, so one job stays far below the memory
ceiling even on a 16 GB machine that is already running the browser, the
backend, the PTY sidecar and the voice loop.

### Bounded search for the best result

A **baseline** pass runs first (orientation, scale, polarity, contrast). If
mean confidence is below **0.65**, up to **three** enhanced variants are
tried (global binarization; adaptive binarization + deskew;
denoise + stretch + sharpen + binarization). The highest-confidence result
wins, the search **stops early** above 0.85, and the winning variant is
reported. CPU use stays predictable.

### Content types (auto-detected, caller-overridable)

- **terminal** — monospaced text, box-drawing characters and divider lines.
  Line breaks and indentation are preserved; box-drawing glyphs are dropped
  (normalized away) instead of turning into garbage letters. PSM 6.
- **ui** — sparse text at varying sizes (buttons, badges, banners). PSM 11.
- **document** — general photos of text with layout. PSM 3 (auto).

The caller can override via the `content_type` option.

## Reading the confidence values

Confidence is Tesseract's per-word value (0–100), averaged per line and
overall (length-weighted). Rough guide: **≥ 0.85** reliable; **0.65–0.85**
good with possible single-word errors; **0.4–0.65** partial — expect
errors; **< 0.4** the result is flagged as low-confidence in `warnings`.
Confidence reflects engine certainty, not ground truth: on hard captures
verify before relying on it.

## Resource limits (enforced and tested)

- Peak memory per request targeted **< 1 GB**, hard ceiling ≈ 1.5 GB —
  bounded working image, few single-channel copies, no full-resolution
  duplicates kept alive.
- **One OCR job at a time** (single-flight, no blocking queue): a concurrent
  request gets an immediate, clear **busy** response rather than silently
  waiting — better for the voice conversation it serves.
- Per-request **timeout** (default 60 s, max 120 s) and a **15 MB** maximum
  input size, with clear error messages.
- The engine subprocess runs at **reduced priority** (POSIX `nice 10`;
  Windows BELOW_NORMAL_PRIORITY_CLASS) so the real-time voice loop keeps the
  CPU first.
- **Privacy:** images are processed in memory and streamed to the engine
  over stdin — they are **never written to disk** and never stored.
  Extracted text is never logged at info level. Nothing leaves the machine.

## Measured performance (sandbox, x86-64, tesseract 5.5.0, synthetic captures)

| Workload | Wall time | Python peak | tesseract peak |
|---|---|---|---|
| Terminal 1920×1080 | ~1.8 s | ~29 MB | ~21 MB |
| Document 2480×3508 | ~1.9 s | ~100 MB | ~30 MB |
| Phone UI 1080×2340 | ~1.1 s | ~143 MB | ~6 MB |
| Worst case 4096×4096 dense text | ~14–22 s | ~192 MB | ~205 MB |

Normal captures finish in well under a second of preprocessing; the engine
call dominates. Both processes stay far under the 1 GB budget.

## Languages

- The system's tesseract languages are used as-is (typically `eng`).
- Additional languages (`eng`, `deu`, `fra`, `spa` are wired up) download
  into `Models/ocr-tesseract/` through the normal model manager — they are
  never fetched silently. A store-only language is used via the store's
  tessdata directory (the store is scaffolded with the `tsv` output config
  so box/line output resolves there too).
- One language per request; mixed-language pages read best in their
  dominant language.

## Known limitations

- **Handwriting** is not reliably supported by the default traineddata.
- **Very small text** below the scale floor, **unusual/display fonts**, and
  **heavy compression artifacts** reduce accuracy.
- Terminal content is read line-wise; wrapped code lines stay wrapped.
- Multi-language mixed lines: request one language per call.

## Using it from the command line (optional)

```python
import sys; sys.path.insert(0, "Tools/OCR")
import ocr
print(ocr.detect_engine())
result = ocr.extract(open("shot.png","rb").read(), ocr.OcrOptions(content_type="terminal"))
print(result.overall_conf, result.variant)
print(result.text)
```
