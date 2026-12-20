using System;
using UnityEngine;
using UnityEngine.Localization.SmartFormat;
using UnityEngine.Localization.SmartFormat.Core.Extensions;
using UnityEngine.Localization.SmartFormat.Extensions;

namespace MdrgLocalization
{
    /// <summary>
    /// Rebuilds the SmartFormat pipeline that the original LocalizationSettings asset
    /// serialized (see LocalizationSettings_098.raw):
    ///   Sources:     FlowchartSource, GameVariablesSource, ListFormatter,
    ///                PersistentVariablesSource, DictionarySource, ValueTupleSource,
    ///                XmlSource, ReflectionSource, DefaultSource
    ///   Formatters:  SimpleLocalizedStringJsonFormatter, BetterPluralLocalizationFormatter,
    ///                ConditionalFormatter, TimeFormatter, XElementFormatter,
    ///                ChooseFormatter, SubStringFormatter, IsMatchFormatter, DefaultFormatter
    /// The game's custom sources/formatters are in Assembly-CSharp and hook into
    /// Fungus flowcharts, GameVariables and its baked-argument JSON format.
    /// </summary>
    public static class MdrgSmartFormatFactory
    {
        public static SmartFormatter Create()
        {
            var formatter = new SmartFormatter();
            var listFormatter = new ListFormatter(formatter);

            // Source evaluation order matters: FlowchartSource/GameVariablesSource must
            // run before ReflectionSource, and ListFormatter before the other value sources.
            formatter.AddExtensions(
                new FlowchartSource(),
                new GameVariablesSource(),
                listFormatter,
                new PersistentVariablesSource(formatter),
                new DictionarySource(formatter),
                new ValueTupleSource(formatter),
                new XmlSource(formatter),
                new ReflectionSource(formatter),
                new DefaultSource(formatter));

            var pluralFormatter = new BetterPluralLocalizationFormatter();
            pluralFormatter.DefaultTwoLetterISOLanguageName = "en";

            formatter.AddExtensions(
                new SimpleLocalizedStringJsonFormatter(),
                pluralFormatter,
                new ConditionalFormatter(),
                new TimeFormatter(),
                new XElementFormatter(),
                new ChooseFormatter(),
                new SubStringFormatter(),
                new IsMatchFormatter(),
                new DefaultFormatter());

            // Unity calls OnAfterDeserialize on serialized extensions when loading the
            // original asset; several formatters (e.g. SimpleLocalizedStringJsonFormatter)
            // only receive their Names there.
            RunAfterDeserialize(formatter);
            return formatter;
        }

        private static void RunAfterDeserialize(SmartFormatter formatter)
        {
            for (int i = 0; i < formatter.SourceExtensions.Count; i++)
            {
                var receiver = formatter.SourceExtensions[i] as ISerializationCallbackReceiver;
                if (receiver != null)
                    receiver.OnAfterDeserialize();
            }
            for (int i = 0; i < formatter.FormatterExtensions.Count; i++)
            {
                var receiver = formatter.FormatterExtensions[i] as ISerializationCallbackReceiver;
                if (receiver != null)
                    receiver.OnAfterDeserialize();
            }
            formatter.OnAfterDeserialize();
        }
    }
}
