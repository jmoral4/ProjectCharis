using System.IO;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Windows;
using Microsoft.Win32;

namespace Charis;

public partial class MainWindow
{
    private const string Preferences = @"HKEY_CURRENT_USER\Software\ProjectCharis\Desktop";
    private string folder = "";
    private EventWaitHandle? activation;
    private bool exiting;

    private static string InitialState() =>
        Environment.GetEnvironmentVariable("CHARIS_DESKTOP_STATE") ??
        (Registry.GetValue(Preferences, "StateFolder", null) switch
        {
            string value => value,
            null => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData,
                Environment.SpecialFolderOption.DoNotVerify), "Charis", "Desktop"),
            _ => throw new IOException(StateFolder.Requirement)
        });

    // The event carries no commands or data. A second launch just shows the existing view.
    private void RestoreWindow()
    {
        Show();
        if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
        Activate();
    }

    private async Task Connect(string target)
    {
        if (busy || closed) return;
        timer.Stop();
        busy = true;
        await gate.WaitAsync();
        try
        {
            target = StateFolder.Validate(target);
            if (activation == null || !string.Equals(folder, target, StringComparison.OrdinalIgnoreCase))
            {
                using var owner = WindowsIdentity.GetCurrent();
                string uid = owner.User!.Value;
                string key = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(target.ToUpperInvariant())));
                var signal = new EventWaitHandle(false, EventResetMode.AutoReset, $@"Local\Charis-{uid}-{key}", out bool created);
                if (!created)
                {
                    signal.Set();
                    signal.Dispose();
                    if (activation == null) { exiting = true; Close(); }
                    return;
                }
                activation?.Dispose();
                activation = signal;
            }
            core?.Dispose();
            core = null!;
            folder = target;
            ResetWorkspace();
            Chats.ItemsSource = null;
            Provider.ItemsSource = null;
            Heading.Text = "New chat";
            Subtitle.Text = "";
            UpdateReview();
            Error.Text = "";
            offline = false;
            Connection.Text = "Connecting…";
            core = new CoreClient(folder);
            fixtures = (await core.Call("fixtures")).AsArray();
            await Refresh();
            if (Environment.GetEnvironmentVariable("CHARIS_DESKTOP_STATE") == null)
                Registry.SetValue(Preferences, "StateFolder", folder);
        }
        catch (Exception ex) { Disconnect(ex); }
        finally
        {
            busy = false;
            gate.Release();
            if (!offline && !closed)
            {
                Chats.IsEnabled = NewChat.IsEnabled = Cancel.IsEnabled = true;
                ModelButton.IsEnabled = MeshButton.IsEnabled = ReviewButton.IsEnabled = true;
                UpdateComposer();
                StartTray();
                timer.Start();
            }
        }
    }

    private async void StateClick(object sender, RoutedEventArgs e)
    {
        if (busy) return;
        var dialog = new SettingsWindow(folder) { Owner = this };
        if (dialog.ShowDialog() == true)
        {
            if (!offline && string.Equals(folder, dialog.Folder, StringComparison.OrdinalIgnoreCase))
                await Perform(async () => await core.Call("inventory", new { refresh = true }));
            else await Connect(dialog.Folder);
        }
    }

    private async void ModelClick(object sender, RoutedEventArgs e)
    {
        await Perform(() =>
        {
            var dialog = new SettingsWindow(folder, core) { Owner = this };
            dialog.ShowDialog();
            if (dialog.Failure != null) throw dialog.Failure;
            return Task.CompletedTask;
        });
    }
}
