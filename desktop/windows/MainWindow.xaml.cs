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
    private record Placement(string Key, string Name, string Model, bool Demo, bool Ready);
    private readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromMilliseconds(400) };
    private readonly Dictionary<long, string> drafts = new();
    private readonly SemaphoreSlim gate = new(1);
    private readonly List<JsonNode> history = new();
    private CoreClient core = null!;
    private JsonNode? current;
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
                string state = Environment.GetEnvironmentVariable("CHARIS_DESKTOP_STATE") ??
                    Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Charis", "Desktop");
                core = new CoreClient(state);
                await Perform(async () => fixtures = (await core.Call("fixtures")).AsArray());
                if (!offline) timer.Start();
                Prompt.Focus();
            }
            catch (Exception ex) { Disconnect(ex); }
        };
        timer.Tick += async (_, _) =>
        {
            if (busy || !gate.Wait(0)) return;
            try { await Refresh(); }
            catch (Exception ex) { Disconnect(ex); }
            finally { gate.Release(); }
        };
        Closed += (_, _) => { closed = true; timer.Stop(); core?.Dispose(); };
    }

    private void Disconnect(Exception ex)
    {
        timer.Stop();
        offline = true;
        Connection.Text = "Core disconnected";
        Error.Text = ex.Message;
        Send.IsEnabled = Cancel.IsEnabled = NewChat.IsEnabled = Chats.IsEnabled = false;
        Prompt.IsReadOnly = true;
    }

    private async Task Perform(Func<Task> action)
    {
        if (busy || offline || closed) return;
        busy = true;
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
                UpdateComposer();
            }
        }
    }

    private void Select(long next)
    {
        drafts[id] = Prompt.Text;
        id = next;
        Prompt.Text = drafts.GetValueOrDefault(id, "");
        current = null;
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
            .Where(c => c["parent_task_id"] == null).Reverse().ToList();
        var rows = chats.Select(c => new Row((long)c["id"]!, (string)c["title"]!,
            $"{c["state"]}  ·  {c["provider"]}")).ToList();
        current = chats.Find(c => (long)c["id"]! == id);
        var options = (await core.Call("inventory")).AsArray().OfType<JsonObject>()
            .Select(p => new Placement((string)p["provider"]!, (string)p["label"]! +
                ((bool)p["ready"]! ? "" : " (offline)"), (string)p["model"]!,
                (bool)p["synthetic_only"]!, (bool)p["ready"]!)).ToList();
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
            if (current["mode"]!.ToString() == "synthetic" && Examples.ItemsSource == null)
            {
                var chat = await core.Call("chat", new { task_id = id });
                var fixture = fixtures.First(f => f!["id"]!.ToString() == chat["session"]!["fixture_id"]!.ToString());
                Examples.ItemsSource = fixture!["questions"]!.AsArray().Select(q => q!.ToString()).ToList();
                Examples.SelectedIndex = 0;
            }
            await ReadHistory(current);
        }
        UpdateComposer();
    }

    private void UpdateComposer()
    {
        if (offline) return;
        bool demo = id == 0 ? Choice?.Demo == true : current?["mode"]?.ToString() == "synthetic";
        if (demo && id == 0 && Examples.ItemsSource == null)
        {
            Examples.ItemsSource = fixtures.Select(f => f!["title"]!.ToString()).ToList();
            Examples.SelectedIndex = 0;
        }
        Examples.Visibility = demo ? Visibility.Visible : Visibility.Collapsed;
        Prompt.Visibility = demo ? Visibility.Collapsed : Visibility.Visible;
        Examples.IsEnabled = !busy;
        Provider.IsEnabled = !busy && id == 0;
        Prompt.IsReadOnly = busy || State is "cancelled" or "completed" or "paused" or "ready";
        Send.IsEnabled = !busy && Choice?.Ready == true && State is "new" or "waiting" or "running" or "queued" or "ready" or "paused";
        Send.Content = State switch { "ready" => "Run", "paused" => "Resume", "running" or "queued" => "Queue", _ => "Send   ↑" };
        Cancel.Visibility = State is "running" or "queued" or "paused" ? Visibility.Visible : Visibility.Collapsed;
        Subtitle.Text = id == 0 ? (demo ? $"{Choice?.Model}  ·  Bundled prompts only" : "Local scripted session")
            : $"{current?["model"]}  ·  {State}  ·  {current?["queued_count"]} queued";
        Hint.Text = demo ? "Only bundled examples can use local inference." :
            "Enter to send   ·   Shift + Enter for a new line";
        Welcome.Visibility = id == 0 && !demo ? Visibility.Visible : Visibility.Collapsed;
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
        string partial = "";
        foreach (var e in history)
        {
            var body = JsonNode.Parse(e["content"]!.ToString())!;
            string? request = e["request_id"]?.ToString();
            switch (e["kind"]!.ToString())
            {
                case "turn_started": AddLine("You", body["input"]!.ToString()); break;
                case "answered":
                    AddLine("Charis", body["text"]!.ToString());
                    if (request == active) partial = "";
                    break;
                case "stream" when active != null && active == request: partial += body["text"]; break;
            }
        }
        if (partial.Length > 0) AddLine("Charis  ·  streaming", partial);
        if (follow) Scroll.ScrollToEnd();
    }

    private void AddLine(string role, string text)
    {
        Messages.Children.Add(new TextBlock { Text = role, FontWeight = FontWeights.SemiBold,
            Foreground = Brushes.Teal, Margin = new Thickness(0, 16, 0, 6) });
        Messages.Children.Add(new TextBox { Text = text, IsReadOnly = true, BorderThickness = new Thickness(0),
            Background = Brushes.Transparent, TextWrapping = TextWrapping.Wrap, FontSize = 16 });
    }

    private async Task Submit()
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
                await core.Call("configure", new { task_id = id, provider = p.Key, model = p.Model, device = "local" });
        }
        var args = new JsonObject { ["task_id"] = id };
        if (p.Key is "scripted" or "scripted-b") args["script"] = "slow";
        string command = "run";
        if (State == "paused")
        {
            command = "resume";
            args["new_turn"] = (int?)current!["remaining_calls"] == 0 ||
                (double?)current["deadline"] <= DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;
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
        await Perform(Submit);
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

    private void ProviderChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!updating) UpdateComposer();
    }

    private void DemoClick(object sender, RoutedEventArgs e)
    {
        if (busy || offline) return;
        Prompt.Text = fixtures.First(f => f!["id"]!.ToString() == "storage")!["objective"]!.ToString();
        Prompt.Focus();
    }

    private async void CancelClick(object sender, RoutedEventArgs e)
    {
        if (MessageBox.Show(this, "Cancel this chat and discard queued work? This cannot be undone.",
            "Charis", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes)
            await Perform(async () => await core.Call("cancel", new { task_id = id }));
    }
}
