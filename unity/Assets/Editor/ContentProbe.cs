using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using UnityEditor;
using UnityEngine;

/// <summary>
/// Batch-mode probe: extracts the Addressables binary catalog text and lists the
/// assets inside the exported StandaloneOSX Addressables bundles. The results
/// are written to UnityProject/content-probe/ and uploaded as a CI artifact.
/// Uses reflection so that it compiles against the player-only Addressables and
/// Localization plugin assemblies exported from the original build.
/// </summary>
public static class ContentProbe
{
	private static readonly BindingFlags AnyInstance = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
	private static readonly BindingFlags AnyStatic = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;

	public static void Run()
	{
		string projectRoot = Path.GetDirectoryName(Application.dataPath);
		string outDir = Path.Combine(projectRoot, "content-probe");
		Directory.CreateDirectory(outDir);
		try
		{
			int catalogLines = DumpCatalog(Path.Combine(outDir, "catalog.txt"));
			Debug.Log("[Probe] catalog lines: " + catalogLines);
			DumpBundles(Path.Combine(outDir, "bundles.txt"), Path.Combine(outDir, "assets.txt"));
			Debug.Log("[Probe] done");
		}
		catch (Exception e)
		{
			Debug.LogError("[Probe] failed: " + e);
			if (Application.isBatchMode)
			{
				EditorApplication.Exit(1);
			}
		}
	}

	private static int DumpCatalog(string outPath)
	{
		string catalogPath = Path.Combine(Application.dataPath, "StreamingAssets", "aa", "catalog.bin");
		var lines = new List<string>();
		lines.Add("# catalog: " + catalogPath + " (" + new FileInfo(catalogPath).Length + " bytes)");
		Assembly addrAsm = typeof(UnityEngine.AddressableAssets.Addressables).Assembly;
		Type ccdType = addrAsm.GetType("UnityEngine.AddressableAssets.ResourceLocators.ContentCatalogData");
		lines.Add("# ContentCatalogData: " + (ccdType == null ? "NULL" : ccdType.AssemblyQualifiedName));
		if (ccdType == null)
		{
			File.WriteAllLines(outPath, lines.ToArray());
			return 0;
		}
		MethodInfo load = ccdType.GetMethods(AnyStatic)
			.FirstOrDefault(m => m.Name == "LoadFromFile" && m.GetParameters().Length == 2 && m.GetParameters()[0].ParameterType == typeof(string));
		lines.Add("# LoadFromFile: " + (load == null ? "NULL" : load.ToString()));
		if (load == null)
		{
			File.WriteAllLines(outPath, lines.ToArray());
			return 0;
		}
		object catalog = load.Invoke(null, new object[] { catalogPath, true });
		MethodInfo createLocator = ccdType.GetMethod("CreateCustomLocator", AnyInstance)
			?? ccdType.GetMethod("CreateLocator", AnyInstance);
		lines.Add("# createLocator: " + (createLocator == null ? "NULL" : createLocator.ToString()));
		if (createLocator == null)
		{
			File.WriteAllLines(outPath, lines.ToArray());
			return 0;
		}
		object[] args = createLocator.GetParameters().Length == 2
			? new object[] { "", null }
			: (createLocator.GetParameters().Length == 1 ? new object[] { null } : new object[0]);
		object locator = createLocator.Invoke(catalog, args);
		lines.Add("# locator: " + (locator == null ? "NULL" : locator.GetType().FullName));
		if (locator == null)
		{
			File.WriteAllLines(outPath, lines.ToArray());
			return 0;
		}
		Type locType = locator.GetType();
		PropertyInfo keysProp = locType.GetProperty("Keys", AnyInstance);
		MethodInfo locateMethod = locType.GetMethods(AnyInstance).FirstOrDefault(m => m.Name == "Locate" && m.GetParameters().Length == 3);
		lines.Add("# Locate: " + (locateMethod == null ? "NULL" : locateMethod.ToString()));
		if (keysProp == null || locateMethod == null)
		{
			File.WriteAllLines(outPath, lines.ToArray());
			return 0;
		}
		var keys = new List<object>();
		foreach (object k in (IEnumerable)keysProp.GetValue(locator))
		{
			keys.Add(k);
		}
		lines.Add("# keys: " + keys.Count);
		int count = 0;
		foreach (object key in keys)
		{
			object[] locateArgs = new object[] { key, typeof(object), null };
			bool ok = false;
			try
			{
				ok = (bool)locateMethod.Invoke(locator, locateArgs);
			}
			catch (Exception e)
			{
				lines.Add("KEY\t" + key + "\tERROR\t" + Flatten(e));
				continue;
			}
			IList locs = ok ? locateArgs[2] as IList : null;
			if (locs == null)
			{
				lines.Add("KEY\t" + key + "\tNO_LOCATIONS");
				continue;
			}
			foreach (object locObj in locs)
			{
				count++;
				lines.Add(FormatLocation(key, locObj));
			}
		}
		File.WriteAllLines(outPath, lines.ToArray());
		return count;
	}

	private static string FormatLocation(object key, object loc)
	{
		var sb = new StringBuilder();
		sb.Append("KEY\t").Append(SafeStr(key));
		sb.Append("\tPRIMARY\t").Append(SafeStr(GetProp(loc, "PrimaryKey")));
		sb.Append("\tTYPE\t").Append(SafeStr(GetProp(loc, "ResourceType")));
		sb.Append("\tPROVIDER\t").Append(SafeStr(GetProp(loc, "ProviderId")));
		sb.Append("\tINTERNAL\t").Append(SafeStr(GetProp(loc, "InternalId")));
		object data = GetProp(loc, "Data");
		if (data != null)
		{
			sb.Append("\tDATA\t").Append(data.GetType().Name).Append("{").Append(DescribeProperties(data, 12)).Append("}");
		}
		object deps = GetProp(loc, "Dependencies");
		if (deps is IEnumerable depEnum && !(deps is string))
		{
			var depStrs = new List<string>();
			foreach (object d in depEnum)
			{
				depStrs.Add(SafeStr(GetProp(d, "PrimaryKey")));
			}
			if (depStrs.Count > 0)
			{
				sb.Append("\tDEPS\t").Append(string.Join(",", depStrs.ToArray()));
			}
		}
		return sb.ToString();
	}

	private static void DumpBundles(string bundlesPath, string assetsPath)
	{
		string bundleDir = Path.Combine(Application.dataPath, "StreamingAssets", "aa", "StandaloneOSX");
		string[] files = Directory.Exists(bundleDir)
			? Directory.GetFiles(bundleDir, "*.bundle").OrderBy(f => f).ToArray()
			: new string[0];
		var bundleLines = new List<string>();
		var assetLines = new List<string>();
		var typeCounts = new SortedDictionary<string, int>(StringComparer.Ordinal);
		bundleLines.Add("# bundle dir: " + bundleDir + " files: " + files.Length);
		foreach (string file in files)
		{
			string bundleName = Path.GetFileName(file);
			long size = new FileInfo(file).Length;
			AssetBundle bundle = null;
			try
			{
				bundle = AssetBundle.LoadFromFile(file);
			}
			catch (Exception e)
			{
				bundleLines.Add(bundleName + "\t" + size + "\tLOAD_EXCEPTION\t" + Flatten(e));
				continue;
			}
			if (bundle == null)
			{
				bundleLines.Add(bundleName + "\t" + size + "\tLOAD_FAILED");
				continue;
			}
			UnityEngine.Object[] assets;
			try
			{
				assets = bundle.LoadAllAssets();
			}
			catch (Exception e)
			{
				bundleLines.Add(bundleName + "\t" + size + "\tASSETS_EXCEPTION\t" + Flatten(e));
				bundle.Unload(true);
				continue;
			}
			var typeNames = new List<string>();
			foreach (UnityEngine.Object asset in assets)
			{
				string fullType = asset == null ? "null" : asset.GetType().FullName;
				typeCounts[fullType] = (typeCounts.TryGetValue(fullType, out int c) ? c : 0) + 1;
				typeNames.Add(fullType + ":" + (asset == null ? "null" : asset.name));
				assetLines.Add(bundleName + "\t" + fullType + "\t" + DescribeAsset(asset));
			}
			// Also count sub-assets returned by LoadAllAssets with all asset types.
			bundleLines.Add(bundleName + "\t" + size + "\tOK\t" + assets.Length + "\t" + string.Join(" | ", typeNames.ToArray()));
			bundle.Unload(true);
		}
		bundleLines.Add("# type counts:");
		foreach (var kv in typeCounts)
		{
			bundleLines.Add("#   " + kv.Key + "\t" + kv.Value);
		}
		File.WriteAllLines(bundlesPath, bundleLines.ToArray());
		File.WriteAllLines(assetsPath, assetLines.ToArray());
	}

	private static string DescribeAsset(UnityEngine.Object asset)
	{
		if (asset == null)
		{
			return "NULL";
		}
		var sb = new StringBuilder();
		sb.Append(asset.name).Append('\t').Append(asset.GetType().FullName);
		string typeName = asset.GetType().FullName;
		try
		{
			if (typeName == "UnityEngine.Localization.Tables.StringTable" || typeName == "UnityEngine.Localization.Tables.AssetTable")
			{
				object localeId = GetProp(asset, "LocaleIdentifier");
				object shared = GetProp(asset, "SharedData");
				sb.Append("\tlocale=").Append(SafeStr(GetProp(localeId, "Code")));
				sb.Append("\tshared=").Append(SafeStr(GetProp(shared, "TableCollectionName")));
				sb.Append("\tsharedGuid=").Append(SafeStr(GetProp(shared, "TableCollectionNameGuid")));
				sb.Append("\tcount=").Append(SafeStr(GetProp(asset, "Count")));
				int shown = 0;
				if (asset is IEnumerable en)
				{
					foreach (object kv in en)
					{
						if (shown >= 3)
						{
							break;
						}
						object entry = GetProp(kv, "Value");
						object keyId = GetProp(entry, "KeyId");
						object key = GetProp(entry, "Key");
						object val = GetProp(entry, "LocalizedValue");
						if (val == null)
						{
							val = DescribeProperties(entry, 10);
						}
						sb.Append("\n    ENTRY ").Append(SafeStr(keyId)).Append(" [").Append(SafeStr(key)).Append("] = ").Append(Truncate(SafeStr(val), 200));
						shown++;
					}
				}
			}
			else if (typeName == "UnityEngine.Localization.Tables.SharedTableData")
			{
				sb.Append("\tcollection=").Append(SafeStr(GetProp(asset, "TableCollectionName")));
				sb.Append("\tguid=").Append(SafeStr(GetProp(asset, "TableCollectionNameGuid")));
				object entries = GetProp(asset, "Entries");
				if (entries is IEnumerable en)
				{
					int n = 0;
					foreach (object e in en)
					{
						if (n >= 3)
						{
							break;
						}
						sb.Append("\n    SHARED_ENTRY id=").Append(SafeStr(GetProp(e, "Id"))).Append(" key=").Append(SafeStr(GetProp(e, "Key")));
						n++;
					}
				}
			}
			else if (typeName == "UnityEngine.Localization.Locale")
			{
				object id = GetProp(asset, "Identifier");
				sb.Append("\tcode=").Append(SafeStr(GetProp(id, "Code")));
				sb.Append("\tlocaleName=").Append(SafeStr(GetProp(asset, "LocaleName")));
				sb.Append("\tsortOrder=").Append(SafeStr(GetProp(asset, "SortOrder")));
				object meta = GetProp(asset, "Metadata");
				object entries = meta == null ? null : GetProp(meta, "MetadataEntries");
				if (entries is IEnumerable en)
				{
					var ms = new List<string>();
					foreach (object m in en)
					{
						ms.Add(m == null ? "null" : m.GetType().FullName + "{" + DescribeProperties(m, 8) + "}");
					}
					sb.Append("\tmetadata=[").Append(string.Join("; ", ms.ToArray())).Append("]");
				}
			}
			else if (asset is TextAsset text)
			{
				sb.Append("\ttextBytes=").Append(text.bytes == null ? 0 : text.bytes.Length);
			}
			else if (asset is AudioClip clip)
			{
				sb.Append("\tbytes=").Append(clip.samples).Append("/").Append(clip.channels).Append("/").Append(clip.frequency);
			}
			else
			{
				sb.Append('\t').Append(DescribeProperties(asset, 12));
			}
		}
		catch (Exception e)
		{
			sb.Append("\tERROR\t").Append(Flatten(e));
		}
		return sb.ToString();
	}

	private static string DescribeProperties(object obj, int max)
	{
		if (obj == null)
		{
			return "null";
		}
		Type t = obj.GetType();
		var parts = new List<string>();
		foreach (PropertyInfo p in t.GetProperties(BindingFlags.Instance | BindingFlags.Public))
		{
			if (parts.Count >= max || p.GetIndexParameters().Length != 0)
			{
				break;
			}
			try
			{
				object v = p.GetValue(obj, null);
				string s = v == null ? "null" : (v is string ? (string)v : v.ToString());
				parts.Add(p.Name + "=" + Truncate(s, 120));
			}
			catch (Exception)
			{
				parts.Add(p.Name + "=<err>");
			}
		}
		return string.Join("; ", parts.ToArray());
	}

	private static object GetProp(object obj, string name)
	{
		if (obj == null)
		{
			return null;
		}
		Type t = obj.GetType();
		PropertyInfo p = t.GetProperty(name, AnyInstance);
		if (p != null)
		{
			try
			{
				return p.GetValue(obj, null);
			}
			catch (Exception)
			{
				return null;
			}
		}
		FieldInfo f = t.GetField(name, AnyInstance);
		if (f != null)
		{
			try
			{
				return f.GetValue(obj);
			}
			catch (Exception)
			{
				return null;
			}
		}
		return null;
	}

	private static string SafeStr(object obj)
	{
		if (obj == null)
		{
			return "null";
		}
		try
		{
			return obj.ToString();
		}
		catch (Exception)
		{
			return "<err>";
		}
	}

	private static string Truncate(string s, int max)
	{
		if (s == null)
		{
			return "null";
		}
		s = s.Replace("\r", "\\r").Replace("\n", "\\n").Replace("\t", " ");
		return s.Length <= max ? s : s.Substring(0, max) + "...";
	}

	private static string Flatten(Exception e)
	{
		Exception inner = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
		return inner.GetType().Name + ": " + inner.Message;
	}
}
