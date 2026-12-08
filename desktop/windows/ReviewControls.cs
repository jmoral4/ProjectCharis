using System.Text.Json.Nodes;
using System.Windows;

namespace Charis;

public partial class MainWindow
{
    private void UpdateReview()
    {
        ReviewButton.Visibility = current == null || detail == null ? Visibility.Collapsed : Visibility.Visible;
        if (current == null || detail == null) return;
        if (current["parent_task_id"] != null)
        {
            ReviewButton.Content = "Back to parent";
            return;
        }
        var review = detail["review"]!;
        bool retry = detail["queue"]!.AsArray().Any(q => q!["state"]!.ToString() is "failed" or "interrupted");
        ReviewButton.Content = review["delegation"]?["state"]?.ToString() switch
        {
            "approval" => "Review approval",
            "interrupted" => "Review interrupted",
            "running" or "queued" => "Review in progress",
            _ when retry => "Retry queued work",
            _ when detail["queue"]!.AsArray().Count > 0 => "Review and queue",
            "completed" => "Review result",
            _ => "Reviewer"
        };
    }

    private async void ReviewClick(object sender, RoutedEventArgs e)
    {
        await Perform(async () =>
        {
            if (current == null || detail == null) return;
            if (current["parent_task_id"] is JsonNode parent)
            {
                Select((long)parent);
                return;
            }
            var options = Provider.Items.Cast<Placement>()
                .Where(p => !p.Demo || current["mode"]!.ToString() == "synthetic")
                .Select(p => new ReviewerOption(p.Key, p.Model, p.Device,
                    $"{p.Name}  ·  {p.Model}  ·  {p.DeviceLabel}  ·  {p.Device}"))
                .ToArray();
            var material = fixtures.FirstOrDefault(f => f!["id"]!.ToString() == "delegation")?["material"];
            var dialog = new ReviewWindow(current, detail, options, material) { Owner = this };
            if (dialog.ShowDialog() != true) return;
            if (dialog.InspectId is long child) Select(child);
            else if (dialog.Command != null) await core.Call(dialog.Command, dialog.Arguments);
        });
    }
}
