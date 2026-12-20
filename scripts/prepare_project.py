#!/usr/bin/env python3
"""Assemble the Unity project for CI from the AssetRipper export artifact.

Usage: prepare_project.py <mdrg-unity-export.zip> <UnityProject dir>

The AssetRipper full-project export is extracted, then patched so that the
Mono-era managed plugin assemblies exported from the original Mac build are
also loaded by the Unity Editor (AssetRipper exports them as player-only),
duplicate assembly attributes are removed, and the Live2D iOS static library +
batch editor scripts from this repository are overlaid.
"""
import os
import re
import shutil
import sys
import unicodedata
import zipfile

EXPORT_PREFIX = "mdrg/ExportedProject/"

# Engine-module DLLs that AssetRipper dumped into Assets/Plugins although the
# editor already provides them (and nothing in the game references them).
DROP_PLUGIN_DLLS = {
    "UnityEngine.AdaptivePerformanceModule.dll",
    "UnityEngine.UnityConsentModule.dll",
    # The player build stripped compiler-only members (AwaitOnCompleted) from
    # UniTask's async method builders. The original project compiled UniTask
    # from source; we restore the matching 2.5.11 source in overlay/ instead.
    "UniTask.dll",
}

# Duplicate [assembly: AssemblyVersion] attributes from both decompiled
# assemblies would otherwise collide inside the single Assembly-CSharp.
DROP_FILES = {
    "Assets/Scripts/Assembly-CSharp/Properties/AssemblyInfo.cs",
    "Assets/Scripts/GameAssembly/Properties/AssemblyInfo.cs",
}


def extract_export(zip_path, dest):
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest, exist_ok=True)
    count = 0
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if not name.startswith(EXPORT_PREFIX) or name.endswith("/"):
                continue
            rel = name[len(EXPORT_PREFIX):]
            if not rel or rel.startswith("/") or ".." in rel.split("/"):
                continue
            target = os.path.join(dest, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            count += 1
            total += info.file_size
    return count, total


def rename_reference_resources(project):
    """The game's automatic reference loader (IC.AutomaticReference.ReferenceSO.TryLoad)
    loads wrapper ScriptableObjects with Resources.Load("_R/<guid><localId>"). The
    AssetRipper export stored that folder as lowercase `_r`; iOS resource paths are
    case-sensitive, so rename it to the exact casing the loader expects."""
    res = os.path.join(project, "Assets", "Resources")
    src = os.path.join(res, "_r")
    dst = os.path.join(res, "_R")
    if not os.path.isdir(src):
        return 0
    # On the case-insensitive macOS runner os.path.exists(dst) is True while only
    # `_r` exists, so never test dst before the rename. Move src aside first; if a
    # genuinely separate `_R` still exists after that, keep both untouched.
    tmp = os.path.join(res, "_R_case_tmp")
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.rename(src, tmp)
    if os.path.exists(dst):
        os.rename(tmp, src)
        return 0
    os.rename(tmp, dst)
    src_meta = src + ".meta"
    if os.path.isfile(src_meta):
        tmp_meta = os.path.join(res, "_R_case_tmp.meta")
        if os.path.exists(tmp_meta):
            os.remove(tmp_meta)
        os.rename(src_meta, tmp_meta)
        if not os.path.exists(dst + ".meta"):
            os.rename(tmp_meta, dst + ".meta")
        else:
            os.rename(tmp_meta, src_meta)
    return sum(len(files) for _, _, files in os.walk(dst))


def repair_wav_headers(project):
    """AssetRipper wrote five PCM .wav files with zeroed RIFF/data sizes, which
    makes Unity's FMOD importer reject them. Restore both sizes from file length."""
    assets = os.path.join(project, "Assets")
    repaired = []
    for root, dirs, files in os.walk(assets):
        for name in sorted(files):
            if not name.lower().endswith(".wav"):
                continue
            path = os.path.join(root, name)
            with open(path, "r+b") as f:
                head = f.read(12)
                if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                    continue
                f.seek(0, os.SEEK_END)
                total = f.tell()
                f.seek(12)
                data_pos = None
                data_size = None
                while True:
                    hdr = f.read(8)
                    if len(hdr) < 8:
                        break
                    cid, size = hdr[:4], int.from_bytes(hdr[4:8], "little")
                    if cid == b"data":
                        data_pos = f.tell()
                        data_size = size
                        break
                    next_pos = f.tell() + size + (size & 1)
                    if next_pos > total:
                        break
                    f.seek(next_pos)
                if data_pos is None or data_size != 0 or total <= data_pos:
                    continue
                f.seek(4)
                f.write((total - 8).to_bytes(4, "little"))
                f.seek(data_pos - 4)
                f.write((total - data_pos).to_bytes(4, "little"))
            repaired.append(name)
    return repaired


# AssetRipper flattened the music filenames in a few places (e.g. renamed
# "KÆDO" to "KAEDO" and dropped/added bits); these two do not match by name.
MUSIC_SPECIAL_MATCHES = {
    "Light M. - Daybreak With You": "Light M - Daybreak With You (Update)",
    "Clair de lune": "Sheep - Clair de lune",
}


def _norm_music_name(name):
    text = name.replace("\u251c\u00e5", "ae").replace("\u00c6", "ae").replace("\u00e6", "ae")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "", text)


def build_music_mapping(asset_names, ogg_basenames):
    """Match every MusicWithInfo asset name to exactly one exported .ogg file."""
    by_norm = {}
    for base in ogg_basenames:
        by_norm.setdefault(_norm_music_name(base), []).append(base)

    mapping = {}
    problems = []
    for name in asset_names:
        special = MUSIC_SPECIAL_MATCHES.get(name)
        if special is not None:
            if special in ogg_basenames:
                mapping[name] = special
            else:
                problems.append((name, "special match %r not found" % special))
            continue
        candidates = by_norm.get(_norm_music_name(name), [])
        if len(candidates) == 1:
            mapping[name] = candidates[0]
        else:
            problems.append((name, "candidates=%r" % (candidates,)))
    return mapping, problems


def wire_music_resources(project):
    """The original project streamed songs through Addressables, which cannot be
    rebuilt from the AssetRipper export (no AddressableAssetsData and the bundles
    are macOS-only). Move each exported .ogg into Resources under the GUID its
    MusicWithInfo asset references and patch the two loaders to use Resources.Load,
    so the game soundtrack works offline on iOS without Addressables."""
    mono_dir = os.path.join(project, "Assets", "MonoBehaviour")
    music_root = os.path.join(project, "Assets", "ResourcesOutside", "Music")
    if not os.path.isdir(mono_dir) or not os.path.isdir(music_root):
        print("music wiring skipped: missing", mono_dir, "or", music_root)
        return 0

    assets = []
    for name in sorted(os.listdir(mono_dir)):
        if not name.endswith(".asset"):
            continue
        path = os.path.join(mono_dir, name)
        text = open(path, encoding="utf-8", errors="replace").read()
        if "ClipReference:" not in text:
            continue
        m_guid = re.search(r"ClipReference:\s*\n\s*m_AssetGUID:\s*([0-9a-f]{32})", text)
        m_name = re.search(r"^  m_Name: (.*)$", text, re.M)
        if not m_guid or not m_name:
            continue
        assets.append((m_name.group(1).strip(), m_guid.group(1)))

    oggs = {}
    for root, dirs, files in os.walk(music_root):
        dirs.sort()
        for f in sorted(files):
            if f.lower().endswith(".ogg"):
                oggs[f[:-4]] = os.path.join(root, f)

    mapping, problems = build_music_mapping([a[0] for a in assets], sorted(oggs))
    if problems:
        raise RuntimeError("music asset matching failed: %r" % (problems[:10],))

    res_dir = os.path.join(project, "Assets", "Resources", "mdrg_music")
    os.makedirs(res_dir, exist_ok=True)
    seen_guids = set()
    moved = 0
    for asset_name, clip_guid in assets:
        if clip_guid in seen_guids:
            raise RuntimeError("duplicate ClipReference guid for %r" % asset_name)
        seen_guids.add(clip_guid)
        src = oggs[mapping[asset_name]]
        dst = os.path.join(res_dir, clip_guid + ".ogg")
        if os.path.exists(dst):
            os.remove(dst)
        shutil.move(src, dst)
        src_meta = src + ".meta"
        if os.path.isfile(src_meta):
            os.remove(src_meta)
        moved += 1

    scripts = os.path.join(project, "Assets", "Scripts", "GameAssembly")

    def patch_script(filename, old, new):
        path = os.path.join(scripts, filename)
        if not os.path.isfile(path):
            raise RuntimeError("missing game script " + filename)
        text = open(path, encoding="utf-8", errors="replace").read()
        if old not in text:
            raise RuntimeError("unexpected %s content: patch anchor not found" % filename)
        if new not in text:
            text = text.replace(old, new, 1)
            open(path, "w", encoding="utf-8", newline="").write(text)

    patch_script(
        "MusicWithInfo.cs",
        "\tpublic async UniTask<AudioClipDisposableWrapper> GetAudioClip()\n"
        "\t{\n"
        "\t\tAsyncOperationHandle<AudioClip> handle = Addressables.LoadAssetAsync<AudioClip>(ClipReference);\n"
        "\t\tawait handle;\n"
        "\t\treturn new AudioClipWrapperAddressables(handle.Result, handle);\n"
        "\t}\n",
        "\tpublic AudioClip LoadClipFromResources()\n"
        "\t{\n"
        "\t\tstring guid = ((ClipReference != null) ? ClipReference.AssetGUID : null);\n"
        "\t\tif (string.IsNullOrEmpty(guid))\n"
        "\t\t{\n"
        "\t\t\treturn null;\n"
        "\t\t}\n"
        "\t\treturn Resources.Load<AudioClip>(\"mdrg_music/\" + guid);\n"
        "\t}\n"
        "\n"
        "\tpublic async UniTask<AudioClipDisposableWrapper> GetAudioClip()\n"
        "\t{\n"
        "\t\tawait UniTask.Yield();\n"
        "\t\treturn new AudioClipWrapperAddressables(LoadClipFromResources(), default(AsyncOperationHandle<AudioClip>));\n"
        "\t}\n",
    )
    patch_script(
        "SoundSingleton.cs",
        "\t\t\t\tReleaseCurrentHandle();\n"
        "\t\t\t\t_currentHandle = Addressables.LoadAssetAsync<AudioClip>(Option.MusicWithInfo.GetClipReference());\n"
        "\t\t\t\tyield return _currentHandle;\n"
        "\t\t\t\tif (_currentHandle.Status != AsyncOperationStatus.Succeeded)\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tDebug.LogError(\"Loading song \" + Option.MusicWithInfo.NameInfo + \" failed!\");\n"
        "\t\t\t\t\tyield return WaitForSecondCache.Seconds1;\n"
        "\t\t\t\t}\n"
        "\t\t\t\telse\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tAudioClip result = _currentHandle.Result;\n",
        "\t\t\t\tReleaseCurrentHandle();\n"
        "\t\t\t\tAudioClip result = Option.MusicWithInfo.LoadClipFromResources();\n"
        "\t\t\t\tif (result == null)\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tDebug.LogError(\"Loading song \" + Option.MusicWithInfo.NameInfo + \" failed!\");\n"
        "\t\t\t\t\tyield return WaitForSecondCache.Seconds1;\n"
        "\t\t\t\t}\n"
        "\t\t\t\telse\n"
        "\t\t\t\t{\n",
    )
    print("wired %d songs into Assets/Resources/mdrg_music (Resources.Load)" % moved)
    return moved


def drop_paths(project):
    removed = []
    for rel in sorted(DROP_FILES):
        for suffix in ("", ".meta"):
            path = os.path.join(project, rel + suffix)
            if os.path.exists(path):
                os.remove(path)
                removed.append(rel + suffix)
    plugins = os.path.join(project, "Assets", "Plugins")
    if os.path.isdir(plugins):
        for name in sorted(os.listdir(plugins)):
            base = name[:-5] if name.endswith(".meta") else name
            if base in DROP_PLUGIN_DLLS:
                os.remove(os.path.join(plugins, name))
                removed.append("Assets/Plugins/" + name)
    return removed


def enable_editor_for_plugins(project):
    """AssetRipper marks managed plugins as player-only. Re-enable Editor so
    Assembly-CSharp and Assembly-CSharp-Editor can reference them."""
    plugins = os.path.join(project, "Assets", "Plugins")
    patched = 0
    if not os.path.isdir(plugins):
        return patched
    pattern = re.compile(r"(\n    Editor:\n      enabled: )0(\n)")
    for name in sorted(os.listdir(plugins)):
        if not name.endswith(".dll.meta"):
            continue
        path = os.path.join(plugins, name)
        text = open(path, encoding="utf-8").read()
        new_text, n = pattern.subn(r"\g<1>1\g<2>", text)
        if n:
            open(path, "w", encoding="utf-8").write(new_text)
            patched += 1
    return patched


# Names that exist in both UnityEngine and System.Numerics. ILSpy emits
# `using System.Numerics;` for explicit System.Numerics references but leaves
# Vector3/Vector2 etc. unqualified, which makes the C# compiler report CS0104.
NUMERICS_CONFLICTS = (
    "Vector2", "Vector3", "Vector4", "Quaternion", "Plane",
    "Matrix3x2", "Matrix4x4", "Complex",
)


def patch_numerics_ambiguities(project):
    scripts = os.path.join(project, "Assets", "Scripts", "GameAssembly")
    patched = []
    if not os.path.isdir(scripts):
        return patched
    for name in sorted(os.listdir(scripts)):
        if not name.endswith(".cs"):
            continue
        path = os.path.join(scripts, name)
        text = open(path, encoding="utf-8", errors="replace").read()
        if "using System.Numerics;" not in text or "using UnityEngine;" not in text:
            continue
        # Strip string literals/comments only coarsely: unqualified token at a
        # word boundary that is not preceded by a dot (i.e. not qualified).
        conflicts = []
        code = re.sub(r"//[^\n]*", "", text)
        for ident in NUMERICS_CONFLICTS:
            if re.search(r"(?<![.\w])" + ident + r"\b", code):
                if ("using %s = " % ident) not in text:
                    conflicts.append(ident)
        if not conflicts:
            continue
        aliases = "".join("using %s = UnityEngine.%s;\n" % (c, c) for c in conflicts)
        # Insert aliases right before the first namespace/class/using alias.
        m = re.search(r"^(?:public |internal |static |sealed |abstract )*(?:class|struct|enum|interface)\b", text, re.M)
        if not m:
            continue
        new_text = text[:m.start()] + aliases + text[m.start():]
        if new_text != text:
            open(path, "w", encoding="utf-8", newline="").write(new_text)
            patched.append((name, conflicts))
    return patched


def insert_alias(text, alias_line):
    """Insert a using alias after the file's top-level using directives.

    Must not land between an attribute list and the type declaration, which
    is what anchoring on the `class` keyword would do for `[Serializable]`
    annotated classes."""
    if alias_line in text:
        return text
    lines = text.splitlines(keepends=True)
    insert_at = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("using ") or stripped == "using":
            insert_at = index + 1
        elif stripped.startswith("//") or stripped.startswith("#") or stripped == "":
            continue
        else:
            break
    if insert_at == 0:
        m = re.search(r"^(?:public |internal |static |sealed |abstract )*(?:class|struct|enum|interface)\b", text, re.M)
        if not m:
            return text
        insert_at = text[:m.start()].count("\n")
    lines.insert(insert_at, alias_line + "\n")
    return "".join(lines)


def patch_ilspy_artifacts(project):
    """Fix a handful of ILSpy decompilation scoping/ambiguity artifacts that
    only appear when the decompiled sources are recompiled by Roslyn."""
    scripts = os.path.join(project, "Assets", "Scripts", "GameAssembly")
    patched = []
    if not os.path.isdir(scripts):
        return patched

    def load(name):
        return open(os.path.join(scripts, name), encoding="utf-8", errors="replace").read()

    def save(name, text):
        open(os.path.join(scripts, name), "w", encoding="utf-8", newline="").write(text)

    # 1) `using System.Diagnostics;` + `using UnityEngine;` makes Debug ambiguous.
    for name in sorted(os.listdir(scripts)):
        if not name.endswith(".cs"):
            continue
        text = load(name)
        if "using System.Diagnostics;" in text and "using UnityEngine;" in text:
            code = re.sub(r"//[^\n]*", "", text)
            if re.search(r"(?<![.\w])Debug\s*\.", code) and "using Debug = " not in text:
                new_text = insert_alias(text, "using Debug = UnityEngine.Debug;")
                if new_text != text:
                    save(name, new_text)
                    patched.append((name, "Debug alias"))

    # 2) System.IO.Compression.CompressionLevel vs UnityEngine.CompressionLevel.
    #    DeflateStream's constructor takes the System.IO enum, so qualify it.
    for name in sorted(os.listdir(scripts)):
        if not name.endswith(".cs"):
            continue
        text = load(name)
        if "using System.IO.Compression;" in text and "using UnityEngine;" in text:
            code = re.sub(r"//[^\n]*", "", text)
            if re.search(r"(?<![.\w])CompressionLevel\b", code) and "using CompressionLevel = " not in text:
                new_text = re.sub(r"(?<![.\w])CompressionLevel\b", "System.IO.Compression.CompressionLevel", text)
                if new_text != text:
                    save(name, new_text)
                    patched.append((name, "qualified CompressionLevel as System.IO.Compression.CompressionLevel"))

    # 3) Lambdas whose captured state was hoisted into a local function outside
    #    the lambda by ILSpy. Move EndKissing() back inside the KissMouth arm.
    end_kissing = (
        "\t\tvoid EndKissing()\n"
        "\t\t{\n"
        "\t\t\tmemory.OnDeactivate -= EndKissing;\n"
        "\t\t\tcaller.controller.Eyes.OpenEyes();\n"
        "\t\t\tcaller.controller.Eyes.DisableBlinking = false;\n"
        "\t\t}\n"
    )
    for name in ("CuddleBrainState.cs", "GenericFuckBrainState.cs", "NewInteractBrainState.cs"):
        text = load(name)
        if end_kissing not in text:
            continue
        if "memory.OnDeactivate += EndKissing;" not in text:
            continue
        body = text.replace("\r\n", "\n")
        body = body.replace(end_kissing, "", 1)
        anchor = "memory.OnDeactivate += EndKissing;"
        a = body.index(anchor)
        close = body.index("\n\t\t\t},", a)
        body = body[:close + 1] + end_kissing + body[close + 1:]
        save(name, body)
        patched.append((name, "moved EndKissing local function into lambda"))

    # 4) CowgirlBrainState: tuple element names dropped from the list2 declaration.
    name = "CowgirlBrainState.cs"
    text = load(name)
    old = "List<(CowgirlReactions, long)> list2 = new List<(CowgirlReactions, long)>();"
    new = "List<(CowgirlReactions request, long localizationId)> list2 = new List<(CowgirlReactions request, long localizationId)>();"
    if old in text:
        save(name, text.replace(old, new, 1))
        patched.append((name, "named list2 tuple elements"))

    # 5) ModsPopup: inner foreach variable `result` shadows the lambda parameter.
    name = "ModsPopup.cs"
    text = load(name)
    old_decl = "foreach (MyFileBrowserSingleton.UploadResult.FileResult result in result.Results)"
    if old_decl in text:
        t = text.replace(old_decl, "foreach (MyFileBrowserSingleton.UploadResult.FileResult fileResult in result.Results)", 1)
        t = t.replace("string fileName = Path.GetFileName(result.Path);", "string fileName = Path.GetFileName(fileResult.Path);", 1)
        t = t.replace("ValidateTranslationFile(result.StringData,", "ValidateTranslationFile(fileResult.StringData,", 1)
        if t != text:
            save(name, t)
            patched.append((name, "renamed shadowed result variable"))

    # 8) 0.98.2 ModCreatorPopup: ILSpy emitted an inner foreach variable named
    #    `group` that shadows the enclosing lambda parameter `group` and then
    #    uses the KeyValuePair as if it were the enum parameter. Rename the
    #    loop variable inside that lambda only.
    name = "ModCreatorPopup.cs"
    text = load(name)
    old_decl = (
        "foreach (KeyValuePair<Live2DController.ColoringGroupEnum, Live2DController.ColoringGroup> "
        "group in controller.GetGroups())"
    )
    new_decl = (
        "foreach (KeyValuePair<Live2DController.ColoringGroupEnum, Live2DController.ColoringGroup> "
        "groupPair in controller.GetGroups())"
    )
    idx = text.find(old_decl)
    if idx >= 0:
        end = text.find("});", idx)
        if end > idx:
            seg = text[idx:end]
            if "if (group.Key == group)" in seg and "parts.AddRange(group.Value.Parts);" in seg:
                new_seg = seg.replace(old_decl, new_decl, 1)
                new_seg = new_seg.replace("if (group.Key == group)", "if (groupPair.Key == group)", 1)
                new_seg = new_seg.replace(
                    "parts.AddRange(group.Value.Parts);", "parts.AddRange(groupPair.Value.Parts);", 1)
                save(name, text[:idx] + new_seg + text[end:])
                patched.append((name, "renamed shadowed ColoringGroup foreach variable"))

    # 7) 0.98.2 Item.cs imports both System.Diagnostics.CodeAnalysis (for
    #    [NotNullWhen]) and JetBrains.Annotations; a bare [NotNull] is then
    #    ambiguous between the two NotNullAttribute types. Alias it to the
    #    JetBrains annotation used throughout the game.
    for name in sorted(os.listdir(scripts)):
        if not name.endswith(".cs"):
            continue
        text = load(name)
        if "using System.Diagnostics.CodeAnalysis;" not in text or "using JetBrains.Annotations;" not in text:
            continue
        code = re.sub(r"//[^\n]*", "", text)
        if re.search(r"(?<![.\w])NotNull\b", code) and "using NotNull = " not in text:
            new_text = insert_alias(text, "using NotNull = JetBrains.Annotations.NotNullAttribute;")
            if new_text != text:
                save(name, new_text)
                patched.append((name, "NotNull annotation alias"))

    # 6) GameStaticGui: avoid ZString's ReadOnlySpan/IBufferWriter API, which
    #    ZString references from mscorlib in a way Roslyn can't resolve here.
    name = "GameStaticGui.cs"
    text = load(name)
    old = (
        "\t\tusing Utf16ValueStringBuilder stringBuilder = ZString.CreateStringBuilder(notNested: true);\n"
        "\t\tstringBuilder.Append(_moneyMemory);\n"
        "\t\tstringBuilder.Append(\"$ \");\n"
        "\t\tstringBuilder.Append(status);\n"
        "\t\tA_MoneyTextTextMeshProUGUI.SetText(stringBuilder);"
    )
    new = (
        "\t\tstring text = _moneyMemory.ToString() + \"$ \" + status;\n"
        "\t\tA_MoneyTextTextMeshProUGUI.SetText(text);"
    )
    if old in text:
        save(name, text.replace(old, new, 1))
        patched.append((name, "replaced ZString builder with plain string"))

    return patched


def overlay_tree(src_root, project):
    copied = 0
    if not os.path.isdir(src_root):
        return copied
    for root, dirs, files in os.walk(src_root):
        dirs.sort()
        rel_root = os.path.relpath(root, src_root)
        for name in sorted(files):
            if name == ".DS_Store":
                continue
            src = os.path.join(root, name)
            dst = os.path.join(project, rel_root, name) if rel_root != "." else os.path.join(project, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            copied += 1
    return copied


def check_guid_collisions(project, repo_root):
    seen = {}
    collisions = []
    for root, dirs, files in os.walk(project):
        for name in files:
            if not name.endswith(".meta"):
                continue
            path = os.path.join(root, name)
            try:
                text = open(path, encoding="utf-8", errors="replace").read(8192)
            except OSError:
                continue
            m = re.search(r"^guid: ([0-9a-f]{32})", text, re.M)
            if not m:
                continue
            guid = m.group(1)
            if guid in seen:
                collisions.append((guid, seen[guid], path))
            else:
                seen[guid] = path
    return collisions


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    zip_path = sys.argv[1]
    project = os.path.abspath(sys.argv[2])
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    if not os.path.isfile(zip_path):
        print("ERROR: export zip not found: " + zip_path)
        return 1

    count, total = extract_export(zip_path, project)
    print("extracted %d files (%.1f MB) from %s" % (count, total / 1e6, zip_path))

    removed = drop_paths(project)
    print("removed %d conflicting files: %s" % (len(removed), removed))

    ref_files = rename_reference_resources(project)
    print("renamed Assets/Resources/_r -> _R (%d files)" % ref_files)

    wav_files = repair_wav_headers(project)
    print("repaired %d zero-size WAV headers: %s" % (len(wav_files), ", ".join(wav_files)))

    music_files = wire_music_resources(project)
    print("wired %d music clips into Resources/mdrg_music" % music_files)

    patched = enable_editor_for_plugins(project)
    print("enabled Editor platform for %d plugin metas" % patched)

    numerics_patched = patch_numerics_ambiguities(project)
    for name, conflicts in numerics_patched:
        print("patched ambiguous Numerics usings in %s: %s" % (name, ", ".join(conflicts)))

    ilspy_patched = patch_ilspy_artifacts(project)
    for name, what in ilspy_patched:
        print("patched %s: %s" % (name, what))

    overlay_copied = overlay_tree(os.path.join(repo_root, "overlay"), project)
    print("copied %d overlay files (Live2D iOS static library etc.)" % overlay_copied)

    editor_copied = overlay_tree(os.path.join(repo_root, "unity"), project)
    print("copied %d unity editor/overlay files" % editor_copied)

    # Keep the exported built-in module manifest, but make sure the project has
    # an explicit Packages/manifest.json.
    manifest = os.path.join(project, "Packages", "manifest.json")
    if not os.path.isfile(manifest):
        os.makedirs(os.path.dirname(manifest), exist_ok=True)
        open(manifest, "w").write('{"dependencies": {}}\n')
        print("created empty Packages/manifest.json")

    collisions = check_guid_collisions(project, repo_root)
    if collisions:
        print("WARNING: %d GUID collisions:" % len(collisions))
        for guid, a, b in collisions[:20]:
            print("  %s: %s <-> %s" % (guid, a, b))
    else:
        print("no GUID collisions")

    print("prepare_project done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
