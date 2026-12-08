using Microsoft.Win32;
using System.ComponentModel;
using System.IO;
using System.Net;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace Charis;

public partial class MainWindow
{
    private async void MeshClick(object sender, RoutedEventArgs e)
    {
        // Keep the owner's request gate for the modal session. No polling request
        // can consume a pairing response from the same connection.
        await Perform(() =>
        {
            var dialog = new MeshWindow(core) { Owner = this };
            dialog.ShowDialog();
            if (dialog.TransportError != null) throw dialog.TransportError;
            return Task.CompletedTask;
        });
    }
}

public partial class MeshWindow : Window
{
    private record Device(string Id, string Name, string State, string Fingerprint, string Description);
    private readonly CoreClient core;
    private bool active, initialized, working;
    private Device? Selected => Devices.SelectedItem as Device;
    internal Exception? TransportError { get; private set; }

    internal MeshWindow(CoreClient core)
    {
        this.core = core;
        InitializeComponent();
        Loaded += async (_, _) => await Run();
    }

    protected override void OnClosing(CancelEventArgs e)
    {
        // Never release the owner's gate with a request still in flight.
        if (working) e.Cancel = true;
        base.OnClosing(e);
    }

    private async Task Run(Func<Task>? action = null)
    {
        if (working) return;
        working = true;
        Panel.IsEnabled = Done.IsEnabled = RefreshDevices.IsEnabled = false;
        Feedback.Text = "";
        Feedback.Foreground = Brushes.DarkRed;
        try
        {
            if (action != null) await action();
            var status = await core.Call("mesh_status");
            active = (bool)status["active"]!;
            initialized = (bool)status["initialized"]!;
            if (active)
            {
                Host.Text = status["host"]!.ToString();
                Port.Text = status["port"]!.ToString();
            }
            Host.IsEnabled = Port.IsEnabled = !active;
            Toggle.Content = active ? "Stop listening" : "Start listening";
            Listener.Text = active ? "Listening for Relay connections" :
                initialized ? "Listener stopped" : "Listener stopped · no Mesh identity yet";
            CorePin.Text = status["fingerprint"]?.ToString() ?? "";
            Certificate.Visibility = CorePin.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
            Export.IsEnabled = active;

            var previous = Selected?.Id;
            var rows = (await core.Call("devices")).AsArray().OfType<JsonObject>().Select(d =>
            {
                string state = d["state"]!.ToString();
                string connection = (bool)d["connected"]! ? "connected" : "disconnected";
                string model = d["model"]?.ToString() ?? "No model reported";
                return new Device(d["id"]!.ToString(), DisplayText.Visible(d["label"]!.ToString()), state,
                    d["fingerprint"]!.ToString(), DisplayText.Visible($"{state}  ·  {connection}  ·  {model}"));
            }).ToList();
            Devices.ItemsSource = rows;
            Devices.SelectedItem = rows.Find(d => d.Id == previous) ?? rows.FirstOrDefault(d => d.State == "pending")
                ?? rows.FirstOrDefault();
            Empty.Visibility = rows.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        }
        catch (InvalidOperationException ex) { Feedback.Foreground = Brushes.DarkRed; Feedback.Text = ex.Message; }
        catch (Exception ex) { TransportError = ex; }
        finally
        {
            working = false;
            Panel.IsEnabled = Done.IsEnabled = RefreshDevices.IsEnabled = true;
        }
        if (TransportError != null) Close();
    }

    private bool Confirm(string message) =>
        MessageBox.Show(this, message, "Charis Relay", MessageBoxButton.YesNo,
            MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;

    private async void RefreshClick(object sender, RoutedEventArgs e) => await Run();

    private async void ToggleClick(object sender, RoutedEventArgs e)
    {
        if (active)
        {
            if (Confirm("Stop listening and disconnect all Relays? Active Relay requests may be interrupted."))
                await Run(() => core.Call("mesh_stop"));
            return;
        }
        if (!IPAddress.TryParse(Host.Text.Trim(), out var address) || address.Equals(IPAddress.Any)
            || address.Equals(IPAddress.IPv6Any) || !int.TryParse(Port.Text, out int port) || port is < 0 or > 65535)
        {
            Feedback.Foreground = Brushes.DarkRed;
            Feedback.Text = "Enter a specific local IP address and a port from 0 to 65535.";
            return;
        }
        string host = address.ToString();
        bool lan = !IPAddress.IsLoopback(address);
        string setup = initialized ? "" : "This creates a Mesh identity and stores its keys in Windows Credential Manager. ";
        string scope = lan ? "Other computers on reachable networks can contact this listener. " : "";
        if ((lan || !initialized) && !Confirm($"{setup}{scope}Start the TLS listener on {host}, port {port}?")) return;
        await Run(() => core.Call("mesh_start", new { host, port }));
    }

    private async void ExportClick(object sender, RoutedEventArgs e)
    {
        var save = new SaveFileDialog
        {
            Title = "Save a private, single-use Relay invitation",
            InitialDirectory = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            FileName = $"charis-invite-{Guid.NewGuid():N}.json",
            Filter = "Relay invitation (*.json)|*.json", AddExtension = true, DefaultExt = ".json",
            AddToRecent = false, OverwritePrompt = false
        };
        if (save.ShowDialog(this) != true) return;
        string path = save.FileName;
        if (File.Exists(path))
        {
            Feedback.Foreground = Brushes.DarkRed;
            Feedback.Text = "Choose a new filename. Invitations cannot overwrite an existing file.";
            return;
        }
        await Run(async () =>
        {
            var result = await core.Call("export_invite", new { path });
            var expires = DateTimeOffset.FromUnixTimeSeconds((long)(double)result["expires_at"]!).ToLocalTime();
            Feedback.Foreground = Brushes.DarkGreen;
            Feedback.Text = $"Saved to {path}. Transfer privately before {expires:T} and delete both copies after joining.";
        });
    }

    private void SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        Expected.Clear();
        Details.Visibility = Selected == null ? Visibility.Collapsed : Visibility.Visible;
        if (Selected is not Device device) return;
        DeviceId.Text = DisplayText.Visible($"ID  {device.Id}");
        Revoke.IsEnabled = device.State != "revoked";
        Pending.Visibility = device.State == "pending" ? Visibility.Visible : Visibility.Collapsed;
        ClientPin.Visibility = device.State == "pending" ? Visibility.Collapsed : Visibility.Visible;
        ClientPin.Text = device.State == "pending" ? "" : device.Fingerprint;
        Approve.IsEnabled = false;
    }

    private string EnteredPin => Expected.Text.Trim().Replace(":", "").Replace(" ", "").ToLowerInvariant();

    private void FingerprintChanged(object sender, TextChangedEventArgs e)
    {
        Approve.IsEnabled = Selected is { State: "pending" } device && EnteredPin == device.Fingerprint;
        Mismatch.Visibility = EnteredPin.Length >= 64 && !Approve.IsEnabled ? Visibility.Visible : Visibility.Collapsed;
    }

    private async void ApproveClick(object sender, RoutedEventArgs e)
    {
        string fingerprint = EnteredPin;
        if (Selected is not { State: "pending" } device || fingerprint != device.Fingerprint) return;
        await Run(() => core.Call("approve_device", new { device = device.Id, fingerprint }));
    }

    private async void RevokeClick(object sender, RoutedEventArgs e)
    {
        if (Selected is not Device device || device.State == "revoked") return;
        if (Confirm($"Permanently revoke device {DisplayText.Visible(device.Id)}? This interrupts its work. Reconnecting requires a fresh pairing."))
            await Run(() => core.Call("revoke_device", new { device = device.Id }));
    }
}
