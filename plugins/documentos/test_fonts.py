"""The font list (backend.py's /fonts): the editor's own fonts and the computer's — on
Windows read from the font files' headers, built here as small synthetic fonts."""

import re
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config_store
from main import app  # loads the plugins
from ce_plugins import documentos  # noqa: E402 — after main loaded the plugins

API = "/api/plugins/documentos"
HERE = Path(__file__).resolve().parent
FONTS_DIR = HERE / "assets" / "fonts"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    with TestClient(app) as client:
        yield client


# --- synthetic fonts: just the tables the backend reads ---

def name_table(*records):
    """records: (platform, encoding, language, name ID, text)"""
    entries, strings = b"", b""
    for platform, encoding, language, name_id, text in records:
        data = text.encode("mac_roman" if platform == 1 else "utf-16-be")
        entries += struct.pack(">6H", platform, encoding, language, name_id, len(data), len(strings))
        strings += data
    return struct.pack(">3H", 0, len(records), 6 + len(entries)) + entries + strings


def format4(*chars):
    """A BMP subtable, a segment per character (plus the closing 0xFFFF)."""
    codes = sorted(chars) + [0xFFFF]
    n = len(codes)
    body = (struct.pack(f">{n}H", *codes) + b"\0\0" + struct.pack(f">{n}H", *codes)
            + struct.pack(f">{n}H", *[1] * n) + struct.pack(f">{n}H", *[0] * n))
    return struct.pack(">7H", 4, 14 + len(body), 0, 2 * n, 0, 0, 0) + body


def format12(*chars):
    groups = b"".join(struct.pack(">3I", c, c, i + 1) for i, c in enumerate(sorted(chars)))
    return struct.pack(">2H3I", 12, 0, 16 + len(groups), 0, len(chars)) + groups


def cmap_table(*subtables):
    """subtables: (platform, encoding, subtable)"""
    records, body = b"", b""
    for platform, encoding, subtable in subtables:
        records += struct.pack(">2HI", platform, encoding, 4 + 8 * len(subtables) + len(body))
        body += subtable
    return struct.pack(">2H", 0, len(subtables)) + records + body


TEXT = cmap_table((3, 1, format4(*map(ord, " aãçé"))))


def font(family=None, *, names=(), cmap=TEXT, variable=False):
    tables = {b"name": name_table(*([(3, 1, 0x409, 1, family)] if family else []), *names), b"cmap": cmap}
    if variable:
        tables[b"fvar"] = b"\0" * 16
    return tables


def font_file(*fonts, collection=False):
    """A .ttf (one font) or a .ttc (several): the header, each font's table directory, the tables."""
    header = 12 + 4 * len(fonts) if collection else 0
    tables_at = header + sum(12 + 16 * len(tables) for tables in fonts)
    directories, data, starts = b"", b"", []
    for tables in fonts:
        starts.append(header + len(directories))
        directories += struct.pack(">I4H", 0x00010000, len(tables), 0, 0, 0)
        for tag, table in sorted(tables.items()):
            directories += struct.pack(">4s3I", tag, 0, tables_at + len(data), len(table))
            data += table + b"\0" * (-len(table) % 4)
    ttc = struct.pack(f">4s2HI{len(fonts)}I", b"ttcf", 1, 0, len(fonts), *starts) if collection else b""
    return ttc + directories + data


def families(tmp_path, data, name="font.ttf"):
    path = tmp_path / name
    path.write_bytes(data)
    return documentos.font_file_families(path)


# --- the files' headers ---

def test_a_fonts_family_comes_from_its_name_table(tmp_path):
    assert families(tmp_path, font_file(font("Minha Fonte"))) == ["Minha Fonte"]
    # the typographic family (ID 16) groups Segoe UI Light with Segoe UI
    light = font("Segoe UI Light", names=[(3, 1, 0x409, 16, "Segoe UI")])
    assert families(tmp_path, font_file(light)) == ["Segoe UI"]
    # the Windows English name before a Mac or a Portuguese one
    localized = font(names=[(1, 0, 0, 1, "Nome Mac"), (3, 1, 0x416, 1, "Fonte Brasileira"), (3, 1, 0x409, 1, "English")])
    assert families(tmp_path, font_file(localized)) == ["English"]
    assert families(tmp_path, font_file(font(names=[(1, 0, 0, 1, "Só no Mac")]))) == ["Só no Mac"]


def test_variable_and_symbol_fonts_are_left_out(tmp_path):
    assert families(tmp_path, font_file(font("Bahnschrift", variable=True))) == []
    # Wingdings, Webdings, Marlett: a Windows symbol cmap (3,0)
    assert families(tmp_path, font_file(font("Wingdings", cmap=cmap_table((3, 0, format4(0xF020, 0xF021)))))) == []
    # Segoe MDL2 Assets, Segoe Fluent Icons: Unicode, but only icons in the private area — no "a"
    icons = cmap_table((3, 1, format4(0x20, 0xE700)))
    assert families(tmp_path, font_file(font("Segoe MDL2 Assets", cmap=icons))) == []
    emoji = cmap_table((3, 1, format4(0x20, 0x23)), (3, 10, format12(0x20, 0x1F600)))
    assert families(tmp_path, font_file(font("Emoji", cmap=emoji))) == []
    full = cmap_table((3, 1, format4(0x20, 0x23)), (3, 10, format12(*range(0x20, 0x7F), 0x1F600)))
    assert families(tmp_path, font_file(font("Text", cmap=full))) == ["Text"]


def test_a_collection_gives_every_font_in_it(tmp_path):
    ttc = font_file(font("Cambria"), font("Cambria Math"), collection=True)
    assert families(tmp_path, ttc, "cambria.ttc") == ["Cambria", "Cambria Math"]
    mixed = font_file(font("Sitka", variable=True), font("Estática"), collection=True)
    assert families(tmp_path, mixed, "mixed.ttc") == ["Estática"]


def test_a_broken_file_is_left_out_never_an_error(tmp_path):
    good = font_file(font("Boa"))
    past_the_end = bytearray(good)
    struct.pack_into(">I", past_the_end, 12 + 16 + 12, 10**6)  # the 2nd table's length
    for data in (b"", b"not a font at all", good[: len(good) // 2], bytes(past_the_end),
                 struct.pack(">4s2HI", b"ttcf", 1, 0, 10**6), b"\0\1\0\0" + b"\xff" * 64):
        assert families(tmp_path, data) == []
    assert documentos.font_file_families(tmp_path / "missing.ttf") == []


# --- where the files are ---

class FakeRegistry:
    """winreg's calls the backend makes, over {hive: {value name: data}}."""
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER = "HKLM", "HKCU"

    def __init__(self, hives):
        self.hives = hives

    def OpenKey(self, hive, key):
        assert key == r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        if hive not in self.hives:
            raise FileNotFoundError(key)
        values = list(self.hives[hive].items())

        class Key:
            def __enter__(self):
                return values

            def __exit__(self, *exc):
                return False
        return Key()

    def QueryInfoKey(self, values):
        return (0, len(values), 0)

    def EnumValue(self, values, i):
        return (*values[i], 1)


def test_windows_lists_the_font_files_of_both_registry_hives(tmp_path, monkeypatch):
    monkeypatch.setenv("WINDIR", str(tmp_path / "Windows"))
    user_font = tmp_path / "AppData" / "Microsoft" / "Windows" / "Fonts" / "minha.ttf"
    monkeypatch.setattr(documentos, "winreg", FakeRegistry({
        "HKLM": {"Arial (TrueType)": "arial.ttf", "Courier 10,12,15": "COURE.FON",
                 "Cambria & Cambria Math (TrueType)": "cambria.ttc", "Arial again": "ARIAL.TTF"},
        "HKCU": {"Minha Fonte (TrueType)": str(user_font)},
    }), raising=False)
    fonts = tmp_path / "Windows" / "Fonts"
    assert documentos._registry_font_files() == [fonts / "arial.ttf", fonts / "cambria.ttc", user_font]

    monkeypatch.setattr(documentos, "winreg", FakeRegistry({"HKLM": {"Arial (TrueType)": "arial.ttf"}}))
    assert documentos._registry_font_files() == [fonts / "arial.ttf"]  # no HKCU key: just HKLM's


def test_elsewhere_fontconfig_lists_them_without_the_variable_families(monkeypatch):
    calls = []

    def fake_run(args, **kwargs):
        calls.append(kwargs)
        out = "DejaVu Sans\tFalse\nUbuntu\tFalse\nUbuntu\tTrue\nDejaVu Sans\tFalse\nFreeSerif\tFalse\n"
        return type("Done", (), {"stdout": out})()

    monkeypatch.setattr(documentos.subprocess, "run", fake_run)
    assert sorted(documentos._fontconfig_families()) == ["DejaVu Sans", "FreeSerif"]
    assert "creationflags" in calls[0]  # no console window flashing in the Windows exe


# --- the endpoint and the editor's own fonts ---

def test_the_endpoint_gives_the_editors_fonts_then_the_systems(client, monkeypatch):
    real = client.get(f"{API}/fonts").json()
    assert real["bundled"] == documentos.BUNDLED_FONTS and isinstance(real["system"], list)

    monkeypatch.setattr(documentos, "installed_fonts", lambda: (
        "Times New Roman", "Arial", "Literata", "calibri", "arial", "COURIER PRIME", "Calibri", "Zapfino"))
    out = client.get(f"{API}/fonts").json()
    assert out == {"bundled": documentos.BUNDLED_FONTS, "system": ["Arial", "calibri", "Times New Roman", "Zapfino"]}


def test_fonts_js_and_the_backend_list_the_same_fonts():
    source = (HERE / "fonts.js").read_text(encoding="utf-8")
    listed = re.findall(r'"([^"]+)"', re.search(r"BUNDLED_FONTS = \[(.*?)\]", source, re.S).group(1))
    assert listed == documentos.BUNDLED_FONTS
    assert listed[:2] == ["Literata", "EB Garamond"] and len(listed) == 12


def test_every_bundled_font_is_embedded_by_book_fonts_css():
    css = (FONTS_DIR / "book-fonts.css").read_text(encoding="utf-8")
    faces = re.findall(r"@font-face \{(.*?)\}", css, re.S)
    by_family = {}
    for face in faces:
        family = re.search(r"font-family: '([^']+)'", face).group(1)
        by_family.setdefault(family, []).append(face)
        for file in re.findall(r"url\(\./([^)]+)\)", face):
            assert (FONTS_DIR / file).is_file(), file
    for family in documentos.BUNDLED_FONTS:
        assert any("font-weight: 400" in f and "font-style: normal" in f for f in by_family.get(family, [])), family
        squeezed = family.replace(" ", "")
        assert any((FONTS_DIR / f"{kind}-{squeezed}.txt").is_file() for kind in ("OFL", "Apache")), family
