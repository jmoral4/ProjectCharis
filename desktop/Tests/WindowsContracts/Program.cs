using System.Text;
using System.Text.Json;
using Charis;

internal static class Program
{
    private const string Id = "1234567890abcdef1234567890abcdef";
    private const string Identity = """{"result":{"service":"charis-core","pid":17,"protocol":2,"store_id":"1234567890abcdef1234567890abcdef"}}""";
    private static void Check(bool ok)
    {
        if (!ok) throw new Exception("Contract check failed.");
    }

    private static void Paths()
    {
        foreach (var path in new[] { "", @"\\sample\share", "//sample/share", @"\/sample/share", @"\\?\C:\data",
            @"\\.\C:\data", "C:data", @"\data", "relative", "C:/", "C:/a/../data", "C:/./data",
            "C:/a/data:stream", "C:/a./data", "C:/a/data ", "C:/a/NUL.txt", "C:/a/CON .txt", "C:/a/LPT¹" })
        {
            try
            {
                StateFolder.Validate(path, _ => throw new Exception("Unexpected volume query."),
                    _ => throw new Exception("Unexpected attribute query."));
                throw new Exception("Invalid path accepted.");
            }
            catch (IOException) { }
        }
        try
        {
            StateFolder.Validate("X:/a/data", root => root != @"X:\", _ => throw new Exception("Not a fixed disk."));
            throw new Exception("Unverified volume accepted.");
        }
        catch (IOException) { }

        var inspected = new List<string>();
        FileAttributes Existing(string path)
        {
            inspected.Add(path);
            return path switch
            {
                @"C:\" or @"C:\private" => FileAttributes.Directory,
                @"C:\private\new" => throw new FileNotFoundException(),
                _ => throw new Exception("Accessed a descendant of a missing directory.")
            };
        }
        Check(StateFolder.Validate("C:/private/new/state/", r => r == @"C:\", Existing) == @"C:\private\new\state");
        Check(inspected.SequenceEqual([@"C:\", @"C:\private", @"C:\private\new"]));
        foreach (var invalid in new[] { FileAttributes.Directory | FileAttributes.ReparsePoint, FileAttributes.Normal })
        {
            try
            {
                StateFolder.Validate(@"C:\parent\child", _ => true, p => p switch
                {
                    @"C:\" => FileAttributes.Directory, @"C:\parent" => invalid,
                    _ => throw new Exception("Accessed a descendant of a rejected ancestor.")
                });
                throw new Exception("Invalid ancestor accepted.");
            }
            catch (IOException) { }
        }
    }

    // Each line is a separate scripted reply to one request. No processes, paths or sockets are opened.
    private sealed class Replies(byte[] bytes, int chunk = 8192) : MemoryStream(bytes, 0, bytes.Length, false, true)
    {
        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken token = default)
        {
            int n = (int)Math.Min(Math.Min(buffer.Length, chunk), Length - Position);
            int lf = Array.IndexOf(GetBuffer(), (byte)'\n', (int)Position, n);
            return base.ReadAsync(buffer[..(lf < 0 ? n : lf - (int)Position + 1)], token);
        }
    }

    private sealed class Session : IDisposable
    {
        internal readonly MemoryStream Writes;
        internal readonly DesktopWire Wire;
        internal int Aborts;
        internal Session(Stream replies, MemoryStream? writes = null, Stream? errors = null, TimeSpan? timeout = null)
        {
            Writes = writes ?? new();
            Wire = new DesktopWire(Writes, replies, errors ?? Stream.Null, 17, () => Aborts++,
                timeout ?? TimeSpan.FromSeconds(15));
        }
        internal Session(string frames, int chunk = 8192) : this(new Replies(Encoding.UTF8.GetBytes(frames), chunk)) { }
        internal string[] Commands() => Encoding.UTF8.GetString(Writes.ToArray()).Split('\n', StringSplitOptions.RemoveEmptyEntries)
            .Select(s =>
            {
                using var doc = JsonDocument.Parse(s);
                var root = doc.RootElement;
                Check(root.EnumerateObject().Count() == 2 && root.GetProperty("args").ValueKind == JsonValueKind.Object);
                return root.GetProperty("command").GetString()!;
            }).ToArray();
        public void Dispose() => Wire.Dispose();
    }

    private static async Task<T> Throws<T>(Func<Task> call) where T : Exception
    {
        try { await call().WaitAsync(TimeSpan.FromSeconds(4)); }
        catch (T ex) { return ex; }
        throw new Exception($"Expected {typeof(T).Name}.");
    }

    private static async Task Failed(Session s, params string[] sent)
    {
        await Throws<IOException>(() => s.Wire.Call("status"));
        await Throws<IOException>(() => s.Wire.Call("status"));
        Check(s.Aborts == 1 && s.Commands().SequenceEqual(sent));
    }

    private static async Task Protocol()
    {
        string prefix = Identity + "\n";
        using (var ok = new Session(prefix + "{\"error\":\"Not ready.\"}\n" + prefix + "{\"result\":[1]}\n", chunk: 3))
        {
            var problem = await Throws<InvalidOperationException>(() => ok.Wire.Call("status"));
            Check(problem.Message == "Not ready." && (int)(await ok.Wire.Call("status"))[0]! == 1);
            Check(ok.Commands().SequenceEqual(["ping", "status", "ping", "status"]));
            ok.Dispose();
            Check(ok.Aborts == 0);
        }
        foreach (var ping in new[] { Identity.Replace(":2,", ":1,"), Identity.Replace(":2,", ":\"2\","),
            Identity.Replace(":17,", ":18,"), Identity.Replace("charis-core", "other"), Identity.Replace(Id, Id[..31]),
            Identity.Replace(Id, Id.ToUpperInvariant()), Identity.Replace("\"pid\":17,", ""),
            """{"error":"Not ready."}""", """{"v":2,"ok":true,"result":{}}""" })
        {
            using var s = new Session(ping + "\n");
            await Failed(s, "ping");
        }
        using (var drift = new Session(prefix + prefix.Replace(Id, new string('0', 32))))
        {
            await drift.Wire.Call("ping");
            await Failed(drift, "ping", "ping");
        }
        foreach (var bad in new[] { """{"result":[],"error":"test"}""", """{"error":false}""",
            """{"result":null}""", """{"data":1}""", """{"result":1,"result":2}""",
            """{"result":[{"label":1,"\u006cabel":2}]}""", "{\"result\":" + new string('[', 16) + new string(']', 16) + "}" })
        {
            using var s = new Session(prefix + bad + "\n");
            await Failed(s, "ping", "status");
        }
        using (var truncated = new Session(prefix + "{\"result\":1}"))
            await Failed(truncated, "ping", "status");
        using (var invalidUtf8 = new Session(new Replies([.. Encoding.UTF8.GetBytes(prefix + "{\"result\":\""), 0xff, .. "\"}\n"u8])))
            await Failed(invalidUtf8, "ping", "status");
    }

    private static async Task Sizes()
    {
        static string Frame(int size) => "{\"result\":\"" + new string('a', size - "{\"result\":\"\"}".Length) + "\"}\n";
        using (var s = new Session(Identity + "\n" + Frame(DesktopWire.MaxResponse)))
        {
            await Throws<InvalidOperationException>(() => s.Wire.Call("new", new { objective = new string('a', DesktopWire.MaxCommand) }));
            Check(s.Commands().Length == 0 && s.Aborts == 0);
            Check(((string)(await s.Wire.Call("status"))!).Length == DesktopWire.MaxResponse - "{\"result\":\"\"}".Length);
        }
        using (var oversized = new Session(Identity + "\n" + Frame(DesktopWire.MaxResponse + 1)))
            await Failed(oversized, "ping", "status");
        using (var errors = new Session(Stream.Null, errors: new MemoryStream(new byte[DesktopWire.MaxDiagnostics + 1])))
            await Failed(errors);
        using (var stopped = new Session(Stream.Null, errors: new MemoryStream("Cannot open private store."u8.ToArray())))
        {
            var error = await Throws<IOException>(() => stopped.Wire.Call("status"));
            Check(error.Message == "Cannot open private store.");
        }
    }

    private sealed class Blocked : MemoryStream
    {
        internal bool Ended;
        private async Task<int> Wait(CancellationToken token)
        {
            try { await Task.Delay(Timeout.InfiniteTimeSpan, token); return 0; }
            finally { Ended = true; }
        }
        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken token = default) => new(Wait(token));
        public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken token = default) => new(Wait(token));
    }

    private sealed class StalledReply() : MemoryStream(Encoding.UTF8.GetBytes(Identity + "\n"))
    {
        private readonly TaskCompletionSource peerClosed = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal bool Ended;
        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken token = default)
        {
            if (Position < Length) return await base.ReadAsync(buffer, token);
            // Model a synchronous pipe that does not honor token cancellation until the peer closes.
            await peerClosed.Task;
            Ended = true;
            return 0;
        }
        protected override void Dispose(bool disposing)
        {
            peerClosed.TrySetResult();
            base.Dispose(disposing);
        }
    }

    private static async Task Deadlines()
    {
        var timeout = TimeSpan.FromMilliseconds(80);
        var read = new Blocked();
        using (var s = new Session(read, timeout: timeout))
        {
            await Failed(s, "ping");
            Check(read.Ended);
        }
        var write = new Blocked();
        using (var s = new Session(Stream.Null, writes: write, timeout: timeout))
        {
            await Failed(s);
            Check(write.Ended);
        }
        var errors = new Blocked();
        using (var s = new Session(Stream.Null, errors: errors, timeout: timeout))
            await Failed(s, "ping");
        var stalled = new StalledReply();
        using (var s = new Session(stalled, timeout: timeout))
        {
            await Throws<IOException>(() => s.Wire.Call("new", new { objective = "Example" }));
            await Throws<IOException>(() => s.Wire.Call("status"));
            Check(stalled.Ended && s.Aborts == 1 && s.Commands().SequenceEqual(["ping", "new"]));
        }
    }

    private static async Task Main()
    {
        Paths();
        await Protocol();
        await Sizes();
        await Deadlines();
        DesktopProjectionChecks.Run();
        Console.WriteLine("PASS: Windows state paths, owner wire and desktop projections");
    }
}
