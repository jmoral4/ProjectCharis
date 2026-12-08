using Microsoft.Win32;
using System.ComponentModel;
using System.IO;
using System.Windows;

namespace Charis;

public partial class SettingsWindow : Window
{
    private record ModelChoice(string Id)
    {
        public string Label => DisplayText.Visible(Id);
    }

    private readonly CoreClient? client;
    private bool working;
    internal Exception? Failure { get; private set; }
    internal string Folder { get; private set; } = "";

    internal SettingsWindow(string path, CoreClient? client = null)
    {
        this.client = client;
        InitializeComponent();
        Title = client == null ? "Charis · Connection settings" : "Charis · Local inference";
        Explanation.Text = client == null ?
            "Choose a private Core folder outside the checkout. Switching folders clears the current view. Running turns finish in the original store." :
            "Connect a running loopback Chat Completions server. Only bundled examples can use this model. Existing provider files are never overwritten.";
        if (client == null)
        {
            Models.Visibility = Visibility.Collapsed;
            Browse.Content = "Browse";
            Apply.Content = "Reconnect";
        }
        Location.Text = client == null ? path : "http://127.0.0.1:11434/v1";
    }

    protected override void OnClosing(CancelEventArgs e)
    {
        if (working) e.Cancel = true;
        base.OnClosing(e);
    }

    private void EndpointChanged(object sender, RoutedEventArgs e)
    {
        if (client == null) return;
        Models.ItemsSource = null;
        Apply.IsEnabled = false;
    }

    private async Task Request(bool save)
    {
        if (working || client == null) return;
        working = true;
        Location.IsEnabled = Browse.IsEnabled = Models.IsEnabled = Apply.IsEnabled = false;
        Feedback.Text = "";
        try
        {
            var endpoint = Location.Text.Trim();
            if (save)
            {
                if (Models.SelectedItem is not ModelChoice chosen) throw new InvalidOperationException("Choose a model from the current inventory.");
                await client.Call("local_setup", new { endpoint, model = chosen.Id });
            }
            else
            {
                var rows = (await client.Call("local_models", new { endpoint })).AsArray();
                Models.ItemsSource = rows.Select(m => new ModelChoice(m!.ToString())).ToArray();
                if (rows.Count == 0) Feedback.Text = "The server returned no models.";
                else Models.SelectedIndex = 0;
            }
        }
        catch (InvalidOperationException ex) { Feedback.Text = DisplayText.Visible(ex.Message, multiline: true); }
        catch (Exception ex) { Failure = ex; }
        finally
        {
            working = false;
            Location.IsEnabled = Browse.IsEnabled = Models.IsEnabled = true;
            Apply.IsEnabled = Models.SelectedIndex >= 0;
        }
        if (Failure != null) Close();
        else if (save && Feedback.Text == "") DialogResult = true;
    }

    private async void BrowseClick(object sender, RoutedEventArgs e)
    {
        if (client != null) { await Request(false); return; }
        var picker = new OpenFolderDialog { Title = "Choose a private Charis state folder" };
        if (picker.ShowDialog(this) == true) Location.Text = picker.FolderName;
    }

    private async void ApplyClick(object sender, RoutedEventArgs e)
    {
        if (client != null) { await Request(true); return; }
        try { Folder = StateFolder.Validate(Location.Text); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Feedback.Text = StateFolder.Requirement;
            return;
        }
        DialogResult = true;
    }
}
