using System.IO;
using System.Text;
using System.Text.Json.Nodes;

namespace Charis;

internal sealed class TranscriptHistory
{
    internal record Line(string Role, string Text);
    internal long Cursor { get; private set; }
    private string? request;
    private string placement = "Core", partial = "";
    private int partialBytes;

    internal string? Provisional(string? active) => active != null && active == request && partial.Length > 0 ? partial : null;

    internal List<Line> Append(JsonNode page, long task, long session)
    {
        if ((long?)page["session_id"] != session || page["events"] is not JsonArray { Count: > 0 } events)
            throw new IOException("Unexpected Core history page.");
        long next = Cursor;
        var lines = new List<Line>();
        string? attempt = request;
        string target = placement;
        var chunk = new StringBuilder(partial);
        int bytes = partialBytes;
        foreach (var e in events)
        {
            if (e == null || (long?)e["task_id"] != task || (long?)e["session_id"] != session || (long?)e["sequence"] != next + 1)
                throw new IOException("Chat history is inconsistent.");
            next++;
            var kind = (string?)e["kind"];
            string? id = (string?)e["request_id"];
            if (kind is "dispatched" or "turn_started" or "answered" or "paused" or "stream")
            {
                if (JsonNode.Parse((string)e["content"]!) is not JsonObject body) throw new IOException("Invalid chat event body.");
                string Field(string key) => (string?)body[key] ?? throw new IOException($"Missing chat event field: {key}.");
                switch (kind)
                {
                    case "dispatched":
                        attempt = id ?? throw new IOException("Dispatch has no request ID.");
                        target = DisplayText.Visible($"{body["model"]}  ·  {body["device"]}");
                        chunk.Clear(); bytes = 0;
                        continue;
                    case "stream":
                        if (id == null || attempt != null && attempt != id) throw new IOException("Invalid provisional chat stream.");
                        attempt = id;
                        string text = Field("text");
                        bytes += Encoding.UTF8.GetByteCount(text);
                        if (bytes > 65536) throw new IOException("Provisional chat stream exceeds 64 KiB.");
                        chunk.Append(DisplayText.Visible(text, multiline: true));
                        continue;
                    case "turn_started": lines.Add(new("You", DisplayText.Visible(Field("input"), multiline: true))); break;
                    case "answered": lines.Add(new("Charis  ·  " + (id == attempt ? target : "Core"), DisplayText.Visible(Field("text"), multiline: true))); break;
                    case "paused": lines.Add(new("Paused", DisplayText.Visible(Field("reason")))); break;
                }
            }
            else if (kind is not ("cancelled" or "delegated" or "review_reassigned")) continue;
            attempt = null; target = "Core"; chunk.Clear(); bytes = 0;
        }
        if ((long?)page["cursor"] != next) throw new IOException("Invalid chat cursor.");
        Cursor = next; request = attempt; placement = target; partial = chunk.ToString(); partialBytes = bytes;
        return lines;
    }
}
