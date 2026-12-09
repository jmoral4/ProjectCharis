using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json.Nodes;

namespace Charis;

internal sealed class CoreClient : IDisposable
{
    private readonly Process child;
    private readonly DesktopWire wire;

    private static string PythonExecutable()
    {
        const string setup = "Set CHARIS_DESKTOP_PYTHON to the full path of a trusted local python.exe (Python 3.11+).";
        var path = Environment.GetEnvironmentVariable("CHARIS_DESKTOP_PYTHON");
        if (string.IsNullOrEmpty(path) || !Path.IsPathFullyQualified(path) ||
            Path.GetPathRoot(path) is not { Length: 3 } root || !char.IsAsciiLetter(root[0]) ||
            path[2..].Contains(':') || !Path.GetFileName(path).Equals("python.exe", StringComparison.OrdinalIgnoreCase) ||
            path.Split('\\', '/').Any(part => part.EndsWith('.') || part.EndsWith(' ')))
            throw new IOException(setup);
        try
        {
            if (new DriveInfo(root).DriveType != DriveType.Fixed) throw new IOException();
            var file = new FileInfo(path);
            for (var dir = file.Directory; dir != null; dir = dir.Parent)
                if (dir.Attributes.HasFlag(FileAttributes.ReparsePoint)) throw new IOException();
            if (file.Exists && !file.Attributes.HasFlag(FileAttributes.ReparsePoint))
                return file.FullName;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException)
        {
            throw new IOException(setup);
        }
        throw new IOException(setup);
    }

    public CoreClient(string state)
    {
        var python = PythonExecutable();
        var interpreterDirectory = Path.GetDirectoryName(python)!;
        var start = new ProcessStartInfo(python)
        {
            WorkingDirectory = interpreterDirectory,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false), StandardOutputEncoding = Encoding.UTF8,
            ArgumentList = { "-I", "-S", "-B", Path.Combine(AppContext.BaseDirectory, "core_bootstrap.py"), state }
        };
        start.Environment["PATH"] = interpreterDirectory + ";" + Environment.SystemDirectory;
        start.Environment.Remove("__PYVENV_LAUNCHER__");
        child = Process.Start(start) ?? throw new IOException("Cannot launch Python.");
        wire = new DesktopWire(child.StandardInput.BaseStream, child.StandardOutput.BaseStream,
            child.StandardError.BaseStream, child.Id, AbortChild, TimeSpan.FromSeconds(15));
    }

    private void AbortChild()
    {
        try { child.Kill(); }
        catch (InvalidOperationException) { } // Already exited.
        catch (System.ComponentModel.Win32Exception) { } // Still cancel I/O and close all three pipes.
    }

    public Task<JsonNode> Call(string command, object? args = null) => wire.Call(command, args);

    public async Task Shutdown()
    {
        var result = await Call("shutdown");
        if ((bool?)result["stopping"] != true) throw new IOException("Core did not confirm shutdown.");
        try { await child.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(15)); }
        catch (TimeoutException)
        {
            AbortChild();
            throw new IOException("Core shutdown timed out. Inspect interrupted work on restart.");
        }
        if (child.ExitCode != 0) throw new IOException("Core stopped unexpectedly. Inspect interrupted work on restart.");
    }

    public void Dispose()
    {
        wire.Dispose();
        child.Dispose();
    }
}
