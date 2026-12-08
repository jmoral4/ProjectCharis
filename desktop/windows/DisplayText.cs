using System.Globalization;
using System.Text;

namespace Charis;

internal static class DisplayText
{
    // Display only. Never feed projected strings back into an owner command.
    internal static string Visible(string raw, bool multiline = false)
    {
        var text = new StringBuilder(raw.Length);
        foreach (var rune in raw.EnumerateRunes())
        {
            if ((!multiline || rune.Value != '\n') && Rune.GetUnicodeCategory(rune) is
                UnicodeCategory.Control or UnicodeCategory.Format or UnicodeCategory.LineSeparator or UnicodeCategory.ParagraphSeparator)
                text.Append($"\u27E6U+{rune.Value:X4}\u27E7");
            else
            {
                if (rune.Value == 0x27E6) text.Append('\u27E6');
                text.Append(rune);
            }
        }
        return text.ToString();
    }
}
