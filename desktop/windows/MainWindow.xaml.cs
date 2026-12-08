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
        string Device, string DeviceLabel, bool? Loaded, string? Reason)
    {
        public string Description => $"{Name}  ·  {Model}  ·  {DeviceLabel}";
    }
    private readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromMilliseconds(400) };
    private readonly Dictionary<long, string> drafts = new();
    private readonly SemaphoreSlim gate = new(1);
    private readonly List<JsonNode> history = new();
    private CoreClient core = null!;
    private JsonNode? current, detail;
    private bool bundled;
    private JsonArray fixtures = new();
    private long id;
    private bool updating, busy, closed, offline;
    private string? rendered;
    private Placement? Choice => Provider.SelectedItem as Placement;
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
            if (exiting || offline || !timer.IsEnabled) return;
            e.Cancel = true;
            Hide();
        };
        Closed += (_, _) => { closed = true; timer.Stop(); activation?.Dispose(); core?.Dispose(); };
    }

    private void Disconnect(Exception ex)
    {
        timer.Stop();
        offline = true;
        Connection.Text = "Core disconnected";
        Error.Text = ex.Message;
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
            catch (InvalidOperationException ex) { Error.Text = ex.Message; }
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
        id = next;
        Prompt.Text = drafts.GetValueOrDefault(id, "");
        current = detail = null;
        bundled = false;
        history.Clear();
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
        var rows = chats.Where(c => c["parent_task_id"] == null).Select(c => new Row((long)c["id"]!, (string)c["title"]!,
            $"{c["state"]}  ·  {c["provider"]}")).ToList();
        current = chats.Find(c => (long)c["id"]! == id);
        var options = (await core.Call("inventory")).AsArray().OfType<JsonObject>()
            .Select(p => new Placement((string)p["provider"]!, (string)p["label"]! +
                ((bool)p["ready"]! ? "" : " (offline)"), (string)p["model"]!,
                (bool)p["synthetic_only"]!, (bool)p["ready"]!, (string)p["device"]!,
                (string)p["device_label"]!, (bool?)p["loaded"], (string?)p["reason"])).ToList();
        updating = true;
        try
        {
            if (!rows.SequenceEqual(Chats.Items.Cast<Row>())) Chats.ItemsSource = rows;
            Chats.SelectedItem = rows.Find(r => r.Id == id);
            string key = current?["provider"]?.ToString() ?? Choice?.Key ?? "scripted";
            if (!options.SequenceEqual(Provider.Items.Cast<Placement>())) Provider.ItemsSource = options;
            Provider.SelectedItem = options.Find(p => p.Key == key);
        }
        finally { updating = false; }
        Connection.Text = "●  Local Core connected";
        Heading.Text = current?["title"]?.ToString() ?? "New chat";
        if (current != null)
        {
            detail = await core.Call("chat", new { task_id = id });
            if (current["parent_task_id"] == null && current["mode"]!.ToString() == "synthetic" && Examples.ItemsSource == null)
            {
                var fixture = fixtures.First(f => f!["id"]!.ToString() == detail["session"]!["fixture_id"]!.ToString());
                Examples.ItemsSource = fixture!["questions"]!.AsArray().Select(q => q!.ToString()).ToList();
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
            Examples.ItemsSource = fixtures.Select(f => f!["title"]!.ToString()).ToList();
            Examples.SelectedIndex = 0;
        }
        Examples.Visibility = demo ? Visibility.Visible : Visibility.Collapsed;
        Prompt.Visibility = demo ? Visibility.Collapsed : Visibility.Visible;
        Examples.IsEnabled = !busy;
        Provider.IsEnabled = !busy && !child && (id == 0 || (State is "ready" or "waiting" or "paused" && (int?)current?["queued_count"] == 0));
        Prompt.IsReadOnly = busy || State is "cancelled" or "completed" or "paused" or "ready";
        Send.IsEnabled = !busy && !child && Choice?.Ready == true && State is "new" or "waiting" or "running" or "queued" or "ready" or "paused" or "blocked";
        Send.Content = State switch { "ready" => "Run", "paused" => Exhausted ? "New turn" : "Retry", "running" or "queued" or "blocked" => "Queue", _ => "Send   ↑" };
        Cancel.Visibility = !child && State is not ("new" or "cancelled" or "completed") ? Visibility.Visible : Visibility.Collapsed;
        Subtitle.Text = id == 0 ? (demo ? $"{Choice?.Model}  ·  Bundled prompts only" : "Local scripted session")
            : $"{current?["model"]}  ·  {State}  ·  {current?["queued_count"]} queued";
        Hint.Text = child ? "Reviewer transcript  ·  Manage this review from the parent chat." :
            Choice?.Ready == false ? $"Unavailable  ·  {Choice.Reason}" :
            Choice?.Demo == true ? $"Examples only  ·  Loaded: {Choice.Loaded?.ToString() ?? "unknown"}  ·  Cancelling may leave the model computing." :
            demo ? "Set up first to configure a reviewer before running the example." :
            "Enter to send   ·   Shift + Enter for a new line";
        Welcome.Visibility = id == 0 ? Visibility.Visible : Visibility.Collapsed;
        Mode.Visibility = Choice?.Demo == true ? Visibility.Collapsed : Visibility.Visible;
        Mode.Content = demo ? "Return to typed chat" : "Try bundled examples";
        Intro.Text = Choice?.Demo == true ? $"Run a bundled example on {Choice.DeviceLabel} with {Choice.Model}." :
            demo ? "Choose Delegated cache review and Set up first to try a reviewer." :
            "Scripted chats simulate replies locally. No model is called.";
    }

    private async Task ReadHistory(JsonNode chat)
    {
        long session = (long)chat["session_id"]!;
        while (history.Count < (long)chat["history_cursor"]!)
        {
            var page = await core.Call("events", new { task_id = id, after = history.Count, limit = 20 });
            if ((long)page["session_id"]! != session || page["events"]!.AsArray().Count == 0)
                throw new IOException("Unexpected Core history page.");
            foreach (var e in page["events"]!.AsArray().OfType<JsonObject>())
            {
                if ((long)e["task_id"]! != id || (long)e["session_id"]! != session ||
                    (long)e["sequence"]! != history.Count + 1) throw new IOException("Chat history is inconsistent.");
                history.Add(e);
            }
            if ((long)page["cursor"]! != history.Count) throw new IOException("Invalid chat cursor.");
        }
        string stamp = $"{history.Count}/{State}/{chat["active_request_id"]}";
        if (rendered == stamp) return;
        bool follow = rendered == null || Scroll.ScrollableHeight - Scroll.VerticalOffset < 40;
        rendered = stamp;
        Messages.Children.Clear();
        string? active = chat["active_request_id"]?.ToString();
        var placement = new Dictionary<string, string>();
        var partial = new System.Text.StringBuilder();
        foreach (var e in history)
        {
            var body = JsonNode.Parse(e["content"]!.ToString())!;
            string? request = e["request_id"]?.ToString();
            switch (e["kind"]!.ToString())
            {
                case "dispatched" when request != null:
                    placement[request] = $"{body["model"]}  ·  {body["device"]}";
                    break;
                case "turn_started": AddLine("You", body["input"]!.ToString()); break;
                case "answered":
                    AddLine("Charis  ·  " + placement.GetValueOrDefault(request ?? "", "Core"), body["text"]!.ToString());
                    if (request == active) partial.Clear();
                    break;
                case "paused": AddLine("Paused", body["reason"]!.ToString()); break;
                case "stream" when active != null && active == request: partial.Append(body["text"]); break;
            }
        }
        if (partial.Length > 0) AddLine("Charis  ·  streaming", partial.ToString());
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
