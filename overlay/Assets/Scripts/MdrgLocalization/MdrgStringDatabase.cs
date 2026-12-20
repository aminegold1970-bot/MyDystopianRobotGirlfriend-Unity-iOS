using System;
using System.Collections.Generic;
using System.Reflection;
using UnityEngine;
using UnityEngine.AddressableAssets;
using UnityEngine.Localization;
using UnityEngine.Localization.Settings;
using UnityEngine.Localization.Tables;
using UnityEngine.ResourceManagement.AsyncOperations;

namespace MdrgLocalization
{
    /// <summary>
    /// Builds StringTables on demand from the binary tables extracted from the
    /// original Addressables bundles (Resources/mdrg_loc/&lt;locale&gt;__&lt;guid&gt;.bytes).
    /// </summary>
    public sealed class MdrgTableProvider : ITableProvider
    {
        private readonly Dictionary<string, SharedTableData> m_SharedByName =
            new Dictionary<string, SharedTableData>(StringComparer.Ordinal);
        private readonly Dictionary<string, StringTable> m_TableCache =
            new Dictionary<string, StringTable>(StringComparer.Ordinal);

        public MdrgTableProvider(IList<SharedTableData> sharedTables)
        {
            if (sharedTables == null)
                return;
            for (int i = 0; i < sharedTables.Count; i++)
            {
                var shared = sharedTables[i];
                if (shared == null || string.IsNullOrEmpty(shared.TableCollectionName))
                    continue;
                m_SharedByName[shared.TableCollectionName] = shared;
            }
        }

        public void ClearCache()
        {
            m_TableCache.Clear();
        }

        public AsyncOperationHandle<TTable> ProvideTableAsync<TTable>(string tableCollectionName, Locale locale)
            where TTable : LocalizationTable
        {
            if (string.IsNullOrEmpty(tableCollectionName) || locale == null)
                return default(AsyncOperationHandle<TTable>);

            if (typeof(TTable) != typeof(StringTable) && !typeof(TTable).IsAssignableFrom(typeof(StringTable)))
                return default(AsyncOperationHandle<TTable>);

            SharedTableData shared;
            if (!m_SharedByName.TryGetValue(tableCollectionName, out shared))
            {
                Debug.LogWarning("[MDRG][Loc] Unknown string table collection: " + tableCollectionName);
                return default(AsyncOperationHandle<TTable>);
            }

            string code = locale.Identifier.Code;
            string guid = shared.TableCollectionNameGuid.ToString("N");
            string cacheKey = code + "__" + guid;

            StringTable table;
            if (!m_TableCache.TryGetValue(cacheKey, out table))
            {
                table = BuildTable(locale, shared, code, guid, tableCollectionName);
                m_TableCache[cacheKey] = table;
            }

            return Addressables.ResourceManager.CreateCompletedOperation<TTable>((TTable)(object)table, null);
        }

        private static StringTable BuildTable(Locale locale, SharedTableData shared, string code, string guid, string collectionName)
        {
            var table = ScriptableObject.CreateInstance<StringTable>();
            table.name = collectionName + " (" + code + ")";
            table.LocaleIdentifier = locale.Identifier;
            table.SharedData = shared;

            var asset = Resources.Load<TextAsset>(MdrgLocalizationBootstrap.ResourceRoot + code + "__" + guid);
            if (asset == null)
            {
                // No table file for this locale/collection pair: empty table so
                // the localization package falls back to the fallback locale.
                return table;
            }

            try
            {
                MdrgTableData data = MdrgLocManifest.ParseTable(asset.bytes);
                for (int i = 0; i < data.entries.Count; i++)
                {
                    MdrgTableEntryInfo item = data.entries[i];
                    if (item.id == 0)
                        continue;
                    StringTableEntry entry = table.AddEntry(item.id, item.text ?? string.Empty);
                    if (entry != null && item.smart)
                        entry.IsSmart = true;
                }
            }
            catch (Exception ex)
            {
                Debug.LogError("[MDRG][Loc] Failed to read table " + code + "__" + guid + ": " + ex);
            }

            return table;
        }
    }

    /// <summary>
    /// LocalizedStringDatabase subclass that keeps the package's real lookup,
    /// fallback and SmartFormat machinery but re-registers the in-memory shared
    /// table data after locale changes (base.OnLocaleChanged releases them).
    /// </summary>
    public sealed class MdrgStringDatabase : LocalizedStringDatabase
    {
        private static PropertyInfo s_SharedOpsProperty;
        private static FieldInfo s_SharedOpsField;
        private static bool s_SharedOpsResolved;

        private readonly List<SharedTableData> m_SharedTables = new List<SharedTableData>();
        private MdrgTableProvider m_Provider;

        public void Configure(IList<SharedTableData> sharedTables, MdrgTableProvider provider)
        {
            m_Provider = provider;
            m_SharedTables.Clear();
            if (sharedTables != null)
                m_SharedTables.AddRange(sharedTables);

            TableProvider = provider;
            UseFallback = true;
            MissingTranslationState = MissingTranslationBehavior.ShowMissingTranslationMessage;
            NoTranslationFoundMessage = "No translation found for '{key}'({keyId}) in {table.TableCollectionName}";
            SmartFormatter = MdrgSmartFormatFactory.Create();
            PopulateSharedTableDataOperations();
        }

        public override void OnLocaleChanged(Locale locale)
        {
            base.OnLocaleChanged(locale);
            if (m_Provider != null)
                m_Provider.ClearCache();
            PopulateSharedTableDataOperations();
        }

        private void PopulateSharedTableDataOperations()
        {
            Dictionary<Guid, AsyncOperationHandle<SharedTableData>> ops = GetSharedTableDataOperations(this);
            if (ops == null)
            {
                Debug.LogError("[MDRG][Loc] Could not access LocalizedDatabase.SharedTableDataOperations");
                return;
            }

            ops.Clear();
            for (int i = 0; i < m_SharedTables.Count; i++)
            {
                SharedTableData shared = m_SharedTables[i];
                if (shared == null || shared.TableCollectionNameGuid == Guid.Empty)
                    continue;
                ops[shared.TableCollectionNameGuid] = Addressables.ResourceManager.CreateCompletedOperation(shared, null);
            }
        }

        private static Dictionary<Guid, AsyncOperationHandle<SharedTableData>> GetSharedTableDataOperations(LocalizedStringDatabase database)
        {
            if (!s_SharedOpsResolved)
            {
                s_SharedOpsResolved = true;
                Type baseType = typeof(LocalizedStringDatabase).BaseType;
                if (baseType != null)
                {
                    s_SharedOpsProperty = baseType.GetProperty("SharedTableDataOperations", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
                    if (s_SharedOpsProperty == null)
                        s_SharedOpsField = baseType.GetField("<SharedTableDataOperations>k__BackingField", BindingFlags.Instance | BindingFlags.NonPublic);
                }
            }

            if (s_SharedOpsProperty != null)
                return s_SharedOpsProperty.GetValue(database, null) as Dictionary<Guid, AsyncOperationHandle<SharedTableData>>;
            if (s_SharedOpsField != null)
                return s_SharedOpsField.GetValue(database) as Dictionary<Guid, AsyncOperationHandle<SharedTableData>>;
            return null;
        }
    }
}
