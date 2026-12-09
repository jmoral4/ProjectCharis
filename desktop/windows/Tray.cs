using Forms = System.Windows.Forms;

namespace Charis;

public partial class MainWindow
{
    private Forms.NotifyIcon? tray;
    private bool quitting;

    private void StartTray()
    {
        if (tray != null) return;
        using var stream = typeof(MainWindow).Assembly.GetManifestResourceStream("Charis.Charis.ico")!;
        var menu = new Forms.ContextMenuStrip();
        menu.Items.Add("Open Charis", null, (_, _) => RestoreWindow());
        var quit = menu.Items.Add("Quit Charis Desktop and Core", null, async (_, _) => await QuitDesktop());
        menu.Opening += (_, _) => quit.Enabled = !busy && !quitting && OwnedWindows.Count == 0;
        tray = new Forms.NotifyIcon
        {
            Icon = new System.Drawing.Icon(stream, 32, 32),
            Text = "Charis Desktop and Core — running",
            ContextMenuStrip = menu,
            Visible = true
        };
        tray.DoubleClick += (_, _) => RestoreWindow();
    }

    private void StopTray()
    {
        if (tray == null) return;
        tray.Visible = false;
        tray.ContextMenuStrip?.Dispose();
        tray.Icon?.Dispose();
        tray.Dispose();
        tray = null;
    }

    private async Task QuitDesktop()
    {
        if (closed || busy || quitting || offline || OwnedWindows.Count != 0) return;
        quitting = busy = true;
        timer.Stop();
        IsEnabled = false;
        tray!.Text = "Charis Desktop and Core — stopping";
        await gate.WaitAsync();
        try
        {
            if (closed || offline) return;
            await core.Shutdown();
            exiting = true;
            Close();
        }
        catch (Exception ex)
        {
            RestoreWindow();
            Disconnect(ex);
        }
        finally
        {
            gate.Release();
            quitting = busy = false;
            IsEnabled = true;
        }
    }
}
