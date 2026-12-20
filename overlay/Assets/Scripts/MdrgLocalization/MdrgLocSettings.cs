using System;
using UnityEngine;
using UnityEngine.AddressableAssets;
using UnityEngine.Localization;
using UnityEngine.Localization.Settings;
using UnityEngine.ResourceManagement.AsyncOperations;

namespace MdrgLocalization
{
    /// <summary>
    /// LocalizationSettings subclass for the native port. The project does not ship
    /// the original Unity Localization settings asset or Addressables catalogs, so the
    /// settings are built in memory by <see cref="MdrgLocalizationBootstrap"/> and the
    /// initialization operation completes synchronously (game code reads .Result
    /// directly and awaits InitializationOperation with UniTask).
    /// </summary>
    public sealed class MdrgLocalizationSettings : LocalizationSettings
    {
        private AsyncOperationHandle<LocalizationSettings> m_CompletedInitHandle;

        public override AsyncOperationHandle<LocalizationSettings> GetInitializationOperation()
        {
            if (!m_CompletedInitHandle.IsValid())
            {
                m_CompletedInitHandle = Addressables.ResourceManager
                    .CreateCompletedOperation<LocalizationSettings>(this, null);
            }
            return m_CompletedInitHandle;
        }

        protected override Locale SelectLocaleUsingStartupSelectors()
        {
            try
            {
                return base.SelectLocaleUsingStartupSelectors();
            }
            catch (Exception ex)
            {
                // Never leave the game without a locale if a platform selector
                // (e.g. the iOS preferred-language P/Invoke) fails.
                Debug.LogWarning("[MDRG][Loc] Startup locale selection failed: " + ex);
                var available = GetAvailableLocales();
                if (available != null)
                {
                    var en = available.GetLocale(new LocaleIdentifier("en"));
                    if (en != null)
                        return en;
                    if (available.Locales != null && available.Locales.Count > 0)
                        return available.Locales[0];
                }
                return null;
            }
        }
    }
}
