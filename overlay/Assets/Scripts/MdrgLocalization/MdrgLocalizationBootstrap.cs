using System;
using System.Collections.Generic;
using System.Reflection;
using IC.AutomaticReference;
using TMPro;
using UnityEngine;
using UnityEngine.Localization;
using UnityEngine.Localization.Metadata;
using UnityEngine.Localization.Settings;
using UnityEngine.Localization.Tables;

namespace MdrgLocalization
{
    /// <summary>
    /// Reconstructs the game's Unity Localization runtime state from the binary data
    /// extracted from the original Addressables bundles (Assets/Resources/mdrg_loc).
    /// Runs before the first scene loads so every Awake/Start in the game sees a fully
    /// initialized, synchronously usable LocalizationSettings.
    /// </summary>
    public static class MdrgLocalizationBootstrap
    {
        public const string ResourceRoot = "mdrg_loc/";
        public const string ManifestResourcePath = ResourceRoot + "manifest";
        public const string DefaultLocaleCode = "en";
        private const string LogPrefix = "[MDRG][Loc] ";

        private static readonly FieldInfo s_SharedTableGuidStringField =
            typeof(SharedTableData).GetField("m_TableCollectionNameGuidString", BindingFlags.Instance | BindingFlags.NonPublic);

        private static MdrgLocalizationSettings s_Settings;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        private static void Initialize()
        {
            if (s_Settings != null)
                return;

            try
            {
                var manifestAsset = Resources.Load<TextAsset>(ManifestResourcePath);
                if (manifestAsset == null)
                {
                    Debug.LogError(LogPrefix + "manifest not found at Resources/" + ManifestResourcePath);
                    return;
                }

                MdrgLocManifest manifest = MdrgLocManifest.Parse(manifestAsset.bytes);
                s_Settings = CreateSettings(manifest);
            }
            catch (Exception ex)
            {
                Debug.LogError(LogPrefix + "bootstrap failed: " + ex);
            }
        }

        private static MdrgLocalizationSettings CreateSettings(MdrgLocManifest manifest)
        {
            // 1. Locales and metadata
            var localeProvider = new MdrgLocalesProvider();
            var localesByCode = new Dictionary<string, Locale>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < manifest.locales.Count; i++)
            {
                MdrgLocaleInfo info = manifest.locales[i];
                if (string.IsNullOrEmpty(info.code))
                    continue;
                Locale locale = CreateLocale(info);
                localesByCode[info.code] = locale;
                localeProvider.AddLocale(locale);
            }

            // Fallback metadata needs all Locales to exist first.
            for (int i = 0; i < manifest.locales.Count; i++)
            {
                MdrgLocaleInfo info = manifest.locales[i];
                if (string.IsNullOrEmpty(info.fallbackCode))
                    continue;
                Locale locale;
                Locale fallback;
                if (localesByCode.TryGetValue(info.code, out locale) &&
                    localesByCode.TryGetValue(info.fallbackCode, out fallback) &&
                    locale != null && fallback != null && locale != fallback)
                {
                    locale.Metadata.AddMetadata(new FallbackLocale(fallback));
                }
            }

            // 2. Shared table data (key/id maps for every table collection)
            var sharedTables = new List<SharedTableData>(manifest.sharedTables.Count);
            for (int i = 0; i < manifest.sharedTables.Count; i++)
            {
                MdrgSharedTableInfo info = manifest.sharedTables[i];
                if (string.IsNullOrEmpty(info.guid) || string.IsNullOrEmpty(info.name))
                    continue;
                var shared = ScriptableObject.CreateInstance<SharedTableData>();
                shared.name = info.name;
                shared.TableCollectionName = info.name;
                SetSharedTableGuid(shared, info.guid);
                for (int e = 0; e < info.entries.Count; e++)
                {
                    KeyValuePair<string, long> entry = info.entries[e];
                    shared.AddKey(entry.Key ?? string.Empty, entry.Value);
                }
                sharedTables.Add(shared);
            }

            // 3. String database + table provider
            var tableProvider = new MdrgTableProvider(sharedTables);
            var stringDatabase = new MdrgStringDatabase();
            stringDatabase.Configure(sharedTables, tableProvider);

            // 4. Settings object
            var settings = ScriptableObject.CreateInstance<MdrgLocalizationSettings>();
            settings.name = "Localization Settings (MDRG runtime)";
            settings.SetAvailableLocales(localeProvider);
            settings.SetAssetDatabase(new LocalizedAssetDatabase());
            settings.SetStringDatabase(stringDatabase);

            List<IStartupLocaleSelector> selectors = settings.GetStartupLocaleSelectors();
            if (selectors == null)
            {
                selectors = new List<IStartupLocaleSelector>();
                var selectorsField = typeof(LocalizationSettings).GetField(
                    "m_StartupSelectors", BindingFlags.Instance | BindingFlags.NonPublic);
                if (selectorsField != null)
                    selectorsField.SetValue(settings, selectors);
            }
            selectors.Clear();
            selectors.Add(new CommandLineLocaleSelector());
            selectors.Add(new PlayerPrefLocaleSelector());
            selectors.Add(new SystemLocaleSelector());
            selectors.Add(new SpecificLocaleSelector { LocaleId = new LocaleIdentifier(DefaultLocaleCode) });

            LocalizationSettings.Instance = settings;

            Locale projectLocale = localeProvider.GetLocale(new LocaleIdentifier(DefaultLocaleCode));
            if (projectLocale == null && localeProvider.Locales.Count > 0)
                projectLocale = localeProvider.Locales[0];
            LocalizationSettings.ProjectLocale = projectLocale;

            // Resolve SelectedLocale immediately so the first frame already has it, then
            // run the IInitialize hooks the package's InitializationOperation would call
            // (PlayerPrefLocaleSelector records the chosen code in PlayerPrefs).
            Locale selected = settings.GetSelectedLocale();
            for (int i = 0; i < selectors.Count; i++)
            {
                var initializable = selectors[i] as IInitialize;
                if (initializable != null)
                    initializable.PostInitialization(settings);
            }

            Debug.Log(LogPrefix + "initialized: locales=" + localeProvider.Locales.Count +
                      ", sharedTables=" + sharedTables.Count +
                      ", project=" + (projectLocale != null ? projectLocale.Identifier.Code : "<null>") +
                      ", selected=" + (selected != null ? selected.Identifier.Code : "<null>"));

            RunSelfTest(stringDatabase);
            return settings;
        }

        private static Locale CreateLocale(MdrgLocaleInfo info)
        {
            var locale = ScriptableObject.CreateInstance<Locale>();
            locale.name = info.code;
            locale.Identifier = new LocaleIdentifier(info.code);
            locale.LocaleName = string.IsNullOrEmpty(info.localeName) ? info.code : info.localeName;
            locale.SortOrder = (ushort)Mathf.Clamp(info.sortOrder, 0, ushort.MaxValue);
            locale.UseCustomFormatter = info.useCustom;
            locale.CustomFormatterCode = info.customCode ?? string.Empty;

            if (info.hasNameMd)
            {
                locale.Metadata.AddMetadata(new LocaleName
                {
                    name = info.nameMd ?? string.Empty,
                    nameInEnglish = info.nameInEnglishMd ?? string.Empty,
                });
            }

            if (info.hasProgressMd)
            {
                locale.Metadata.AddMetadata(new LocaleTranslationProgress
                {
                    fullProgress = info.fullProgress,
                    fullProgressMT = info.fullProgressMT,
                });
            }

            if (info.hasCharsMd)
            {
                locale.Metadata.AddMetadata(new Characters
                {
                    characters = info.charsMd ?? string.Empty,
                });
            }

            if (info.hasFonts && info.fonts != null && info.fonts.Length >= MdrgLocManifest.FontRefCount)
            {
                locale.Metadata.AddMetadata(new LocaleFontMetadata
                {
                    mainFontRef = CreateFontRef(info.fonts[0]),
                    commisionerFontRef = CreateFontRef(info.fonts[1]),
                    notoSansFontRef = CreateFontRef(info.fonts[2]),
                    fontartoFontRef = CreateFontRef(info.fonts[3]),
                    monospaceFontRef = CreateFontRef(info.fonts[4]),
                });
            }

            return locale;
        }

        private static SerializableAutomaticReference<TMP_FontAsset> CreateFontRef(MdrgFontRefInfo info)
        {
            var reference = new SerializableAutomaticReference<TMP_FontAsset>();
            reference.resourcesReferenceLoader = new ResourcesReferenceLoader
            {
                path = info.path ?? string.Empty,
                assetGuid = info.assetGuid ?? string.Empty,
                assetLocalId = info.assetLocalId,
                isEmpty = info.isEmpty,
                isInResourcesFolder = info.isInResourcesFolder,
                isMainAsset = info.isMainAsset,
            };
            return reference;
        }

        private static void SetSharedTableGuid(SharedTableData shared, string guid)
        {
            if (s_SharedTableGuidStringField == null)
            {
                Debug.LogError(LogPrefix + "SharedTableData.m_TableCollectionNameGuidString field not found");
                return;
            }
            s_SharedTableGuidStringField.SetValue(shared, guid.ToLowerInvariant());
            shared.OnAfterDeserialize();
        }

        /// <summary>
        /// Cheap launch-time smoke test of the whole lookup chain: GUID table
        /// reference -> SharedTableData -> provider table -> entry + SmartFormat lookup.
        /// </summary>
        private static void RunSelfTest(MdrgStringDatabase database)
        {
            try
            {
                Locale selectedLocaleForFonts = LocalizationSettings.SelectedLocale;
                if (selectedLocaleForFonts != null)
                {
                    string fontSummary = "";
                    bool fontsOk = true;
                    for (int ft = 0; ft < 5; ft++)
                    {
                        LocaleFontMetadata.FontType fontType = (LocaleFontMetadata.FontType)ft;
                        TMP_FontAsset font = LocaleFontMetadata.GetFont(selectedLocaleForFonts, fontType);
                        bool hasMaterial = font != null && font.material != null;
                        bool hasShader = hasMaterial && font.material.shader != null;
                        int atlasCount = (font != null && font.atlasTextures != null) ? font.atlasTextures.Length : 0;
                        Texture2D atlas0 = (atlasCount > 0) ? font.atlasTextures[0] : null;
                        bool hasAtlas = atlas0 != null && atlas0.width > 0 && atlas0.height > 0;
                        if (font == null || !hasMaterial || !hasShader || !hasAtlas)
                            fontsOk = false;
                        fontSummary += " " + fontType + "=" + (font != null ? font.name : "<null>")
                            + (hasMaterial ? "+mat" : "+NOMAT")
                            + (hasShader ? "+shader" : "+NOSHADER")
                            + (hasAtlas ? ("+atlas(" + atlas0.width + "x" + atlas0.height + ")") : "+NOATLAS");
                    }
                    string code = selectedLocaleForFonts.Identifier.Code;
                    bool blackFontarto = code == "ja" || code == "zh-Hans" || code == "ko"
                        || code == "th" || code == "zh-Hant";
                    Debug.Log(LogPrefix + "self-test fonts: locale=" + code + " ok=" + fontsOk + fontSummary);
                    Debug.Log(LogPrefix + "self-test fontarto color rule: locale=" + code
                        + " -> " + (blackFontarto ? "black" : "white")
                        + " (LocalizeTextMeshProFont.ApplyLocale)");
                }
            }
            catch (Exception ex)
            {
                Debug.LogWarning(LogPrefix + "font self-test exception: " + ex);
            }

            try
            {
                Locale selected = LocalizationSettings.SelectedLocale;
                if (selected == null)
                    return;

                long probeId = LOC.UI.KeyID.UI_Achievements;
                StringTable table = database.GetTable(LOC.UI.TABLE_REFERENCE, selected);
                if (table == null || table.Count == 0)
                {
                    Debug.LogWarning(LogPrefix + "self-test failed: UI table entries=" +
                                     (table != null ? table.Count : -1));
                    return;
                }

                StringTableEntry entry = table.GetEntry(probeId);
                string value = database.GetLocalizedString(
                    LOC.UI.TABLE_REFERENCE, probeId, null, FallbackBehavior.UseProjectSettings);
                Debug.Log(LogPrefix + "self-test: UI table entries=" + table.Count +
                          ", probeEntry=" + (entry != null) +
                          ", probeSmart=" + (entry != null && entry.IsSmart) +
                          ", localized=" + (value != null) +
                          (entry != null && !string.IsNullOrEmpty(entry.Value) ? " ok" : " empty"));
            }
            catch (Exception ex)
            {
                Debug.LogWarning(LogPrefix + "self-test exception: " + ex);
            }
        }
    }
}
