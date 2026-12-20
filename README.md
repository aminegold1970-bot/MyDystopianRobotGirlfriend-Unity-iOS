# My Dystopian Robot Girlfriend — native Unity iOS port

Native Unity port of **My Dystopian Robot Girlfriend 0.98.2** (Incontinent Cell),
reconstructed from the official **macOS Mono** build (which ships the game code as
managed C# IL in `GameAssembly.dll` + PDBs) and rebuilt for iOS through GitHub Actions.

## Pipeline

1. `scripts/fetch_mac_build.py` downloads and extracts the pinned macOS Mono build
   from the official 0.98.2 release list
   (pixeldrain `ScFT3smR`, file `wpdBkezM`), verified by size and SHA-256.
2. GitHub Actions runs AssetRipper CLI `full-project` export on the Mac app bundle to
   reconstruct a Unity 6000.3 project with assets, scenes, decompiled scripts and
   managed plugin assemblies.
3. A Unity `6000.3.30f1` batch build (with iOS Build Support) produces the Xcode project,
   archived unsigned into an IPA.

## Workflows

- `AssetRipper export (Mac Mono)` — `.github/workflows/export.yml`
- `iOS unsigned IPA` — `.github/workflows/ios.yml` (added after export verification)

## Legal

Game assets, code and trademarks remain the property of Incontinent Cell and their
respective owners. Personal preservation/porting effort only.
