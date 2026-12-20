using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEngine;

/// <summary>
/// Binary manifest produced by scripts/extract_localization.py (format version 2).
/// Layout (little endian):
///   i32 magic, i32 version, i32 localeCount
///   locale: str code, str localeName, i32 sortOrder, bool useCustom, str customCode,
///           bool hasNameMd [str name, str nameInEnglish],
///           bool hasProgressMd [f32 fullProgress, f32 f32 fullProgressMT],
///           bool hasCharsMd [str characters],
///           bool hasFonts [5 x (str path, str assetGuid, i64 assetLocalId, bool isEmpty, bool isInResourcesFolder, bool isMainAsset)],
///           str fallbackCode
///   i32 sharedCount
///   shared: str guid, str name, i32 entryCount, entryCount x (str key, i64 id)
/// Strings use the standard BinaryReader 7-bit length prefixed UTF-8 encoding.
/// </summary>
public sealed class MdrgFontRefInfo
{
    public string path;
    public string assetGuid;
    public long assetLocalId;
    public bool isEmpty;
    public bool isInResourcesFolder;
    public bool isMainAsset;
}

public sealed class MdrgLocaleInfo
{
    public string code;
    public string localeName;
    public int sortOrder;
    public bool useCustom;
    public string customCode;
    public bool hasNameMd;
    public string nameMd;
    public string nameInEnglishMd;
    public bool hasProgressMd;
    public float fullProgress;
    public float fullProgressMT;
    public bool hasCharsMd;
    public string charsMd;
    public bool hasFonts;
    public MdrgFontRefInfo[] fonts;
    public string fallbackCode;
}

public sealed class MdrgSharedTableInfo
{
    public string guid;
    public string name;
    public readonly List<KeyValuePair<string, long>> entries = new List<KeyValuePair<string, long>>();
}

public sealed class MdrgTableEntryInfo
{
    public long id;
    public string text;
    public bool smart;
}

public sealed class MdrgTableData
{
    public readonly List<MdrgTableEntryInfo> entries = new List<MdrgTableEntryInfo>();
}

public sealed class MdrgLocManifest
{
    public const int ManifestMagic = 0x4D445247;
    public const int TableMagic = 0x4D445431;
    public const int FormatVersion = 2;
    public const int FontRefCount = 5;

    public readonly List<MdrgLocaleInfo> locales = new List<MdrgLocaleInfo>();
    public readonly List<MdrgSharedTableInfo> sharedTables = new List<MdrgSharedTableInfo>();
    public readonly Dictionary<string, MdrgLocaleInfo> localesByCode = new Dictionary<string, MdrgLocaleInfo>(StringComparer.OrdinalIgnoreCase);
    public readonly Dictionary<string, MdrgSharedTableInfo> sharedByGuid = new Dictionary<string, MdrgSharedTableInfo>(StringComparer.OrdinalIgnoreCase);
    public readonly Dictionary<string, MdrgSharedTableInfo> sharedByName = new Dictionary<string, MdrgSharedTableInfo>(StringComparer.Ordinal);

    public static MdrgLocManifest Parse(byte[] data)
    {
        if (data == null || data.Length < 12)
            throw new InvalidDataException("Localization manifest is empty or truncated");

        var manifest = new MdrgLocManifest();
        using (var stream = new MemoryStream(data, false))
        using (var reader = new BinaryReader(stream, Encoding.UTF8))
        {
            int magic = reader.ReadInt32();
            if (magic != ManifestMagic)
                throw new InvalidDataException("Bad localization manifest magic 0x" + magic.ToString("X8"));
            int version = reader.ReadInt32();
            if (version != FormatVersion)
                throw new InvalidDataException("Unsupported localization manifest version " + version + " (expected " + FormatVersion + ")");

            int localeCount = reader.ReadInt32();
            if (localeCount < 0 || localeCount > 4096)
                throw new InvalidDataException("Bad locale count " + localeCount);

            for (int i = 0; i < localeCount; i++)
            {
                var info = new MdrgLocaleInfo();
                info.code = reader.ReadString();
                info.localeName = reader.ReadString();
                info.sortOrder = reader.ReadInt32();
                info.useCustom = reader.ReadBoolean();
                info.customCode = reader.ReadString();

                info.hasNameMd = reader.ReadBoolean();
                if (info.hasNameMd)
                {
                    info.nameMd = reader.ReadString();
                    info.nameInEnglishMd = reader.ReadString();
                }

                info.hasProgressMd = reader.ReadBoolean();
                if (info.hasProgressMd)
                {
                    info.fullProgress = reader.ReadSingle();
                    info.fullProgressMT = reader.ReadSingle();
                }

                info.hasCharsMd = reader.ReadBoolean();
                if (info.hasCharsMd)
                    info.charsMd = reader.ReadString();

                info.hasFonts = reader.ReadBoolean();
                if (info.hasFonts)
                {
                    info.fonts = new MdrgFontRefInfo[FontRefCount];
                    for (int f = 0; f < FontRefCount; f++)
                    {
                        var font = new MdrgFontRefInfo();
                        font.path = reader.ReadString();
                        font.assetGuid = reader.ReadString();
                        font.assetLocalId = reader.ReadInt64();
                        font.isEmpty = reader.ReadBoolean();
                        font.isInResourcesFolder = reader.ReadBoolean();
                        font.isMainAsset = reader.ReadBoolean();
                        info.fonts[f] = font;
                    }
                }

                info.fallbackCode = reader.ReadString();
                manifest.locales.Add(info);
                if (!string.IsNullOrEmpty(info.code))
                    manifest.localesByCode[info.code] = info;
            }

            int sharedCount = reader.ReadInt32();
            if (sharedCount < 0 || sharedCount > 4096)
                throw new InvalidDataException("Bad shared table count " + sharedCount);

            for (int i = 0; i < sharedCount; i++)
            {
                var shared = new MdrgSharedTableInfo();
                shared.guid = reader.ReadString();
                shared.name = reader.ReadString();
                int entryCount = reader.ReadInt32();
                if (entryCount < 0 || entryCount > 5000000)
                    throw new InvalidDataException("Bad shared entry count " + entryCount + " for table " + shared.name);
                shared.entries.Capacity = entryCount;
                for (int e = 0; e < entryCount; e++)
                {
                    string key = reader.ReadString();
                    long id = reader.ReadInt64();
                    shared.entries.Add(new KeyValuePair<string, long>(key, id));
                }
                manifest.sharedTables.Add(shared);
                if (!string.IsNullOrEmpty(shared.guid))
                    manifest.sharedByGuid[shared.guid] = shared;
                if (!string.IsNullOrEmpty(shared.name))
                    manifest.sharedByName[shared.name] = shared;
            }
        }
        return manifest;
    }

    public static MdrgTableData ParseTable(byte[] data)
    {
        if (data == null || data.Length < 12)
            throw new InvalidDataException("Localization table is empty or truncated");

        var table = new MdrgTableData();
        using (var stream = new MemoryStream(data, false))
        using (var reader = new BinaryReader(stream, Encoding.UTF8))
        {
            int magic = reader.ReadInt32();
            if (magic != TableMagic)
                throw new InvalidDataException("Bad localization table magic 0x" + magic.ToString("X8"));
            int version = reader.ReadInt32();
            if (version != FormatVersion)
                throw new InvalidDataException("Unsupported localization table version " + version + " (expected " + FormatVersion + ")");
            int entryCount = reader.ReadInt32();
            if (entryCount < 0 || entryCount > 5000000)
                throw new InvalidDataException("Bad table entry count " + entryCount);
            table.entries.Capacity = entryCount;
            for (int i = 0; i < entryCount; i++)
            {
                var entry = new MdrgTableEntryInfo();
                entry.id = reader.ReadInt64();
                entry.text = reader.ReadString();
                entry.smart = reader.ReadBoolean();
                table.entries.Add(entry);
            }
        }
        return table;
    }
}
