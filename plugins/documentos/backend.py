"""Documentos: the backend of the visual editor — its images and the doors to Word.

A document is a Markdown file; the editor (DocEditor.js) shows it as a page and the
Markdown stays what Claude Code reads. A .docx comes in as a new .md beside it (the
.docx is never touched) and goes out as a .docx beside the .md.
"""

import os
import re
import struct
import subprocess
import unicodedata
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from routers.fs import _resolve_within_root, _workspace_root
from wsl_utils import NO_WINDOW
from i18n import add_folder, http_error, t

from . import docx_io

add_folder(Path(__file__).resolve().parent / "locales")  # this plugin's messages (i18n)

if os.name == "nt":
    import winreg

router = APIRouter()

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}


def slugify(text: str, fallback: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:48].strip("-")
    return slug or fallback


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _folder(folder: str) -> str:
    """A workspace-relative folder, normalized ("" = the root)."""
    parts = [p for p in PurePosixPath(folder.replace("\\", "/")).parts if p not in ("", ".", "/")]
    if ".." in parts:
        raise http_error(400, "doc.badFolder")
    return "/".join(parts)


def unique_image(root: Path, folder: str, name: str) -> str:
    """folder/<slug>.<ext>, numbered when taken."""
    stem, ext = os.path.splitext(name)
    stem, ext = slugify(stem, "imagem"), ext.lower()
    if ext not in IMAGE_TYPES:
        raise http_error(400, "doc.imageTypes")
    base = f"{folder}/" if folder else ""
    candidate, n = f"{base}{stem}{ext}", 2
    while (root / candidate).exists():
        candidate, n = f"{base}{stem}-{n}{ext}", n + 1
    return candidate


@router.get("/asset")
def get_asset(path: str = Query(...)):
    """An image of a document (the editor and the book's print page show them)."""
    target = _resolve_within_root(path)
    if not target.is_file():
        raise http_error(404, "doc.imageNotFound")
    return FileResponse(target)


@router.put("/asset")
async def put_asset(request: Request, name: str = Query(...), folder: str = Query("imagens")):
    """An image pasted or inserted in the editor → `folder` (workspace-relative)."""
    root = _workspace_root()
    path = unique_image(root, _folder(folder), name)
    target = _resolve_within_root(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(await request.body())
    return {"path": path}


def rename_images(node: Any, renames: dict[str, str]) -> None:
    if isinstance(node, dict):
        if node.get("type") == "image" and node.get("attrs", {}).get("src") in renames:
            node["attrs"]["src"] = renames[node["attrs"]["src"]]
        for child in node.get("content", []) or []:
            rename_images(child, renames)


def _free(root: Path, path: str) -> str:
    """path, or "name (2).ext", "name (3).ext"… — the first that doesn't exist."""
    stem, ext = os.path.splitext(path)
    candidate, n = path, 2
    while (root / candidate).exists():
        candidate, n = f"{stem} ({n}){ext}", n + 1
    return candidate


@router.post("/import-docx")
async def import_docx(request: Request, filename: str = Query("documento.docx"), folder: str = Query(""),
                      source: str = Query("")):
    """A .docx → {path, title, doc}: the document the editor saves as `path` (a new .md
    in `folder`, named after the .docx). Its images go to <folder>/imagens/ now.
    The .docx is the request's body — or `source`, one in the workspace (then the .md
    goes beside it). The .docx itself is never changed."""
    root = _workspace_root()
    if source:
        target = _resolve_within_root(source)
        if not target.is_file():
            raise http_error(404, "doc.fileNotFound")
        data, filename = target.read_bytes(), target.name
        folder = PurePosixPath(_rel(root, target)).parent.as_posix()
    else:
        data = await request.body()
    folder = _folder("" if folder == "." else folder)
    try:
        result = docx_io.read_document(data, filename)
    except Exception as err:  # a corrupt or non-docx file
        raise http_error(400, "doc.unreadable", error=t(err.key) if isinstance(err, docx_io.DocxError) else err)
    stem = os.path.splitext(os.path.basename(filename))[0] or "documento"
    path = _free(root, f"{folder}/{stem}.md" if folder else f"{stem}.md")
    images = f"{folder}/imagens" if folder else "imagens"
    renames = {}
    for name, blob in result.pop("images", {}).items():
        saved = unique_image(root, images, name)
        target = _resolve_within_root(saved)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
        renames[f"../imagens/{name}"] = PurePosixPath(saved).relative_to(folder).as_posix() if folder else saved
    rename_images(result["doc"], renames)
    return {"path": path, "title": result["title"], "doc": result["doc"]}


class ExportBody(BaseModel):
    path: str  # the document (.md)
    doc: dict[str, Any]  # parsed by the editor
    font: str = "Literata"
    lang: str = "pt-BR"
    overwrite: bool = False


@router.post("/export-docx")
def export_docx(body: ExportBody):
    """The document → <same name>.docx beside it. An existing .docx (maybe the one it
    came from) is replaced only with overwrite — the editor asks first."""
    root = _workspace_root()
    source = _resolve_within_root(body.path)
    out = source.with_suffix(".docx")
    if out.exists() and not body.overwrite:
        raise HTTPException(409, _rel(root, out))

    def read_asset(path: str) -> bytes | None:
        try:
            target = _resolve_within_root(path)
        except HTTPException:
            return None
        return target.read_bytes() if target.is_file() else None

    data = docx_io.write_document(body.doc, read_asset, path=_rel(root, source), font=body.font, lang=body.lang)
    try:
        out.write_bytes(data)
    except PermissionError:
        raise http_error(423, "doc.closeInWord", name=out.name)
    return {"path": _rel(root, out)}


# The fonts a passage can take ([texto]{fonte="Caveat"}): the editor's own — fonts.js's
# list, embedded by book-fonts.css — and the ones installed on the computer.
BUNDLED_FONTS = [
    "Literata", "EB Garamond", "Caveat", "Patrick Hand", "Gochi Hand", "Gloria Hallelujah",
    "Reenie Beanie", "Indie Flower", "Shadows Into Light", "Kalam", "Courier Prime", "Special Elite",
]

FONTS_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
FONT_FILES = (".ttf", ".otf", ".ttc", ".otc")
SFNT_VERSIONS = {0x00010000, 0x4F54544F, 0x74727565}  # TrueType, "OTTO" (CFF), "true" (old Mac)


def _read(f: BinaryIO, size: int, offset: int, length: int) -> bytes:
    """`length` bytes at `offset` — a table said to go past the end means a broken file."""
    if offset < 0 or length < 0 or offset + length > size:
        raise ValueError("past the end of the file")
    f.seek(offset)
    return f.read(length)


def _maps(f: BinaryIO, size: int, at: int, char: int) -> bool | None:
    """Whether the cmap subtable at `at` has `char` — None for a format not read here.
    Both formats keep their ranges sorted, so `char`'s is among the first char + 1."""
    (fmt,) = struct.unpack(">H", _read(f, size, at, 2))
    if fmt == 4:  # segments of the BMP: endCode[], a pad, startCode[]
        segments = struct.unpack(">H", _read(f, size, at + 6, 2))[0] // 2
        n = min(segments, char + 1)
        ends = struct.unpack(f">{n}H", _read(f, size, at + 14, 2 * n))
        starts = struct.unpack(f">{n}H", _read(f, size, at + 16 + 2 * segments, 2 * n))
        return any(start <= char <= end for start, end in zip(starts, ends))
    if fmt == 12:  # groups of code points: start, end, first glyph
        n = min(struct.unpack(">I", _read(f, size, at + 12, 4))[0], char + 1)
        groups = struct.iter_unpack(">3I", _read(f, size, at + 16, 12 * n))
        return any(start <= char <= end for start, end, _glyph in groups)
    return None


def _writes_text(f: BinaryIO, size: int, cmap: int) -> bool:
    """False for a symbol font: a Windows symbol cmap (3,0) — Wingdings, Webdings, Marlett —
    or Unicode ones without the letter "a" (icon fonts such as Segoe MDL2 Assets, emoji)."""
    _version, count = struct.unpack(">2H", _read(f, size, cmap, 4))
    subtables = list(struct.iter_unpack(">2HI", _read(f, size, cmap + 4, 8 * count)))
    if any(platform == 3 and encoding == 0 for platform, encoding, _ in subtables):
        return False
    letters = [_maps(f, size, cmap + at, ord("a")) for platform, encoding, at in subtables
               if platform == 0 or (platform == 3 and encoding in (1, 10))]
    known = [has for has in letters if has is not None]
    return not known or any(known)


def _family(table: bytes) -> str | None:
    """The family in a `name` table: the typographic one (ID 16) when there is one, else
    ID 1 — the Windows English name first, the one Word lists."""
    _format, count, strings = struct.unpack_from(">3H", table)
    found: dict[int, tuple[tuple[bool, bool], str]] = {}
    for i in range(count):
        platform, encoding, language, name_id, length, offset = struct.unpack_from(">6H", table, 6 + 12 * i)
        if name_id not in (1, 16):
            continue
        raw = table[strings + offset:strings + offset + length]
        try:
            if platform in (0, 3):  # Unicode, Windows
                text = raw.decode("utf-16-be")
            elif platform == 1 and encoding == 0:  # Mac Roman
                text = raw.decode("mac_roman")
            else:
                continue
        except UnicodeDecodeError:
            continue
        text = text.strip("\x00").strip()
        english = (language & 0x3FF) == 0x09 if platform == 3 else language == 0
        rank = (platform != 3, not english)
        if text and (name_id not in found or rank < found[name_id][0]):
            found[name_id] = (rank, text)
    best = found.get(16) or found.get(1)
    return best[1] if best else None


def _sfnt_family(f: BinaryIO, size: int, offset: int) -> str | None:
    """The family of the font whose table directory is at `offset` — None when a book can't
    take it: a variable font (Chrome prints it as Type 3) or a symbol font. Only the
    directory, the cmap's headers and the name table are read."""
    version, count = struct.unpack(">IH", _read(f, size, offset, 6))
    if version not in SFNT_VERSIONS:
        raise ValueError("not a font")
    tables = {tag: (start, length) for tag, _checksum, start, length
              in struct.iter_unpack(">4s3I", _read(f, size, offset + 12, 16 * count))}
    if b"fvar" in tables or b"name" not in tables:
        return None
    if b"cmap" in tables and not _writes_text(f, size, tables[b"cmap"][0]):
        return None
    return _family(_read(f, size, *tables[b"name"]))


def font_file_families(path: Path) -> list[str]:
    """The family of a .ttf/.otf, or of each font in a .ttc collection, but the variable and
    symbol ones. A file it can't read is left out — never an error."""
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            tag, _version, count = struct.unpack(">4sII", _read(f, size, 0, 12))
            offsets = struct.unpack(f">{count}I", _read(f, size, 12, 4 * count)) if tag == b"ttcf" else (0,)
            return [name for offset in offsets if (name := _sfnt_family(f, size, offset))]
    except Exception:  # a broken or odd file
        return []


def _registry_font_files() -> list[Path]:
    """The font files Windows lists: HKLM's for everyone, HKCU's installed by the user alone.
    A value is a file in %WINDIR%\\Fonts or, per user, a full path (…\\Microsoft\\Windows\\Fonts)."""
    fonts_dir = Path(os.environ.get("WINDIR") or r"C:\Windows") / "Fonts"
    files: dict[str, Path] = {}
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, FONTS_KEY) as key:
                values = [winreg.EnumValue(key, i)[1] for i in range(winreg.QueryInfoKey(key)[1])]
        except OSError:  # HKCU has no Fonts key until the user installs one
            continue
        for value in values:
            if isinstance(value, str) and value.lower().endswith(FONT_FILES):
                path = fonts_dir / os.path.expandvars(value)  # a full path stays itself
                files.setdefault(str(path).lower(), path)
    return list(files.values())


def _fontconfig_families() -> list[str]:
    """Linux and macOS (development): fontconfig's families, but those with a variable file —
    its named instances (Ubuntu Bold…) come back as non-variable, so the family goes."""
    try:
        out = subprocess.run(["fc-list", "--format=%{family[0]}\t%{variable}\n"], capture_output=True,
                             encoding="utf-8", errors="replace", timeout=30, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    static, variable = set(), set()
    for line in out.splitlines():
        family, _, is_variable = line.partition("\t")
        (variable if is_variable == "True" else static).add(family.strip())
    return [family for family in static - variable if family]


@cache
def installed_fonts() -> tuple[str, ...]:
    """The fonts installed on this computer that a book can carry — read once: the list
    doesn't change while the editor runs."""
    if os.name == "nt":
        return tuple(name for path in _registry_font_files() for name in font_file_families(path))
    return tuple(_fontconfig_families())


@router.get("/fonts")
def get_fonts():
    """The toolbar's font list: the editor's own, then the system's — sorted, each once,
    without the editor's."""
    seen = {name.casefold() for name in BUNDLED_FONTS}
    system = []
    for name in sorted(installed_fonts(), key=str.casefold):
        if name.casefold() not in seen:
            seen.add(name.casefold())
            system.append(name)
    return {"bundled": BUNDLED_FONTS, "system": system}
