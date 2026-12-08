using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using Charis;

internal static class DesktopProjectionChecks
{
    internal static void Run()
    {
        static void Check(bool value, string message)
        {
            if (!value) throw new InvalidOperationException(message);
        }
        static JsonObject Event(long seq, string kind, object body) => new()
        {
            ["sequence"] = seq, ["task_id"] = 4L, ["session_id"] = 2L,
            ["request_id"] = "request", ["kind"] = kind, ["content"] = JsonSerializer.Serialize(body)
        };
        static JsonNode Page(long cursor, params JsonNode[] events) => new JsonObject
        {
            ["session_id"] = 2L, ["cursor"] = cursor, ["events"] = new JsonArray(events)
        };

        const string raw = "[model](example)\nA\u202EB\u2069\t\u0000\u27E6U+200F\u27E7";
        const string visible = "[model](example)\nA⟦U+202E⟧B⟦U+2069⟧⟦U+0009⟧⟦U+0000⟧⟦⟦U+200F⟧";
        Check(DisplayText.Visible(raw, true) == visible && DisplayText.Visible(raw) == visible.Replace("\n", "⟦U+000A⟧"),
            "Multiline review material and single-line placement labels must expose controls unambiguously.");
        var history = new TranscriptHistory();
        var first = history.Append(Page(2, Event(1, "dispatched", new { model = raw, device = "device" }),
            Event(2, "stream", new { text = raw })), 4, 2);
        Check(first.Count == 0 && history.Provisional("request") == visible && history.Provisional("other") == null,
            "Provisional text must be visible only for the matching active request.");
        var final = history.Append(Page(3, Event(3, "answered", new { text = raw })), 4, 2);
        Check(final.Single().Text == visible && final.Single().Role.Contains(DisplayText.Visible(raw)) &&
            history.Provisional("request") == null, "Final answer must replace the partial and retain safe attribution.");
        history.Append(Page(4, Event(4, "stream", new { text = new string('\u00E9', 32768) })), 4, 2);
        try
        {
            history.Append(Page(5, Event(5, "stream", new { text = "a" })), 4, 2);
            throw new InvalidOperationException("Accepted more than 64 KiB of provisional UTF-8.");
        }
        catch (IOException) { }
        Check(history.Cursor == 4 && history.Provisional("request")?.Length == 32768, "Rejected page mutated history.");
        var paused = history.Append(Page(5, Event(5, "paused", new { reason = "capacity" })), 4, 2);
        Check(paused.Single().Text == "capacity" && history.Provisional("request") == null, "Paused stream survived.");
    }
}
