#!/usr/bin/env python3
"""Extract Unity Localization data from Addressables bundles (runs on CI).

Usage: extract_localization.py <UnityProject dir> [--lenient]

Reads every *.bundle under <UnityProject>/Assets/StreamingAssets/aa/StandaloneOSX
and writes compact binary resources under <UnityProject>/Assets/Resources/mdrg_loc:

  manifest.bytes                      locales + shared table key/id maps
  <localeCode>__<sharedGuid>.bytes    one per non-empty locale table

The runtime bootstrap (Assets/Scripts/MdrgLocalization) reads these files with
Resources.Load<TextAsset> and BinaryReader. Requires UnityPy==1.25.4.
"""
import argparse
import os
import re
import shutil
import struct
import sys
import time

MANIFEST_MAGIC = 0x4D445247
TABLE_MAGIC = 0x4D445431
FORMAT_VERSION = 2
GUID_RE = re.compile(r"^[0-9a-f]{32}$")
FONT_REF_KEYS = (
    "mainFontRef",
    "commisionerFontRef",
    "notoSansFontRef",
    "fontartoFontRef",
    "monospaceFontRef",
)
EMPTY_FONT_REF = ("", "", 0, True, False, False)


def log(msg):
    print("[extract_localization] " + msg, flush=True)


def w_i32(out, value):
    out.write(struct.pack("<i", int(value)))


def w_i64(out, value):
    out.write(struct.pack("<q", int(value)))


def w_f32(out, value):
    out.write(struct.pack("<f", float(value)))


def w_bool(out, value):
    out.write(b"\x01" if value else b"\x00")


def w_str(out, value):
    if value is None:
        value = ""
    if not isinstance(value, str):
        value = str(value)
    data = value.encode("utf-8", "replace")
    n = len(data)
    while n >= 0x80:
        out.write(bytes(((n & 0x7F) | 0x80,)))
        n >>= 7
    out.write(bytes((n,)))
    out.write(data)


def iter_monobehaviours(path):
    import UnityPy

    env = UnityPy.load(path)
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tree = obj.read_typetree()
        except Exception:
            continue
        if isinstance(tree, dict):
            yield obj.path_id, tree


def find_bundles(project):
    root = os.path.join(project, "Assets", "StreamingAssets", "aa", "StandaloneOSX")
    if not os.path.isdir(root):
        raise SystemExit("bundle directory not found: " + root)
    bundles = [
        os.path.join(root, name)
        for name in sorted(os.listdir(root))
        if name.endswith(".bundle")
    ]
    if not bundles:
        raise SystemExit("no .bundle files in " + root)
    return bundles


def scan_metadata(bundles):
    shared = {}
    shared_by_pid = {}
    locales = {}
    locale_by_pid = {}

    for bundle in bundles:
        for path_id, tree in iter_monobehaviours(bundle):
            if "m_TableCollectionName" in tree:
                guid = str(tree.get("m_TableCollectionNameGuidString") or "").strip().lower()
                if not GUID_RE.match(guid):
                    log("WARN skipping SharedTableData with bad guid %r in %s" % (guid, os.path.basename(bundle)))
                    continue
                name = tree.get("m_TableCollectionName") or ""
                entries = []
                for ent in tree.get("m_Entries") or []:
                    key = ent.get("m_Key")
                    if key is None:
                        key = ""
                    entries.append((int(ent.get("m_Id") or 0), key))
                if guid in shared:
                    log("WARN duplicate SharedTableData %s (%s / %s)" % (guid, name, shared[guid]["name"]))
                shared[guid] = {"name": name, "entries": entries}
                shared_by_pid[path_id] = guid
            elif "m_Identifier" in tree and "m_LocaleId" not in tree:
                ident = tree.get("m_Identifier") or {}
                code = str(ident.get("m_Code") or "")
                if not code:
                    continue
                refs = {}
                for ref in (tree.get("references") or {}).get("RefIds") or []:
                    refs[ref.get("rid")] = ref

                name_md = None
                progress_md = None
                chars_md = None
                fonts_md = None
                fallback_pid = None
                for item in ((tree.get("m_Metadata") or {}).get("m_Items") or []):
                    ref = refs.get(item.get("rid"))
                    if not ref:
                        continue
                    cls = (ref.get("type") or {}).get("class")
                    data = ref.get("data") or {}
                    if cls == "LocaleName":
                        name_md = (
                            data.get("name") or "",
                            data.get("nameInEnglish") or "",
                        )
                    elif cls == "LocaleTranslationProgress":
                        progress_md = (
                            float(data.get("fullProgress") or 0.0),
                            float(data.get("fullProgressMT") or 0.0),
                        )
                    elif cls == "Characters":
                        chars_md = data.get("characters") or ""
                    elif cls == "LocaleFontMetadata":
                        refs_out = []
                        for key in FONT_REF_KEYS:
                            loader = ((data.get(key) or {}).get("resourcesReferenceLoader") or {})
                            refs_out.append((
                                str(loader.get("path") or ""),
                                str(loader.get("assetGuid") or "").lower(),
                                int(loader.get("assetLocalId") or 0),
                                bool(loader.get("isEmpty") or 0),
                                bool(loader.get("isInResourcesFolder") or 0),
                                bool(loader.get("isMainAsset") or 0),
                            ))
                        fonts_md = refs_out
                    elif cls == "FallbackLocale":
                        fb = data.get("m_Locale") or {}
                        pid = fb.get("m_PathID")
                        if pid and fallback_pid is None:
                            fallback_pid = pid

                display_name = tree.get("m_LocaleName") or tree.get("m_Name") or code
                locales[code] = {
                    "code": code,
                    "localeName": str(display_name),
                    "sortOrder": int(tree.get("m_SortOrder") if tree.get("m_SortOrder") is not None else 10000),
                    "useCustom": bool(tree.get("m_UseCustomFormatter") or 0),
                    "customCode": str(tree.get("m_CustomFormatCultureCode") or ""),
                    "nameMd": name_md,
                    "progressMd": progress_md,
                    "charsMd": chars_md,
                    "fontsMd": fonts_md,
                    "fallbackPid": fallback_pid,
                    "fallbackCode": "",
                }
                locale_by_pid[path_id] = code

    for code, loc in locales.items():
        pid = loc["fallbackPid"]
        if pid:
            fb_code = locale_by_pid.get(pid)
            if fb_code:
                loc["fallbackCode"] = fb_code
            else:
                log("WARN locale %s fallback pathID %s not resolved" % (code, pid))
    return shared, shared_by_pid, locales


def write_manifest(out_dir, shared, locales):
    locale_list = sorted(locales.values(), key=lambda l: (l["sortOrder"], l["code"]))
    shared_list = sorted(shared.items(), key=lambda kv: (kv[1]["name"], kv[0]))
    path = os.path.join(out_dir, "manifest.bytes")
    tmp = path + ".tmp"
    with open(tmp, "wb") as out:
        w_i32(out, MANIFEST_MAGIC)
        w_i32(out, FORMAT_VERSION)
        w_i32(out, len(locale_list))
        for loc in locale_list:
            w_str(out, loc["code"])
            w_str(out, loc["localeName"])
            w_i32(out, loc["sortOrder"])
            w_bool(out, loc["useCustom"])
            w_str(out, loc["customCode"])
            has_name = loc["nameMd"] is not None
            w_bool(out, has_name)
            if has_name:
                w_str(out, loc["nameMd"][0])
                w_str(out, loc["nameMd"][1])
            has_progress = loc["progressMd"] is not None
            w_bool(out, has_progress)
            if has_progress:
                w_f32(out, loc["progressMd"][0])
                w_f32(out, loc["progressMd"][1])
            has_chars = loc["charsMd"] is not None
            w_bool(out, has_chars)
            if has_chars:
                w_str(out, loc["charsMd"])
            has_fonts = loc["fontsMd"] is not None
            w_bool(out, has_fonts)
            if has_fonts:
                for font_path, guid, local_id, is_empty, in_res, is_main in loc["fontsMd"]:
                    w_str(out, font_path)
                    w_str(out, guid)
                    w_i64(out, local_id)
                    w_bool(out, is_empty)
                    w_bool(out, in_res)
                    w_bool(out, is_main)
            w_str(out, loc["fallbackCode"])
        w_i32(out, len(shared_list))
        for guid, info in shared_list:
            w_str(out, guid)
            w_str(out, info["name"])
            w_i32(out, len(info["entries"]))
            for entry_id, key in info["entries"]:
                w_str(out, key)
                w_i64(out, entry_id)
    os.replace(tmp, path)
    return path, locale_list, shared_list


def extract_tables(bundles, shared, shared_by_pid, out_dir):
    stats = {
        "files": 0,
        "entries": 0,
        "smart": 0,
        "empty_tables": 0,
        "non_string_tables": 0,
        "orphan_tables": 0,
        "duplicate_tables": 0,
        "unknown_entry_ids": 0,
        "bytes": 0,
    }
    shared_ids = {guid: {eid for eid, _ in info["entries"]} for guid, info in shared.items()}
    written = {}
    non_string_names = []

    for bundle in bundles:
        for path_id, tree in iter_monobehaviours(bundle):
            if "m_LocaleId" not in tree or "m_TableData" not in tree:
                continue
            code = str((tree.get("m_LocaleId") or {}).get("m_Code") or "")
            if not code:
                continue
            shared_pid = (tree.get("m_SharedData") or {}).get("m_PathID")
            guid = shared_by_pid.get(shared_pid)
            entries = tree.get("m_TableData") or []
            table_name = tree.get("m_Name") or "?"
            if not entries:
                stats["empty_tables"] += 1
                continue
            first_value = entries[0].get("m_Localized")
            if first_value is not None and not isinstance(first_value, str):
                stats["non_string_tables"] += 1
                if len(non_string_names) < 40:
                    non_string_names.append("%s (%s)" % (table_name, code))
                continue
            if not guid or guid not in shared:
                stats["orphan_tables"] += 1
                log("WARN table %s (%s) references unknown shared table pathID %s" % (table_name, code, shared_pid))
                continue

            refs = {}
            for ref in (tree.get("references") or {}).get("RefIds") or []:
                refs[ref.get("rid")] = (ref.get("type") or {}).get("class")

            out_name = "%s__%s.bytes" % (code, guid)
            key = (code, guid)
            if key in written:
                stats["duplicate_tables"] += 1
                log("WARN duplicate table %s in %s (overwriting)" % (out_name, os.path.basename(bundle)))
            target = os.path.join(out_dir, out_name)
            tmp = target + ".tmp"
            known_ids = shared_ids[guid]
            count = 0
            with open(tmp, "wb") as out:
                w_i32(out, TABLE_MAGIC)
                w_i32(out, FORMAT_VERSION)
                w_i32(out, len(entries))
                for ent in entries:
                    entry_id = int(ent.get("m_Id") or 0)
                    text = ent.get("m_Localized")
                    if text is None:
                        text = ""
                    if not isinstance(text, str):
                        text = str(text)
                    smart = False
                    for item in ((ent.get("m_Metadata") or {}).get("m_Items") or []):
                        if refs.get(item.get("rid")) == "SmartFormatTag":
                            smart = True
                            break
                    w_i64(out, entry_id)
                    w_str(out, text)
                    w_bool(out, smart)
                    count += 1
                    stats["entries"] += 1
                    if smart:
                        stats["smart"] += 1
                    if entry_id not in known_ids:
                        stats["unknown_entry_ids"] += 1
                stats["bytes"] += out.tell()
            os.replace(tmp, target)
            written[key] = count
            stats["files"] += 1

    if non_string_names:
        log("non-string tables skipped (first %d): %s" % (len(non_string_names), ", ".join(non_string_names)))
    return stats, written


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project", help="UnityProject directory")
    parser.add_argument("--lenient", action="store_true", help="do not enforce expected locale/shared/table counts")
    parser.add_argument("--expect-locales", type=int, default=30)
    parser.add_argument("--expect-shared", type=int, default=14)
    parser.add_argument("--expect-min-tables", type=int, default=360)
    args = parser.parse_args()

    t0 = time.time()
    project = os.path.abspath(args.project)
    bundles = find_bundles(project)
    log("scanning %d bundles under %s" % (len(bundles), os.path.dirname(bundles[0])))

    shared, shared_by_pid, locales = scan_metadata(bundles)
    log("metadata pass done in %.1fs: %d locales, %d shared tables" % (time.time() - t0, len(locales), len(shared)))

    out_dir = os.path.join(project, "Assets", "Resources", "mdrg_loc")
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    manifest_path, locale_list, shared_list = write_manifest(out_dir, shared, locales)
    log("wrote manifest.bytes (%.1f KB)" % (os.path.getsize(manifest_path) / 1024.0))

    t1 = time.time()
    stats, written = extract_tables(bundles, shared, shared_by_pid, out_dir)
    log("table pass done in %.1fs: files=%d entries=%d smart=%d empty=%d nonString=%d orphans=%d duplicates=%d unknownIds=%d bytes=%.1fMB" % (
        time.time() - t1, stats["files"], stats["entries"], stats["smart"], stats["empty_tables"],
        stats["non_string_tables"], stats["orphan_tables"], stats["duplicate_tables"],
        stats["unknown_entry_ids"], stats["bytes"] / 1e6))

    nonempty_shared = [guid for guid, info in shared.items() if info["entries"]]
    missing_pairs = []
    for loc in locale_list:
        for guid in nonempty_shared:
            if (loc["code"], guid) not in written:
                missing_pairs.append((loc["code"], shared[guid]["name"]))
    if missing_pairs:
        log("WARN %d locale/collection pairs have no table file (first 20: %s)" % (
            len(missing_pairs), ", ".join("%s/%s" % p for p in missing_pairs[:20])))

    total_size = 0
    file_count = 0
    for root, _dirs, files in os.walk(out_dir):
        for name in files:
            file_count += 1
            total_size += os.path.getsize(os.path.join(root, name))

    summary_lines = [
        "locales: %d" % len(locale_list),
        "shared tables: %d (%d with keys)" % (len(shared_list), len(nonempty_shared)),
        "table files: %d" % stats["files"],
        "total entries: %d (smart: %d)" % (stats["entries"], stats["smart"]),
        "empty tables skipped: %d" % stats["empty_tables"],
        "non-string tables skipped: %d" % stats["non_string_tables"],
        "orphan tables: %d" % stats["orphan_tables"],
        "unknown entry ids: %d" % stats["unknown_entry_ids"],
        "missing locale/collection pairs: %d" % len(missing_pairs),
        "resource files: %d, %.1f MB" % (file_count, total_size / 1e6),
        "locale list: %s" % ", ".join("%s(sort=%d,fb=%s,fonts=%s)" % (l["code"], l["sortOrder"], l["fallbackCode"] or "-", ",".join(k for k, v in zip(FONT_REF_KEYS, l["fontsMd"] or []) if not v[3]) or "-") for l in locale_list),
        "shared list: %s" % ", ".join("%s(%d)" % (info["name"], len(info["entries"])) for _guid, info in shared_list),
    ]
    for line in summary_lines:
        log(line)
    summary_path = os.path.join(project, "mdrg-loc-summary.txt")
    with open(summary_path, "w", encoding="utf-8") as f:
        f.write("\n".join(summary_lines) + "\n")
    log("summary written to " + summary_path)

    if not args.lenient:
        problems = []
        if len(locale_list) != args.expect_locales:
            problems.append("expected %d locales, found %d" % (args.expect_locales, len(locale_list)))
        if len(shared_list) != args.expect_shared:
            problems.append("expected %d shared tables, found %d" % (args.expect_shared, len(shared_list)))
        if stats["files"] < args.expect_min_tables:
            problems.append("expected at least %d table files, found %d" % (args.expect_min_tables, stats["files"]))
        if stats["orphan_tables"]:
            problems.append("%d orphan tables" % stats["orphan_tables"])
        if problems:
            log("ERROR: " + "; ".join(problems))
            return 1
    log("done in %.1fs" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
