namespace Drover.Client.Runs;

/// <summary>
/// The messages a chat screen shows: the conversation as stored, then whatever the active run has produced or taken
/// that the stored list does not have in place yet, then the messages still pending. A message appears once: one
/// the run completed as stored, and one that was pending when the list was fetched where the run delivered it.
/// </summary>
public static class ChatTimeline
{
    #region Public Methods

    public static ImmutableList<MessageView> Merge(IEnumerable<MessageResponse> stored, RunView? run)
    {
        var (positioned, pending) = PrepareStored(stored);
        return Merge(positioned, pending, run);
    }

    public static (ImmutableList<MessageView> Positioned, ImmutableList<MessageView> Pending) PrepareStored(
        IEnumerable<MessageResponse> stored)
    {
        List<MessageResponse> positioned = [];
        List<MessageResponse> pending = [];

        foreach (var message in stored)
        {
            if (message.Position is not null)
            {
                positioned.Add(message);
            }
            else
            {
                pending.Add(message);
            }
        }

        positioned.Sort((left, right) => Nullable.Compare(left.Position, right.Position));
        return ([.. positioned.Select(MessageView.From)], [.. pending.Select(MessageView.From)]);
    }

    public static ImmutableList<MessageView> Merge(
        ImmutableList<MessageView> positioned,
        ImmutableList<MessageView> pending,
        RunView? run)
    {
        if (run is null or { Messages.Count: 0 } && pending.Count == 0)
        {
            return positioned;
        }

        var known = positioned.Select(message => message.Id).ToHashSet();
        var merged = positioned;

        if (run is { Messages.Count: > 0 })
        {
            var fromRun = run.Messages.Where(message => known.Add(message.Id)).ToList();
            if (fromRun.Count > 0)
            {
                merged = merged.AddRange(fromRun);
            }
        }

        if (pending.Count > 0)
        {
            var trailing = pending.Where(message => known.Add(message.Id)).ToList();
            if (trailing.Count > 0)
            {
                merged = merged.AddRange(trailing);
            }
        }

        return merged;
    }

    #endregion
}
