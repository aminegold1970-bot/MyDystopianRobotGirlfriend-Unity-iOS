using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;
using UnityEngine.Localization;
using UnityEngine.Localization.Settings;

namespace MdrgLocalization
{
    /// <summary>
    /// Minimal ILocalesProvider backed by the Locale assets built in memory by
    /// <see cref="MdrgLocalizationBootstrap"/>. Mirrors UnityEngine.Localization's
    /// LocalesProvider lookup, sorting and fallback behavior without pulling
    /// Addressables assets. It intentionally does not implement IPreloadRequired so
    /// selection completes synchronously.
    /// </summary>
    public sealed class MdrgLocalesProvider : ILocalesProvider
    {
        private readonly List<Locale> m_Locales = new List<Locale>();

        public List<Locale> Locales => m_Locales;

        public Locale GetLocale(LocaleIdentifier id)
        {
            for (int i = 0; i < m_Locales.Count; i++)
            {
                var locale = m_Locales[i];
                if (locale == null)
                    continue;
                if (locale.Identifier.Equals(id))
                    return locale;
            }
            return FindFallbackLocale(id);
        }

        public Locale GetLocale(string code) => GetLocale(new LocaleIdentifier(code));

        public Locale GetLocale(SystemLanguage systemLanguage) => GetLocale(new LocaleIdentifier(systemLanguage));

        public void AddLocale(Locale locale)
        {
            if (locale == null)
                return;

            // Match LocalesProvider.AddLocale: reject duplicate identifiers and keep
            // the list sorted by Locale.CompareTo (SortOrder then LocaleName).
            for (int i = 0; i < m_Locales.Count; i++)
            {
                var existing = m_Locales[i];
                if (existing != null && existing.Identifier == locale.Identifier)
                {
                    Debug.LogWarning("[MDRG][Loc] Ignoring duplicate locale " + locale + " (" + locale.Identifier + ")");
                    return;
                }
            }

            int index = m_Locales.BinarySearch(locale);
            if (index < 0)
                m_Locales.Insert(~index, locale);
        }

        public bool RemoveLocale(Locale locale)
        {
            if (locale == null)
                return false;
            bool removed = m_Locales.Remove(locale);
            if (removed)
            {
                var settings = LocalizationSettings.GetInstanceDontCreateDefault();
                if (settings != null)
                    settings.OnLocaleRemoved(locale);
            }
            return removed;
        }

        public Locale FindFallbackLocale(LocaleIdentifier localeIdentifier)
        {
            var cultureInfo = localeIdentifier.CultureInfo;
            if (cultureInfo == null)
                return null;

            Locale locale = null;
            cultureInfo = cultureInfo.Parent;
            while (cultureInfo != CultureInfo.InvariantCulture && locale == null)
            {
                locale = GetLocale(new LocaleIdentifier(cultureInfo));
                cultureInfo = cultureInfo.Parent;
            }
            return locale;
        }
    }
}
