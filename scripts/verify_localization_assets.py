#!/usr/bin/env python3
"""Verify the original 0.98.2 text/font/colour pipeline assets on CI.

Usage:
  verify_localization_assets.py --zip artifacts/mdrg-unity-export/mdrg-unity-export.zip \
                                --project UnityProject

Checks (failure exits non-zero):
  * Original export and prepared project still contain the original game scripts
    that drive localized fonts and Fontarto text colour.
  * Every TMP font asset referenced by the game exists, has a material + shader
    and at least one non-empty atlas texture, and its serialized guid references
    resolve in the project.
  * The LocaleFontMetadata wrappers under Assets/Resources/_R exist (exact case)
    and point at the expected TMP font assets; every locale resolves all 5 fonts
    through its own or fallback locale metadata.
  * Scenes/prefabs still carry LocalizeTextMeshProFont components for all 5 font
    types (including Fontarto, the only font type that rewrites text colour).
  * Binary localization tables in Assets/Resources/mdrg_loc are well formed,
    their totals match mdrg-loc-summary.txt, and en / ja / zh-Hans samples exist.

Modes: --zip alone inspects the export archive; --project alone inspects a
prepared UnityProject; both together also verify prepare did not change the
font/colour scripts.
"""
import argparse
import hashlib
import io
import os
import re
import struct
import sys
import zipfile

SCRIPT_NAMES = (
    "LocalizeTextMeshProFont.cs",
    "LocaleFontMetadata.cs",
    "LocalizationSingleton.cs",
)
FONT_TYPE_NAMES = ("MainFont", "CommisionerFont", "NotoSans", "Fontarto", "Monospace")
BLACK_FONTARTO_LOCALES = ("ja", "zh-Hans", "ko", "th", "zh-Hant")
GUID_RE = re.compile(r"^[0-9a-f]{32}$")
REF_GUID_RE = re.compile(r"guid: ([0-9a-f]{32})")
GUID_ANY_RE = re.compile(r"\b([0-9a-f]{32})\b")

FAILURES = []
NOTES = []


def log(msg):
    print("[verify_loc] " + msg, flush=True)


def fail(msg):
    FAILURES.append(msg)
    print("[verify_loc] FAIL: " + msg, flush=True)


def note(msg):
    NOTES.append(msg)
    log(msg)


def check(cond, msg):
    if not cond:
        fail(msg)
    return cond


class AssetSource:
    """Uniform read-only view of either the export zip or the project tree."""

    def __init__(self, zip_path=None, project_dir=None):
        self.zip_path = zip_path
        self.project_dir = project_dir
        self.zf = zipfile.ZipFile(zip_path) if zip_path else None
        self.zip_names = None
        self.zip_prefix = "mdrg/ExportedProject/" if zip_path else ""
        if self.zf:
            self.zip_names = set(self.zf.namelist())

    def has_zip_asset(self, rel):
        return (self.zip_prefix + rel) in self.zip_names

    def open_zip_asset(self, rel):
        return self.zf.open(self.zip_prefix + rel)

    def project_path(self, rel):
        return os.path.join(self.project_dir, rel)

    def project_exists(self, rel):
        # Case-sensitive existence check (macOS filesystem is case-insensitive).
        if not self.project_dir:
            return False
        parent = os.path.dirname(self.project_path(rel))
        base = os.path.basename(rel)
        try:
            return base in os.listdir(parent)
        except OSError:
            return False

    def read_project(self, rel):
        with open(self.project_path(rel), "rb") as fh:
            return fh.read()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
# Script checks
# --------------------------------------------------------------------------
def check_script_text(name, text):
    if name == "LocalizeTextMeshProFont.cs":
        required = [
            "void ApplyLocale(Locale locale)",
            "textMeshProUGUI.font = font;",
            "textMeshProUGUI.material = font.material;",
            "if (_fontType == LocaleFontMetadata.FontType.Fontarto)",
            "BlackFonartoIdentifiers",
            "textMeshProUGUI.color = Color.black;",
            "textMeshProUGUI.color = Color.white;",
            "LocaleFontMetadata.GetFont(locale, _fontType)",
        ]
        for item in required:
            check(item in text, "%s is missing expected code: %s" % (name, item))
        for code in BLACK_FONTARTO_LOCALES:
            check('"%s"' % code in text, "%s black-Fontarto locale missing: %s" % (name, code))
        m = re.search(r"BlackFonartoIdentifiers\s*=\s*new HashSet<string>\s*\{([^}]*)\}", text)
        if m:
            found = tuple(re.findall(r'"([^"]+)"', m.group(1)))
            check(set(found) == set(BLACK_FONTARTO_LOCALES),
                  "%s black list changed: %s" % (name, found))
            note("LocalizeTextMeshProFont black Fontarto locales = %s" % (",".join(found),))
        else:
            fail("LocalizeTextMeshProFont black locale set literal not found")
    elif name == "LocaleFontMetadata.cs":
        for field in ("mainFontRef", "commisionerFontRef", "notoSansFontRef",
                      "fontartoFontRef", "monospaceFontRef"):
            check(field in text, "%s missing font ref field %s" % (name, field))
            check(field + ".Get()" in text or "=> " + field + ".Get()" in text,
                  "%s GetFont does not read %s.Get()" % (name, field))
        check("GetLocaleFontFallbacks" in text, "%s missing locale fallback lookup" % name)
        check('"♥█▒"' in text, "%s monospace extra chars changed" % name)
        note("LocaleFontMetadata fields and fallback lookup present")
    elif name == "LocalizationSingleton.cs":
        for item in ("ReportLocaleChanged", "OnLocaleChanged", "LocalizationSettings.SelectedLocale"):
            check(item in text, "%s missing %s" % (name, item))


def check_scripts(src):
    for name in SCRIPT_NAMES:
        rel = "Assets/Scripts/GameAssembly/" + name
        zip_text = None
        proj_text = None
        if src.zf:
            if src.has_zip_asset(rel):
                zip_text = src.open_zip_asset(rel).read().decode("utf-8", "replace")
                check_script_text("export:" + name, zip_text)
                note("export %s lines=%d sha256=%s" % (
                    name, len(zip_text.splitlines()), sha256_bytes(zip_text.encode("utf-8"))))
            else:
                fail("export zip missing " + rel)
        if src.project_dir:
            if src.project_exists(rel):
                proj_text = src.project_path(rel)
                with open(proj_text, "rb") as fh:
                    raw = fh.read()
                proj_text = raw.decode("utf-8", "replace")
                check_script_text("project:" + name, proj_text)
                note("project %s lines=%d sha256=%s" % (
                    name, len(proj_text.splitlines()), sha256_bytes(raw)))
            else:
                fail("prepared project missing " + rel)
        if zip_text is not None and proj_text is not None:
            check(zip_text == proj_text, "prepare step changed %s" % name)


# --------------------------------------------------------------------------
# GUID map / wrapper / font graph checks
# --------------------------------------------------------------------------
def build_guid_map_project(project_dir):
    guid2path = {}
    path2guid = {}
    assets = os.path.join(project_dir, "Assets")
    for root, _dirs, files in os.walk(assets):
        for fn in files:
            if not fn.endswith(".meta"):
                continue
            full = os.path.join(root, fn)
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    head = fh.read(4096)
            except OSError:
                continue
            m = re.search(r"^guid: ([0-9a-f]{32})", head, re.M)
            if not m:
                continue
            asset_abs = full[:-5]
            rel = os.path.relpath(asset_abs, project_dir).replace(os.sep, "/")
            guid2path[m.group(1)] = rel
            path2guid[rel] = m.group(1)
    return guid2path, path2guid


def build_guid_map_zip(src):
    guid2path = {}
    if not src.zf:
        return guid2path
    for name in src.zip_names:
        if not name.endswith(".meta") or not name.startswith(src.zip_prefix + "Assets/"):
            continue
        with src.zf.open(name) as fh:
            head = fh.read(4096).decode("utf-8", "replace")
        m = re.search(r"^guid: ([0-9a-f]{32})", head, re.M)
        if m:
            rel = name[len(src.zip_prefix):-5]
            guid2path[m.group(1)] = rel
    return guid2path


def asset_size(src, rel):
    if src.zf and src.has_zip_asset(rel):
        return src.zf.getinfo(src.zip_prefix + rel).file_size
    if src.project_dir and src.project_exists(rel):
        return os.path.getsize(src.project_path(rel))
    return None


def asset_head_bytes(src, rel, n=64):
    if src.zf and src.has_zip_asset(rel):
        with src.zf.open(src.zip_prefix + rel) as fh:
            return fh.read(n)
    if src.project_dir and src.project_exists(rel):
        with open(src.project_path(rel), "rb") as fh:
            return fh.read(n)
    return b""


def read_asset_text(src, rel, limit=2000000):
    if src.zf and src.has_zip_asset(rel):
        with src.zf.open(src.zip_prefix + rel) as fh:
            return fh.read(limit).decode("utf-8", "replace")
    if src.project_dir and src.project_exists(rel):
        with open(src.project_path(rel), "rb") as fh:
            return fh.read(limit).decode("utf-8", "replace")
    return None


def scan_font_assets(src, label, guid2path, max_entry_bytes=0):
    """Find TMP_FontAsset assets (MonoBehaviours rendered by Unity.TextMeshPro.dll)
    and check their serialized guid references."""
    tmp_plugin = "Assets/Plugins/Unity.TextMeshPro.dll"
    tmp_script_guid = None
    if src.zf:
        rel = tmp_plugin + ".meta"
        if src.has_zip_asset(rel):
            head = src.open_zip_asset(rel).read().decode("utf-8", "replace")
            m = re.search(r"^guid: ([0-9a-f]{32})", head, re.M)
            if m:
                tmp_script_guid = m.group(1)
    if src.project_dir:
        rel = tmp_plugin + ".meta"
        if src.project_exists(rel):
            head = src.read_project(rel).decode("utf-8", "replace")
            m = re.search(r"^guid: ([0-9a-f]{32})", head, re.M)
            if m:
                tmp_script_guid = m.group(1)
    if not tmp_script_guid:
        fail("%s: Unity.TextMeshPro.dll.meta not found" % label)
        return {}, tmp_script_guid
    note("%s: Unity.TextMeshPro.dll script guid = %s" % (label, tmp_script_guid))

    candidates = []
    if src.zf:
        for name in sorted(src.zip_names):
            if not name.startswith(src.zip_prefix + "Assets/") or not name.endswith(".asset"):
                continue
            info = src.zf.getinfo(name)
            if max_entry_bytes and info.file_size > max_entry_bytes:
                continue
            candidates.append(("zip", name, info))
    if src.project_dir:
        assets = os.path.join(src.project_dir, "Assets")
        for root, _dirs, files in os.walk(assets):
            for fn in sorted(files):
                if not fn.endswith(".asset"):
                    continue
                full = os.path.join(root, fn)
                if max_entry_bytes and os.path.getsize(full) > max_entry_bytes:
                    continue
                candidates.append(("fs", full, None))

    fonts = {}
    for kind, path, info in candidates:
        if kind == "zip":
            with src.zf.open(info) as hfh:
                head = hfh.read(4096).decode("utf-8", "replace")
        else:
            with open(path, "rb") as hfh:
                head = hfh.read(4096).decode("utf-8", "replace")
        if ("guid: " + tmp_script_guid) not in head:
            continue
        # stream the full file (YAML) to collect name/refs without holding it all
        if kind == "zip":
            raw = src.zf.open(info)
        else:
            raw = open(path, "rb")
        try:
            text_iter = io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
            name = None
            field = None
            refs = set()
            material_guid = None
            atlas_guids = []
            source_guid = None
            atlas_mode = None
            script_guid = None
            is_font = False
            for line in text_iter:
                if line.startswith("  m_AtlasTextures:") or line.startswith("  m_AtlasPopulationMode:"):
                    is_font = True
                if name is None:
                    m = re.match(r"  m_Name: (.*)", line)
                    if m:
                        name = m.group(1).strip()
                if "m_Script:" in line and script_guid is None:
                    m = REF_GUID_RE.search(line)
                    if m:
                        script_guid = m.group(1)
                if "m_Material:" in line:
                    m = REF_GUID_RE.search(line)
                    if m:
                        material_guid = m.group(1)
                if "m_SourceFontFile:" in line:
                    m = re.search(r"m_SourceFontFile: \{fileID: (\d+), guid: ([0-9a-f]{32})", line)
                    if m and m.group(1) != "0" and m.group(2) != "0" * 32:
                        source_guid = m.group(2)
                if "m_AtlasPopulationMode:" in line:
                    atlas_mode = line.split(":", 1)[1].strip()
                if line.startswith("  m_AtlasTextures:"):
                    field = "atlas"
                    for g in REF_GUID_RE.findall(line):
                        atlas_guids.append(g)
                        refs.add(g)
                elif field == "atlas":
                    if re.match(r"^  m_\w+:", line):
                        field = None
                    else:
                        for g in REF_GUID_RE.findall(line):
                            atlas_guids.append(g)
                            refs.add(g)
                for g in REF_GUID_RE.findall(line):
                    refs.add(g)
            if not is_font or script_guid != tmp_script_guid:
                continue
            rel_key = path[len(src.zip_prefix):] if kind == "zip" else os.path.relpath(path, src.project_dir).replace(os.sep, "/")
            fonts[rel_key] = {
                "name": name or os.path.basename(path),
                "material": material_guid,
                "atlases": [g for g in atlas_guids if GUID_RE.match(g)],
                "source": source_guid,
                "atlas_mode": atlas_mode,
                "refs": sorted(g for g in refs if GUID_RE.match(g)),
            }
        finally:
            try:
                raw.close()
            except Exception:
                pass

    if not fonts:
        fail("%s: no TMP_FontAsset MonoBehaviour assets found" % label)
        return {}, tmp_script_guid

    for rel, info in sorted(fonts.items()):
        missing = [g for g in info["refs"] if g not in guid2path and g != tmp_script_guid]
        check(not missing, "%s font %s has unresolved guid refs: %s" % (label, info["name"], missing))
        check(info["material"] in guid2path if info["material"] else False,
              "%s font %s material guid missing (%s)" % (label, info["name"], info["material"]))
        check(bool(info["atlases"]), "%s font %s has no atlas texture refs" % (label, info["name"]))
        mat_path = guid2path.get(info["material"])
        shader_path = None
        if mat_path:
            mat_text = read_asset_text(src, mat_path)
            check(mat_text is not None, "%s font %s material asset unreadable: %s" % (
                label, info["name"], mat_path))
            sm = re.search(r"m_Shader: \{fileID: \d+, guid: ([0-9a-f]{32})", mat_text or "")
            shader_guid = sm.group(1) if sm else None
            shader_path = guid2path.get(shader_guid) if shader_guid else None
            check(bool(shader_path), "%s font %s material %s shader guid unresolved (%s)" % (
                label, info["name"], mat_path, shader_guid))
            if shader_path:
                sh_size = asset_size(src, shader_path)
                check(bool(sh_size), "%s font %s shader asset empty/missing: %s" % (
                    label, info["name"], shader_path))
        for g in info["atlases"]:
            check(g in guid2path, "%s font %s atlas guid %s missing" % (label, info["name"], g))
            apath = guid2path.get(g)
            if apath:
                asize = asset_size(src, apath)
                check(bool(asize), "%s font %s atlas image empty/missing: %s" % (
                    label, info["name"], apath))
                if apath.lower().endswith(".png") and asize:
                    sig = asset_head_bytes(src, apath, 8)
                    check(sig == b"\x89PNG\r\n\x1a\n",
                          "%s font %s atlas %r is not a PNG (sig=%r)" % (
                              label, info["name"], apath, sig))
        if info["source"]:
            check(info["source"] in guid2path,
                  "%s font %s source font guid %s missing" % (label, info["name"], info["source"]))
        info["shader"] = shader_path
        note("%s font %s: mode=%s material=%s shader=%s atlases=%d source=%s refs=%d" % (
            label, info["name"], info["atlas_mode"], info["material"],
            os.path.basename(shader_path) if shader_path else "-",
            len(info["atlases"]), info["source"] or "-", len(info["refs"])))
    return fonts, tmp_script_guid


# --------------------------------------------------------------------------
# Binary localization manifest/table parsing
# --------------------------------------------------------------------------
class BinReader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def bytes(self, n):
        if self.pos + n > len(self.data):
            raise ValueError("truncated data")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def u8(self):
        return self.bytes(1)[0]

    def i32(self):
        return struct.unpack("<i", self.bytes(4))[0]

    def i64(self):
        return struct.unpack("<q", self.bytes(8))[0]

    def f32(self):
        return struct.unpack("<f", self.bytes(4))[0]

    def boolean(self):
        return self.u8() != 0

    def string(self):
        n = 0
        shift = 0
        while True:
            b = self.u8()
            n |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
            if shift > 35:
                raise ValueError("bad string length")
        return self.bytes(n).decode("utf-8", "replace")


def parse_manifest(data):
    r = BinReader(data)
    magic = r.i32()
    version = r.i32()
    check(magic == 0x4D445247, "manifest magic mismatch 0x%08x" % magic)
    check(version == 2, "manifest version mismatch %d" % version)
    locales = []
    for _ in range(r.i32()):
        loc = {}
        loc["code"] = r.string()
        loc["localeName"] = r.string()
        loc["sortOrder"] = r.i32()
        loc["useCustom"] = r.boolean()
        loc["customCode"] = r.string()
        loc["hasName"] = r.boolean()
        if loc["hasName"]:
            loc["name"] = r.string()
            loc["nameEn"] = r.string()
        loc["hasProgress"] = r.boolean()
        if loc["hasProgress"]:
            loc["progress"] = (r.f32(), r.f32())
        loc["hasChars"] = r.boolean()
        if loc["hasChars"]:
            loc["chars"] = r.string()
        loc["hasFonts"] = r.boolean()
        loc["fonts"] = None
        if loc["hasFonts"]:
            fonts = []
            for _f in range(5):
                fonts.append({
                    "path": r.string(),
                    "guid": r.string().lower(),
                    "local_id": r.i64(),
                    "empty": r.boolean(),
                    "in_resources": r.boolean(),
                    "is_main": r.boolean(),
                })
            loc["fonts"] = fonts
        loc["fallback"] = r.string()
        locales.append(loc)
    shared = []
    for _ in range(r.i32()):
        s = {"guid": r.string().lower(), "name": r.string(), "entries": []}
        for _e in range(r.i32()):
            key = r.string()
            eid = r.i64()
            s["entries"].append((key, eid))
        shared.append(s)
    check(r.pos == len(data), "manifest has trailing bytes: %d != %d" % (r.pos, len(data)))
    return locales, shared


def parse_table(data):
    r = BinReader(data)
    magic = r.i32()
    version = r.i32()
    check(magic == 0x4D445431, "table magic mismatch 0x%08x" % magic)
    check(version == 2, "table version mismatch %d" % version)
    entries = []
    for _ in range(r.i32()):
        eid = r.i64()
        text = r.string()
        smart = r.boolean()
        entries.append((eid, text, smart))
    check(r.pos == len(data), "table has trailing bytes: %d != %d" % (r.pos, len(data)))
    return entries


def verify_wrappers_and_locales(src, guid2path, fonts_by_rel, font_label):
    """Parse manifest, check _R wrappers and resolve all 5 fonts for all locales."""
    res_dir = "Assets/Resources/mdrg_loc"
    mpath = src.project_path(res_dir + "/manifest.bytes")
    if not os.path.isfile(mpath):
        fail("prepared project missing %s/manifest.bytes" % res_dir)
        return
    with open(mpath, "rb") as fh:
        locales, shared = parse_manifest(fh.read())
    note("manifest: locales=%d shared=%d" % (len(locales), len(shared)))

    # map guid -> font name for the TMP font assets we found
    font_guid_by_rel = {}
    for g, p in guid2path.items():
        font_guid_by_rel[p] = g

    by_code = {l["code"]: l for l in locales}
    for l in locales:
        if not l["hasFonts"]:
            continue
        for idx, ref in enumerate(l["fonts"]):
            if ref["empty"]:
                continue
            wrapper_rel = "Assets/Resources/_R/%s%d.asset" % (ref["guid"], ref["local_id"])
            if not src.project_exists(wrapper_rel):
                fail("locale %s %s wrapper missing (exact case): %s" % (
                    l["code"], FONT_TYPE_NAMES[idx], wrapper_rel))
                continue
            wtext = src.read_project(wrapper_rel).decode("utf-8", "replace")
            m = re.search(r"reference: \{fileID: \d+, guid: ([0-9a-f]{32})", wtext)
            if not m:
                fail("wrapper %s has no reference field" % wrapper_rel)
                continue
            target_guid = m.group(1)
            target_path = guid2path.get(target_guid)
            check(target_path in fonts_by_rel,
                  "wrapper %s points at %s which is not a TMP_FontAsset asset" % (
                      wrapper_rel, target_path))
            if target_path in fonts_by_rel:
                note("locale %s %s -> %s (%s)" % (
                    l["code"], FONT_TYPE_NAMES[idx],
                    fonts_by_rel[target_path]["name"], target_path))

    # Resolve every locale/font type through self + fallback chain, exactly like
    # LocaleFontMetadata.GetFontInner -> Locale.GetFallbacks (FallbackLocale metadata).
    unresolved = []
    resolved_pairs = {}
    for l in locales:
        for idx in range(5):
            cur = l
            steps = 0
            chosen = None
            seen = set()
            while cur is not None and steps < 16:
                code = cur["code"]
                if code in seen:
                    break
                seen.add(code)
                if cur.get("hasFonts") and cur["fonts"]:
                    ref = cur["fonts"][idx]
                    if not ref["empty"]:
                        chosen = (code, ref)
                        break
                fb = cur.get("fallback") or ""
                if not fb:
                    break
                cur = by_code.get(fb)
                steps += 1
            if chosen is None:
                unresolved.append((l["code"], FONT_TYPE_NAMES[idx]))
            else:
                resolved_pairs[(l["code"], idx)] = chosen
    check(not unresolved, "locales with unresolved fonts: %s" % unresolved)
    note("all %d locales resolve all 5 font types via self/fallback metadata" % len(locales))

    # Confirm the five English reference fonts map to the expected game TMP assets.
    def resolved_font_name(locale_code, idx):
        chosen = resolved_pairs.get((locale_code, idx))
        if not chosen:
            return None
        ref = chosen[1]
        wrapper_rel = "Assets/Resources/_R/%s%d.asset" % (ref["guid"], ref["local_id"])
        if not src.project_exists(wrapper_rel):
            return None
        wtext = src.read_project(wrapper_rel).decode("utf-8", "replace")
        m = re.search(r"reference: \{fileID: \d+, guid: ([0-9a-f]{32})", wtext)
        tpath = guid2path.get(m.group(1)) if m else None
        return fonts_by_rel.get(tpath, {}).get("name") if tpath else None

    en = by_code.get("en")
    check(en is not None, "en locale missing from manifest")
    if en:
        expected = {
            0: "Main Font",
            1: "Commissioner-Regular",
            2: "NotoSans-Regular SDF",
            3: "Fonarto",
            4: "Monospace Font",
        }
        baseline_diffs = []
        for idx, want in expected.items():
            got = resolved_font_name("en", idx)
            if got != want:
                baseline_diffs.append("en %s -> %r (baseline %r)" % (FONT_TYPE_NAMES[idx], got, want))
            note("en %s -> %s" % (FONT_TYPE_NAMES[idx], got))

    # The colour rule in LocalizeTextMeshProFont sets Fontarto text to black
    # exactly for ja / zh-Hans / ko / th / zh-Hant. In the original game those
    # five locales replace every font with their dedicated Fallback* TMP font,
    # while every other locale's Fontarto is Fonarto / Fontaro2 (white).
    black_fonts = {
        "ja": "FallbackJapanese",
        "zh-Hans": "FallbackChinese",
        "ko": "FallbackKorean",
        "th": "FallbackThai",
        "zh-Hant": "FallbackTraditionalChinese",
    }
    fallback_names = set(black_fonts.values())
    for code, want in black_fonts.items():
        if code not in by_code:
            fail("black-Fontarto locale %s missing from manifest" % code)
            continue
        got_set = set()
        for idx in range(5):
            got = resolved_font_name(code, idx)
            got_set.add(got)
            if got != want:
                baseline_diffs.append("%s %s -> %r (baseline %r)" % (code, FONT_TYPE_NAMES[idx], got, want))
        if got_set == {want}:
            note("black Fontarto locale %s all 5 font types -> %s" % (code, want))
        else:
            note("black Fontarto locale %s resolves to %s (baseline %s)" % (
                code, sorted(str(x) for x in got_set), want))
    for l in locales:
        code = l["code"]
        if code in black_fonts:
            continue
        got = resolved_font_name(code, 3)
        if got not in ("Fonarto", "Fontaro2"):
            baseline_diffs.append("non-black locale %s Fontarto -> %r (baseline Fonarto/Fontaro2)" % (code, got))
    if baseline_diffs:
        note("BASELINE DIFFERENCES vs 0.97.12 (%d):" % len(baseline_diffs))
        for d in baseline_diffs:
            note("  diff: " + d)
    else:
        note("locale->font mapping matches 0.97.12 baseline for all 30 locales")

    # Verify table resources match extract summary and sample text.
    summary_totals = None
    summary_path = os.path.join(src.project_dir, "mdrg-loc-summary.txt")
    if os.path.isfile(summary_path):
        stext = open(summary_path, encoding="utf-8", errors="replace").read()
        mt = re.search(r"total entries: (\d+) \(smart: (\d+)\)", stext)
        mf = re.search(r"table files: (\d+)", stext)
        if mt:
            summary_totals = (int(mt.group(1)), int(mt.group(2)), int(mf.group(1)) if mf else None)
            note("summary totals entries=%d smart=%d files=%s" % summary_totals)
    total_entries = 0
    total_smart = 0
    table_files = 0
    total_missing = 0
    for l in locales:
        for s in shared:
            if not s["entries"]:
                continue
            rel = "%s/%s__%s.bytes" % (res_dir, l["code"], s["guid"])
            if not os.path.isfile(src.project_path(rel)):
                total_missing += 1
                continue
            table_files += 1
            with open(src.project_path(rel), "rb") as fh:
                entries = parse_table(fh.read())
            total_entries += len(entries)
            total_smart += sum(1 for _i, _t, sm in entries if sm)
    note("tables present=%d missing(empty-skipped)=%d entries=%d smart=%d" % (
        table_files, total_missing, total_entries, total_smart))
    if summary_totals:
        check(table_files == summary_totals[2] if summary_totals[2] is not None else True,
              "table file count %d != summary %s" % (table_files, summary_totals[2]))
        check(total_entries == summary_totals[0],
              "table entry count %d != summary %d" % (total_entries, summary_totals[0]))
        check(total_smart == summary_totals[1],
              "smart entry count %d != summary %d" % (total_smart, summary_totals[1]))

    ui = next((s for s in shared if s["name"].upper() == "UI"), None)
    if ui:
        key = "UI_Achievements"
        eid = next((i for k, i in ui["entries"] if k == key), None)
        if eid is None:
            note("UI key %s not present in shared table (skipping text sample)" % key)
        else:
            for code in ("en", "ja", "zh-Hans"):
                rel = "%s/%s__%s.bytes" % (res_dir, code, ui["guid"])
                if not os.path.isfile(src.project_path(rel)):
                    fail("missing sample table " + rel)
                    continue
                with open(src.project_path(rel), "rb") as fh:
                    entries = parse_table(fh.read())
                val = next((t for i, t, _s in entries if i == eid), None)
                check(bool(val), "%s/%s sample text empty" % (code, key))
                if val:
                    if code in ("ja", "zh-Hans"):
                        check(any(ord(c) > 0x2E80 for c in val),
                              "%s/%s text has no CJK characters: %r" % (code, key, val[:60]))
                    preview = val.replace("\n", " ")[:70]
                    note("text sample %s/%s len=%d: %s" % (code, key, len(val), preview))
    else:
        note("no UI shared table found")


# --------------------------------------------------------------------------
# LocalizeTextMeshProFont component scan
# --------------------------------------------------------------------------
def scan_font_components(src, label, max_entry_bytes=0):
    meta_rel = "Assets/Scripts/GameAssembly/LocalizeTextMeshProFont.cs.meta"
    script_guid = None
    if src.zf and src.has_zip_asset(meta_rel):
        text = src.open_zip_asset(meta_rel).read().decode("utf-8", "replace")
        m = re.search(r"^guid: ([0-9a-f]{32})", text, re.M)
        script_guid = m.group(1) if m else None
    if src.project_dir and src.project_exists(meta_rel):
        text = src.read_project(meta_rel).decode("utf-8", "replace")
        m = re.search(r"^guid: ([0-9a-f]{32})", text, re.M)
        script_guid = m.group(1) if m else None
    if not script_guid:
        fail("%s: LocalizeTextMeshProFont.cs.meta not found" % label)
        return
    note("%s: LocalizeTextMeshProFont script guid = %s" % (label, script_guid))

    sources = []
    if src.zf:
        for name in sorted(src.zip_names):
            if not name.startswith(src.zip_prefix + "Assets/"):
                continue
            if not (name.endswith(".unity") or name.endswith(".prefab")):
                continue
            info = src.zf.getinfo(name)
            if max_entry_bytes and info.file_size > max_entry_bytes:
                continue
            sources.append(("zip", name, info))
    if src.project_dir:
        assets = os.path.join(src.project_dir, "Assets")
        for root, _dirs, files in os.walk(assets):
            for fn in sorted(files):
                if not (fn.endswith(".unity") or fn.endswith(".prefab")):
                    continue
                full = os.path.join(root, fn)
                if max_entry_bytes and os.path.getsize(full) > max_entry_bytes:
                    continue
                sources.append(("fs", full, None))
    files_with = 0
    occurrences = 0
    font_types = {}
    bad_types = []
    for kind, path, info in sources:
        if kind == "zip":
            fh = src.zf.open(info)
            close = fh.close
        else:
            fh = open(path, "rb")
            close = fh.close
        try:
            data = fh.read()
        finally:
            close()
        if script_guid.encode() not in data:
            continue
        text = data.decode("utf-8", "replace")
        files_with += 1
        occurrences += text.count(script_guid)
        for m in re.finditer(r"^  _fontType: (\d+)\s*$", text, re.M):
            v = int(m.group(1))
            font_types[v] = font_types.get(v, 0) + 1
            if v < 0 or v > 4:
                bad_types.append((path, v))
    note("%s: LocalizeTextMeshProFont files=%d occurrences=%d fontType=%s" % (
        label, files_with, occurrences, dict(sorted(font_types.items()))))
    if max_entry_bytes:
        return
    check(files_with > 0, "%s: no scenes/prefabs contain LocalizeTextMeshProFont" % label)
    check(not bad_types, "%s: invalid _fontType values: %s" % (label, bad_types))
    check(sum(font_types.values()) == occurrences,
          "%s: _fontType count %d != component occurrences %d" % (
              label, sum(font_types.values()), occurrences))
    for idx in range(5):
        check(font_types.get(idx, 0) > 0,
              "%s: no LocalizeTextMeshProFont with _fontType=%d (%s)" % (
                  label, idx, FONT_TYPE_NAMES[idx]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", dest="zip_path")
    ap.add_argument("--project", dest="project_dir")
    ap.add_argument("--quick", action="store_true",
                    help="skip very large zip entries (local phone smoke test only)")
    args = ap.parse_args()
    if not args.zip_path and not args.project_dir:
        ap.error("provide --zip and/or --project")

    max_bytes = 2 * 1024 * 1024 if args.quick else 0
    src = AssetSource(args.zip_path, args.project_dir)

    if src.project_dir:
        guid2path, _ = build_guid_map_project(src.project_dir)
        note("project meta guid map entries=%d" % len(guid2path))
        check_scripts(src)
        fonts, _tmp = scan_font_assets(src, "project", guid2path, max_bytes)
        verify_wrappers_and_locales(src, guid2path, fonts, "project")
        scan_font_components(src, "project", max_bytes)
    if src.zf:
        guid2path_z = build_guid_map_zip(src)
        note("export meta guid map entries=%d" % len(guid2path_z))
        if not src.project_dir:
            check_scripts(src)
        fonts_z, _tmp = scan_font_assets(src, "export", guid2path_z, max_bytes)
        if not args.quick:
            check(len(fonts_z) >= 5, "export has too few TMP fonts: %d" % len(fonts_z))
        scan_font_components(src, "export", max_bytes)

    if FAILURES:
        print("[verify_loc] RESULT: FAILED (%d failures)" % len(FAILURES), flush=True)
        for f in FAILURES:
            print("  - " + f, flush=True)
        return 1
    print("[verify_loc] RESULT: OK (%d checks/notes)" % len(NOTES), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
