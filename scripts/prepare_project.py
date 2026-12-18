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
import zipfile

EXPORT_PREFIX = "mdrg/ExportedProject/"

# Engine-module DLLs that AssetRipper dumped into Assets/Plugins although the
# editor already provides them (and nothing in the game references them).
DROP_PLUGIN_DLLS = {
    "UnityEngine.AdaptivePerformanceModule.dll",
    "UnityEngine.UnityConsentModule.dll",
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

    patched = enable_editor_for_plugins(project)
    print("enabled Editor platform for %d plugin metas" % patched)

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
