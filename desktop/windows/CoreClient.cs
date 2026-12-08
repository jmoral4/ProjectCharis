using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Charis;

internal sealed class CoreClient : IDisposable
{
    private readonly Process child;
    private readonly Task<string> errors;

    public CoreClient(string state)
    {
        var start = new ProcessStartInfo("python.exe")
        {
            WorkingDirectory = AppContext.BaseDirectory,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false), StandardOutputEncoding = Encoding.UTF8,
            ArgumentList = { "-E", "-s", "-B", "-m", "charis.windows_desktop", state }
        };
        child = Process.Start(start) ?? throw new IOException("Cannot launch Python.");
        child.StandardInput.NewLine = "\n";
        errors = child.StandardError.ReadToEndAsync();
    }

    // The window serializes operations. Never replay a write after a transport error.
    public async Task<JsonNode> Call(string command, object? args = null)
    {
        string request = JsonSerializer.Serialize(new { command, args = args ?? new { } });
        if (Encoding.UTF8.GetByteCount(request) > 512 * 1024)
            throw new InvalidOperationException("Message is too large.");
        await child.StandardInput.WriteLineAsync(request);
        var line = await child.StandardOutput.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(15));
        if (line is null)
        {
            string error = (await errors).Trim();
            throw new IOException(!error.Contains("Traceback") && error.Length > 0
                ? error : "Core stopped. Check Python 3.11+ and reopen Charis.");
        }
        var response = JsonNode.Parse(line)!;
        if (response["error"] is JsonNode problem) throw new InvalidOperationException(problem.ToString());
        var result = response["result"]!;
        if (result is JsonObject && result["admission"]?.ToString() == "failed")
            throw new InvalidOperationException("Core rejected queued work. Check the chat before retrying.");
        return result;
    }

    public void Dispose()
    {
        child.StandardInput.Close();
        child.Dispose();
    }
}
