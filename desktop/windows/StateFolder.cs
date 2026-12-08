using System.IO;
using System.Runtime.InteropServices;

namespace Charis;

internal static class StateFolder
{
    internal const string Requirement = "Choose an absolute folder on a local fixed disk, without links.";

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern uint QueryDosDeviceW(string device, [Out] char[] target, int length);

    private static bool IsFixedVolume(string root)
    {
        // Inspect the local DOS device map first. Don't resolve mapped drives or SUBST targets.
        var buffer = new char[1024];
        if (QueryDosDeviceW(root[..2], buffer, buffer.Length) == 0) return false;
        int end = Array.IndexOf(buffer, '\0');
        const string prefix = @"\Device\HarddiskVolume";
        return end > prefix.Length && buffer.AsSpan(0, end).StartsWith(prefix, StringComparison.OrdinalIgnoreCase)
            && buffer.AsSpan(prefix.Length, end - prefix.Length).IndexOfAnyExceptInRange('0', '9') < 0
            && new DriveInfo(root).DriveType == DriveType.Fixed;
    }

    private static bool Reserved(string part)
    {
        int dot = part.IndexOf('.');
        string stem = (dot < 0 ? part : part[..dot]).TrimEnd(' ').ToUpperInvariant();
        return stem is "CON" or "NUL" or "PRN" or "AUX" or "CONIN$" or "CONOUT$" or "CLOCK$"
            || (stem.Length == 4 && (stem[..3] is "COM" or "LPT") && "0123456789¹²³".Contains(stem[3]));
    }

    internal static string Validate(string value) => Validate(value, IsFixedVolume, File.GetAttributes);

    internal static string Validate(string value, Func<string, bool> fixedVolume, Func<string, FileAttributes> attributes)
    {
        if (value.Length is < 4 or > 32766 || !char.IsAsciiLetter(value[0]) || value[1] != ':'
            || value[2] is not ('\\' or '/')) throw new IOException(Requirement);

        string path = value.Replace('/', '\\');
        if (path.EndsWith('\\')) path = path[..^1];
        var parts = path[3..].Split('\\');
        var invalid = Path.GetInvalidFileNameChars();
        if (parts.Any(p => p.Length is 0 or > 255 || p.EndsWith('.') || p.EndsWith(' ')
            || p.IndexOfAny(invalid) >= 0 || Reserved(p))) throw new IOException(Requirement);

        string root = path[..3];
        if (!fixedVolume(root)) throw new IOException(Requirement);
        static void Check(FileAttributes attrs)
        {
            if ((attrs & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != FileAttributes.Directory)
                throw new IOException(Requirement);
        }
        Check(attributes(root));
        string current = root;
        foreach (string part in parts)
        {
            current = Path.Combine(current, part);
            // Check each existing ancestor before accessing any descendant. Core creates missing directories.
            try { Check(attributes(current)); }
            catch (FileNotFoundException) { break; }
        }
        return path;
    }
}
