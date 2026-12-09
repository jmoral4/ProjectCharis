using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace Charis;

public partial class MainWindow : Window
{
    private record Row(long Id, string Title, string Detail);
    private record Placement(string Key, string Name, string Model, bool Demo, bool Ready,
        string Device, string DeviceLabel, bool? Loaded, string? Reason, bool Answer, bool Main, bool Reviewer)
    {
        public string Description => DisplayText.Visible($"{Name}  ·  {Model}  ·  {DeviceLabel}  ·  {Roles}");
        private string Roles => !Answer && !Main && !Reviewer ? "Roles unknown" :
            string.Join(", ", new[] { Answer ? "answer" : null, Main ? "structured main" : null, Reviewer ? "reviewer" : null }.OfType<string>());
    }
    private List<Placement> inventory = new();
    private readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromMilliseconds(400) };
    private readonly Dictionary<long, string> drafts = new();
    private readonly SemaphoreSlim gate = new(1);
    private TranscriptHistory history = new();
    private bool partialDisplayed;
    private CoreClient core = null!;
    private JsonNode? current, detail;
    private bool bundled;
    private JsonArray fixtures = new();
    private long id;
    private bool updating, busy, closed, offline;
    private string? rendered;
    private Placement? Choice => Provider.SelectedItem as Placement;
    private bool CanPlaceMain(Placement p) =>
        (id == 0 || !p.Demo || current?["mode"]?.ToString() == "synthetic") &&
        (current?["parent_task_id"] != null ? p.Reviewer : detail?["review"]?["settings"] != null ? p.Main : p.Answer);
    private string State => current?["state"]?.ToString() ?? "new";

    public MainWindow()
    {
        InitializeComponent();
        Loaded += async (_, _) =>
        {
            try
            {
                await Connect(InitialState());
                Prompt.Focus();
            }
            catch (Exception ex) { Disconnect(ex); }
        };
        timer.Tick += async (_, _) =>
        {
            if (busy || !gate.Wait(0)) return;
            try
            {
                if (activation?.WaitOne(0) == true) RestoreWindow();
                if (IsVisible) await Refresh();
                else
                {
                    var status = await core.Call("desktop_status");
                    if (IsVisible || quitting) return;
                    if (!(bool)status["working"]! && !(bool)status["listening"]!)
                    {
                        if (activation?.WaitOne(0) == true) RestoreWindow();
                        else { exiting = true; Close(); }
                    }
                }
            }
            catch (Exception ex) { Disconnect(ex); }
            finally { gate.Release(); }
        };
        Closing += (_, e) =>
        {
            if (quitting && !exiting && !offline) { e.Cancel = true; return; }
            if (exiting || offline || !timer.IsEnabled) return;
            e.Cancel = true;
            Hide();
        };
        Closed += (_, _) => { closed = true; StopTray(); timer.Stop(); activation?.Dispose(); core?.Dispose(); };
    }

    private void Disconnect(Exception ex)
    {
        StopTray();
        timer.Stop();
        offline = true;
        Connection.Text = "Core disconnected";
        Error.Text = DisplayText.Visible(ex.Message, multiline: true);
        Send.IsEnabled = Cancel.IsEnabled = NewChat.IsEnabled = Chats.IsEnabled = false;
        Prompt.IsReadOnly = true;
        if (!IsVisible) Close();
    }

    private async Task Perform(Func<Task> action)
    {
        if (busy || offline || closed) return;
        busy = true;
        ModelButton.IsEnabled = MeshButton.IsEnabled = ReviewButton.IsEnabled = false;
        NewChat.IsEnabled = Chats.IsEnabled = Send.IsEnabled = Cancel.IsEnabled = Provider.IsEnabled = false;
        Prompt.IsReadOnly = true;
        Error.Text = "";
        await gate.WaitAsync();
        try
        {
            try { await action(); }
            catch (InvalidOperationException ex) { Error.Text = DisplayText.Visible(ex.Message, multiline: true); }
            await Refresh();
        }
        catch (Exception ex) { Disconnect(ex); }
        finally
        {
            gate.Release();
            busy = false;
            if (!offline)
            {
                NewChat.IsEnabled = Chats.IsEnabled = Cancel.IsEnabled = true;
                ModelButton.IsEnabled = MeshButton.IsEnabled = ReviewButton.IsEnabled = true;
                UpdateComposer();
            }
        }
    }

    private void Select(long next)
    {
        drafts[id] = Prompt.Text;
        DisplaySelection(next, drafts.GetValueOrDefault(next, ""));
    }

    private void ResetWorkspace()
    {
        drafts.Clear();
        // Also discard WPF's undo history; old text must not be recoverable in the new workspace.
        Prompt.IsUndoEnabled = false;
        try { DisplaySelection(0, ""); }
        finally { Prompt.IsUndoEnabled = true; }
    }

    private void DisplaySelection(long next, string draft)
    {
        id = next;
        Prompt.Text = draft;
        current = detail = null;
        bundled = false;
        history = new();
        partialDisplayed = false;
        Messages.Children.Clear();
        Examples.ItemsSource = null;
        rendered = null;
        Welcome.Visibility = id == 0 ? Visibility.Visible : Visibility.Collapsed;
        Scroll.Visibility = id == 0 ? Visibility.Collapsed : Visibility.Visible;
    }

    private async Task Refresh()
    {
        var chats = (await core.Call("status")).AsArray().OfType<JsonObject>()
            .Reverse().ToList();
        var rows = chats.Where(c => c["parent_task_id"] == null).Select(c => new Row((long)c["id"]!, DisplayText.Visible((string)c["title"]!),
            DisplayText.Visible($"{c["state"]}  ·  {c["provider"]}"))).ToList();
        current = chats.Find(c => (long)c["id"]! == id);
        detail = current == null ? null : await core.Call("chat", new { task_id = id });
        static bool Supports(JsonObject p, string role) =>
            p["roles"] is JsonArray roles && roles.Any(r => (string?)r == role);
        inventory = (await core.Call("inventory")).AsArray().OfType<JsonObject>()
            .Select(p => new Placement((string)p["provider"]!, (string)p["label"]! +
                ((bool)p["ready"]! ? "" : " (unavailable)"), (string)p["model"]!,
                (bool)p["synthetic_only"]!, (bool)p["ready"]!, (string)p["device"]!,
                (string)p["device_label"]!, (bool?)p["loaded"], (string?)p["reason"],
                Supports(p, "answer"), Supports(p, "main"), Supports(p, "reviewer"))).ToList();
        updating = true;
        try
        {
            if (!rows.SequenceEqual(Chats.Items.Cast<Row>())) Chats.ItemsSource = rows;
            Chats.SelectedItem = rows.Find(r => r.Id == id);
            string key = current?["provider"]?.ToString() ?? Choice?.Key ?? "scripted";
            var options = inventory.Where(p => CanPlaceMain(p) || p.Key == current?["provider"]?.ToString()).ToList();
            if (!options.SequenceEqual(Provider.Items.Cast<Placement>())) Provider.ItemsSource = options;
            Provider.SelectedItem = options.Find(p => p.Key == key &&
                (current == null || p.Model == (string?)current["model"] && p.Device == (string?)current["device"]));
        }
        finally { updating = false; }
        Connection.Text = "●  Local Core connected";
        Heading.Text = DisplayText.Visible(current?["title"]?.ToString() ?? "New chat");
        if (current != null && detail != null)
        {
            if (current["parent_task_id"] == null && current["mode"]!.ToString() == "synthetic" && Examples.ItemsSource == null)
            {
                var fixture = fixtures.First(f => f!["id"]!.ToString() == detail["session"]!["fixture_id"]!.ToString());
                Examples.ItemsSource = fixture!["questions"]!.AsArray().Select(q => DisplayText.Visible(q!.ToString())).ToList();
                Examples.SelectedIndex = 0;
            }
            await ReadHistory(current);
        }
        UpdateReview();
        UpdateComposer();
    }

    private void UpdateComposer()
    {
        if (offline) return;
        bool child = current?["parent_task_id"] != null;
        bool demo = id == 0 ? bundled || Choice?.Demo == true : current?["mode"]?.ToString() == "synthetic";
        Composer.Visibility = child ? Visibility.Collapsed : Visibility.Visible;
        CreateDemo.Visibility = demo && id == 0 ? Visibility.Visible : Visibility.Collapsed;
        CreateDemo.IsEnabled = !busy && Choice != null;
        if (demo && id == 0 && Examples.ItemsSource == null)
        {
            Examples.ItemsSource = fixtures.Select(f => DisplayText.Visible(f!["title"]!.ToString())).ToList();
            Examples.SelectedIndex = 0;
        }
        Examples.Visibility = demo ? Visibility.Visible : Visibility.Collapsed;
        Prompt.Visibility = demo ? Visibility.Collapsed : Visibility.Visible;
        Examples.IsEnabled = !busy;
        Provider.IsEnabled = !busy && !child && (id == 0 || (State is "ready" or "waiting" or "paused" && (int?)current?["queued_count"] == 0));
        Prompt.IsReadOnly = busy || State is "cancelled" or "completed" or "paused" or "ready";
        Send.IsEnabled = !busy && !child && Choice is { Ready: true } choice && CanPlaceMain(choice) && State is "new" or "waiting" or "running" or "queued" or "ready" or "paused" or "blocked";
        Send.Content = State switch { "ready" => "Run", "paused" => Exhausted ? "New turn" : "Retry", "running" or "queued" or "blocked" => "Queue", _ => "Send   ↑" };
        Cancel.Visibility = !child && State is not ("new" or "cancelled" or "completed") ? Visibility.Visible : Visibility.Collapsed;
        bool simulated = Choice?.Key is "scripted" or "scripted-b";
        Subtitle.Text = DisplayText.Visible(id == 0 ? (demo ? $"{Choice?.Model}  ·  Bundled prompts only" : Choice?.Name ?? "Select a model")
            : $"{current?["model"]}  ·  {State}  ·  {current?["queued_count"]} queued");
        Hint.Text = child ? "Reviewer transcript  ·  Manage this review from the parent chat." :
            Choice?.Ready == false ? DisplayText.Visible($"Unavailable  ·  {Choice.Reason}") :
            Choice is Placement selected && !CanPlaceMain(selected) ? "This placement does not advertise the required role. Choose a compatible model." :
            Choice?.Demo == true ? $"Examples only  ·  Loaded: {Choice.Loaded?.ToString() ?? "unknown"}  ·  Cancelling may leave the model computing." :
            demo ? "Set up first to configure a reviewer before running the example." :
            "Enter to send   ·   Shift + Enter for a new line";
        Welcome.Visibility = id == 0 ? Visibility.Visible : Visibility.Collapsed;
        Mode.Visibility = Choice?.Demo == true ? Visibility.Collapsed : Visibility.Visible;
        Mode.Content = demo ? "Return to typed chat" : "Try bundled examples";
        Intro.Text = Choice?.Demo == true ? DisplayText.Visible($"Run a bundled example on {Choice.DeviceLabel} with {Choice.Model}.") :
            demo ? "Choose Delegated cache review and Set up first to try a reviewer." :
            simulated ? "Scripted chats simulate replies locally. No model is called." : "Choose a model and device to start a conversation.";
    }

    private async Task ReadHistory(JsonNode chat)
    {
        long session = (long)chat["session_id"]!;
        var additions = new List<TranscriptHistory.Line>();
        long target = (long)chat["history_cursor"]!;
        for (int pageIndex = 0; pageIndex < 100 && history.Cursor < target; pageIndex++)
        {
            var page = await core.Call("events", new { task_id = id, after = history.Cursor, limit = 20 });
            additions.AddRange(history.Append(page, id, session));
        }
        string stamp = $"{history.Cursor}/{State}/{chat["active_request_id"]}";
        if (rendered == stamp) return;
        bool follow = rendered == null || Scroll.ScrollableHeight - Scroll.VerticalOffset < 40;
        rendered = stamp;
        if (partialDisplayed) Messages.Children.RemoveRange(Messages.Children.Count - 2, 2);
        foreach (var line in additions) AddLine(line.Role, line.Text);
        var partial = history.Provisional(State == "running" ? (string?)chat["active_request_id"] : null);
        partialDisplayed = partial != null;
        if (partial != null) AddLine("Charis  ·  streaming", partial);
        if (follow) Scroll.ScrollToEnd();
    }

    private void AddLine(string role, string text)
    {
        Messages.Children.Add(new TextBlock { Text = role, FontWeight = FontWeights.SemiBold,
            Foreground = Brushes.Teal, Margin = new Thickness(0, 16, 0, 6) });
        Messages.Children.Add(new TextBox { Text = text, IsReadOnly = true, BorderThickness = new Thickness(0),
            Background = Brushes.Transparent, TextWrapping = TextWrapping.Wrap, FontSize = 16 });
    }

    private bool Exhausted => (int?)current?["remaining_calls"] == 0 ||
        (double?)current?["deadline"] <= DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;

    private async Task Submit(bool setupOnly = false)
    {
        if (Choice is not Placement p) return;
        string text = Prompt.Text;
        int example = Examples.SelectedIndex;
        bool creating = id == 0;
        bool demo = Examples.Visibility == Visibility.Visible;
        if (!demo && State is not ("ready" or "paused") && string.IsNullOrWhiteSpace(text)) return;
        if (creating)
        {
            var created = demo ? await core.Call("new_demo", new { fixture_id = fixtures[example]!["id"]!.ToString() })
                : await core.Call("new", new { objective = text });
            if (!demo) Prompt.Clear();
            Select((long)created);
            if (p.Key != "scripted")
                await Configure(p);
            if (setupOnly) return;
        }
        var args = new JsonObject { ["task_id"] = id };
        if (p.Key is "scripted" or "scripted-b") args["script"] = "slow";
        string command = "run";
        if (State == "paused")
        {
            command = "resume";
            args["new_turn"] = Exhausted;
        }
        else if (!creating && State != "ready")
        {
            command = demo ? "demo_ask" : "ask";
            if (demo) args["question_index"] = example;
            else args["question"] = text;
        }
        await core.Call(command, args);
        if (command == "ask") Prompt.Clear();
    }

    private async void SendClick(object sender, RoutedEventArgs e)
    {
        if (!Send.IsEnabled) return;
        await Perform(() => Submit());
        Prompt.Focus();
    }

    private void OnKey(object sender, KeyEventArgs e)
    {
        if (e.Key != Key.Enter || Keyboard.Modifiers != ModifierKeys.None) return;
        e.Handled = true;
        SendClick(sender, e);
    }

    private async void NewClick(object sender, RoutedEventArgs e)
    {
        await Perform(() => { Select(0); return Task.CompletedTask; });
        Prompt.Focus();
    }

    private async void SelectedChat(object sender, SelectionChangedEventArgs e)
    {
        if (!updating && Chats.SelectedItem is Row row && row.Id != id)
            await Perform(() => { Select(row.Id); return Task.CompletedTask; });
    }

    private async Task Configure(Placement p)
    {
        await core.Call("configure", new { task_id = id, provider = p.Key, model = p.Model, device = p.Device });
    }

    private async void ProviderChanged(object sender, SelectionChangedEventArgs e)
    {
        if (updating || busy || Choice is not Placement p) return;
        if (id == 0) UpdateComposer();
        else await Perform(() => Configure(p));
    }

    private async void CreateClick(object sender, RoutedEventArgs e)
    {
        await Perform(() => Submit(true));
    }

    private void DemoClick(object sender, RoutedEventArgs e)
    {
        if (busy || offline) return;
        bundled = !bundled;
        UpdateComposer();
    }

    private async void CancelClick(object sender, RoutedEventArgs e)
    {
        if (MessageBox.Show(this, "Cancel this chat and discard queued work? This cannot be undone.",
            "Charis", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes)
            await Perform(async () => await core.Call("cancel", new { task_id = id }));
    }
}
