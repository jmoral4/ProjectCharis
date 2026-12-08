using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;

namespace Charis;

// The Windows owner pipe is serial JSON-lines, not the versioned Unix socket envelope.
internal sealed class DesktopWire : IDisposable
{
    internal const int MaxCommand = 512 * 1024, MaxResponse = 8 * 1024 * 1024, MaxDiagnostics = 4096;
    private const string Stopped = "Core stopped. Check Python 3.11+ and reopen Charis.";
    private static readonly UTF8Encoding Utf8 = new(false, true);
    private static readonly JsonDocumentOptions Strict = new() { AllowDuplicateProperties = false, MaxDepth = 16 };
    private static readonly JsonSerializerOptions CommandOptions = new() { MaxDepth = 16, Converters = { new CommandString() } };
    private static readonly byte[] Ping = "{\"command\":\"ping\",\"args\":{}}\n"u8.ToArray();
    private readonly Stream input, output, error;
    private readonly Action terminate;
    private readonly int pid;
    private readonly TimeSpan timeout;
    private readonly CancellationTokenSource lifetime = new();
    private readonly CancellationToken token;
    private readonly Task<string> diagnostics;
    private readonly byte[] buffer = new byte[8192];
    private string? storeId;
    private int closed, busy;

    internal DesktopWire(Stream input, Stream output, Stream error, int pid, Action terminate, TimeSpan timeout)
    {
        this.input = input;
        this.output = output;
        this.error = error;
        this.pid = pid;
        this.terminate = terminate;
        this.timeout = timeout;
        token = lifetime.Token;
        diagnostics = ReadDiagnostics();
    }

    private async Task<string> ReadDiagnostics()
    {
        var bytes = new byte[MaxDiagnostics + 1];
        int used = 0;
        try
        {
            while (used < bytes.Length)
            {
                int n = await error.ReadAsync(bytes.AsMemory(used), token).ConfigureAwait(false);
                if (n == 0)
                {
                    string message = Utf8.GetString(bytes, 0, used).Trim();
                    return message.Length != 0 && !message.Contains("Traceback") ? message : Stopped;
                }
                used += n;
            }
        }
        catch (Exception ex) when (ex is IOException or OperationCanceledException or ObjectDisposedException or DecoderFallbackException) { }
        Close(abort: true);
        return Stopped;
    }

    private sealed class Rejected(string message) : InvalidOperationException(message);

    private sealed class CommandString : JsonConverter<string>
    {
        public override string Read(ref Utf8JsonReader reader, Type type, JsonSerializerOptions options) =>
            throw new NotSupportedException();
        public override void Write(Utf8JsonWriter writer, string value, JsonSerializerOptions options)
        {
            if (value.Length > MaxCommand) throw new Rejected("Message is too large.");
            try
            {
                if (Utf8.GetByteCount(value) > MaxCommand) throw new Rejected("Message is too large.");
            }
            catch (EncoderFallbackException) { throw new Rejected("Message contains invalid Unicode text."); }
            writer.WriteStringValue(value);
        }
    }

    private sealed class CommandFrame : MemoryStream
    {
        private void Limit(int count)
        {
            if (count > MaxCommand - Length) throw new Rejected("Message is too large.");
        }
        public override void Write(byte[] buffer, int offset, int count) { Limit(count); base.Write(buffer, offset, count); }
        public override void Write(ReadOnlySpan<byte> buffer) { Limit(buffer.Length); base.Write(buffer); }
    }

    private async Task Send(ReadOnlyMemory<byte> frame)
    {
        await input.WriteAsync(frame, token).ConfigureAwait(false);
        await input.FlushAsync(token).ConfigureAwait(false);
    }

    private async Task<JsonNode> Response(bool ping)
    {
        using var frame = new MemoryStream();
        while (true)
        {
            int capacity = MaxResponse - (int)frame.Length;
            int n = await output.ReadAsync(buffer.AsMemory(0, Math.Min(buffer.Length, capacity + 1)), token)
                .ConfigureAwait(false);
            if (n == 0)
            {
                if (frame.Length != 0) throw new IOException("Incomplete Core response.");
                throw new IOException(await diagnostics.WaitAsync(token).ConfigureAwait(false));
            }
            int lf = Array.IndexOf(buffer, (byte)'\n', 0, n);
            int count = lf < 0 ? n : lf;
            if (count > capacity || (lf >= 0 && lf != n - 1)) throw new IOException("Invalid Core response frame.");
            frame.Write(buffer, 0, count);
            if (lf >= 0) break;
        }
        var raw = frame.GetBuffer().AsSpan(0, (int)frame.Length);
        Utf8.GetCharCount(raw); // JsonNode can otherwise defer decoding string values until UI access.
        if (JsonNode.Parse(raw, documentOptions: Strict) is not JsonObject envelope || envelope.Count != 1)
            throw new IOException("Invalid Core response envelope.");
        if (envelope["error"] is JsonValue errorValue && errorValue.TryGetValue<string>(out string? message))
        {
            if (ping) throw new IOException("Core identity check failed.");
            throw new Rejected(message);
        }
        return envelope["result"] ?? throw new IOException("Missing Core response result.");
    }

    private void Bind(JsonNode result)
    {
        if (result is not JsonObject ping || ping.Count != 4
            || ping["service"] is not JsonValue service || !service.TryGetValue<string>(out var name) || name != "charis-core"
            || ping["pid"] is not JsonValue process || !process.TryGetValue<int>(out int peer) || peer != pid
            || ping["protocol"] is not JsonValue version || !version.TryGetValue<int>(out int v) || v != 2
            || ping["store_id"] is not JsonValue store || !store.TryGetValue<string>(out var id)
            || id.Length != 32 || !id.All(char.IsAsciiHexDigitLower) || (storeId != null && id != storeId))
            throw new IOException("Core protocol, process or store identity did not match.");
        storeId = id;
    }

    internal async Task<JsonNode> Call(string command, object? args = null)
    {
        if (Volatile.Read(ref closed) != 0) throw new IOException("Core connection is closed.");
        if (Interlocked.CompareExchange(ref busy, 1, 0) != 0) throw new InvalidOperationException("Core is busy.");
        try
        {
            using var request = new CommandFrame();
            JsonSerializer.Serialize(request, new { command, args = args ?? new { } }, CommandOptions);
            request.WriteByte((byte)'\n');
            var bytes = request.GetBuffer().AsMemory(0, (int)request.Length);

            using var deadline = new CancellationTokenSource(timeout);
            // Redirected Windows pipe handles may be synchronous. Terminating this child on a
            // transport fault breaks blocked reads AND writes; never reuse an ambiguous stream.
            using var interrupt = deadline.Token.Register(() => Close(abort: true));
            try
            {
                await Send(command == "ping" ? bytes : Ping).ConfigureAwait(false);
                var identity = await Response(ping: true).ConfigureAwait(false);
                Bind(identity);
                token.ThrowIfCancellationRequested();
                if (command == "ping") return identity;
                await Send(bytes).ConfigureAwait(false);
                var result = await Response(ping: false).ConfigureAwait(false);
                token.ThrowIfCancellationRequested();
                if (result is JsonObject obj && obj["admission"] is JsonValue admission &&
                    admission.TryGetValue<string>(out var state) && state == "failed")
                    throw new Rejected("Core rejected queued work. Check the chat before retrying.");
                return result;
            }
            catch (Rejected) when (!token.IsCancellationRequested) { throw; }
            catch (Exception ex)
            {
                Close(abort: true);
                if (deadline.IsCancellationRequested) throw new IOException("Core timed out. Inspect the chat before retrying.", ex);
                if (ex is IOException) throw;
                throw new IOException("Invalid or interrupted Core response. Inspect the chat before retrying.", ex);
            }
        }
        finally { Volatile.Write(ref busy, 0); }
    }

    private void Close(bool abort)
    {
        if (Interlocked.Exchange(ref closed, 1) != 0) return;
        try { if (abort) terminate(); }
        finally
        {
            lifetime.Cancel();
            foreach (var pipe in new[] { input, output, error })
            {
                // In particular, flushing a closed buffered stdin must not abort timer cleanup.
                try { pipe.Dispose(); } catch (IOException) { }
            }
            lifetime.Dispose();
        }
    }

    // A normal detach sends EOF, not termination: admitted work remains owned by Core.
    public void Dispose() => Close(abort: false);
}
