"""Batch picture conversion (blueprint 362): convert / shrink every picture in a folder, with progress and cancellation.

* Originals are never touched. Converted copies go to a NEW subfolder ("converted-<format>"), and existing names are never
  overwritten.
* Progress is published after each file (`batch_progress` events), so the app can show it. Emergency Stop or a stop request
  ends the batch between files and reports how far it got.
* Pictures are re-encoded from pixels, which drops EXIF location data unless `keep_exif` is set. Each file's EXIF rotation is
  applied first, so photos don't come out sideways.
"""
from __future__ import annotations

from pathlib import Path
from ..paths import expand as _expand

PICTURES = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".heic"}
FORMATS = {"jpg": ("JPEG", ".jpg"), "jpeg": ("JPEG", ".jpg"), "png": ("PNG", ".png"), "webp": ("WEBP", ".webp"), "bmp": ("BMP", ".bmp")}


def plan(folder) -> list[Path]:
    root = Path(_expand(folder))
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    return sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in PICTURES)


def convert(folder, to: str = "jpg", max_side: int = 0, quality: int = 85, keep_exif: bool = False,
            should_stop=lambda: "", progress=None) -> str:
    from PIL import Image, ImageOps
    fmt = FORMATS.get(str(to or "jpg").lower().lstrip("."))
    if not fmt:
        raise ValueError("convert to jpg, png, webp or bmp")
    files = plan(folder)
    if not files:
        return f"No pictures in {folder}."
    out_dir = Path(_expand(folder)) / f"converted-{fmt[1][1:]}"
    out_dir.mkdir(exist_ok=True)
    done, failed = 0, []
    for i, src in enumerate(files, 1):
        why = should_stop()
        if why:
            return f"Stopped after {done} of {len(files)} picture(s): {why}. The copies so far are in {out_dir}; the originals are untouched."
        dst = out_dir / (src.stem + fmt[1])
        n = 2
        while dst.exists():
            dst = out_dir / f"{src.stem} ({n}){fmt[1]}"
            n += 1
        try:
            with Image.open(src) as im:
                exif = im.info.get("exif") if keep_exif else None
                im = ImageOps.exif_transpose(im)
                if max_side and max(im.size) > int(max_side):
                    im.thumbnail((int(max_side), int(max_side)))
                if fmt[0] in ("JPEG", "BMP") and im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                kw = {"quality": int(quality)} if fmt[0] in ("JPEG", "WEBP") else {}
                if exif and fmt[0] in ("JPEG", "WEBP"):
                    kw["exif"] = exif
                im.save(dst, fmt[0], **kw)
            done += 1
        except Exception as e:  # noqa: BLE001 - one bad picture doesn't end the batch; it is listed
            failed.append(f"{src.name} ({type(e).__name__})")
        if progress:
            progress(i, len(files), src.name)
    out = [f"Converted {done} of {len(files)} picture(s) to {fmt[1][1:].upper()}" + (f", at most {int(max_side)} px" if max_side else "")
           + f", into {out_dir}. The originals are untouched."]
    if failed:
        out.append("Couldn't convert: " + ", ".join(failed[:8]))
    if not keep_exif:
        out.append("Photo location data (EXIF) was not copied.")
    return "\n".join(out)
