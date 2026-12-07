namespace Drover.Ui.Components;

/// <summary>
/// Keeps recent feedback and actions such as Undo. Repeated feedback refreshes one toast. Feedback expires on its
/// own; actions stay available until used, dismissed or withdrawn at their deadline.
/// </summary>
public sealed class ToastService(TimeProvider time)
{
    #region Private Fields

    private const int RecentFeedback = 3;

    private static readonly TimeSpan toastLifetime = TimeSpan.FromSeconds(6);

    private ImmutableList<ToastMessage> toasts = [];

    private long lastId;

    #endregion

    #region Properties

    public IReadOnlyList<ToastMessage> Toasts => toasts;

    public event Action? Changed;

    #endregion

    #region Public Methods

    public void Show(string message, ToastKind kind = ToastKind.Info, ToastAction? action = null)
    {
        var id = Interlocked.Increment(ref lastId);
        var toast = new ToastMessage(id, message, kind, action) { Revision = id };
        ImmutableInterlocked.Update(ref toasts, items =>
        {
            if (action is not null)
            {
                return items.Add(toast);
            }

            var duplicate = items.FindLastIndex(item => item.Action is null && item.Kind == kind && item.Message == message);
            toast = toast with { Id = duplicate < 0 ? id : items[duplicate].Id };
            return AddFeedback(duplicate < 0 ? items : items.RemoveAt(duplicate), toast);
        });

        _ = Expire(toast);
        Changed?.Invoke();
    }

    public void Dismiss(long id) => Remove(toast => toast.Id == id);

    /// <summary>Claims the action only while that same offer is still available.</summary>
    public bool TakeAction(ToastMessage toast) =>
        toast.Action is not null && Remove(item => item.Id == toast.Id && item.Action == toast.Action);

    #endregion

    #region Private Methods

    private static ImmutableList<ToastMessage> AddFeedback(ImmutableList<ToastMessage> items, ToastMessage toast)
    {
        if (items.Count(item => item.Action is null) >= RecentFeedback)
        {
            items = items.RemoveAt(items.FindIndex(item => item.Action is null));
        }

        return items.Add(toast);
    }

    private async Task Expire(ToastMessage toast)
    {
        if (toast.Action is { } action)
        {
            if (action.Until is not { } until)
            {
                return;
            }

            var left = until - time.GetUtcNow();
            if (left > TimeSpan.Zero)
            {
                await Task.Delay(left, time);
            }

            if (!ImmutableInterlocked.Update(ref toasts, items =>
                {
                    var index = items.FindIndex(item => item.Id == toast.Id);
                    return index < 0 ? items : AddFeedback(items.RemoveAt(index), toast with { Action = null });
                }))
            {
                return;
            }

            Changed?.Invoke();
        }

        await Task.Delay(toastLifetime, time);
        Remove(item => item.Id == toast.Id && item.Revision == toast.Revision);
    }

    private bool Remove(Predicate<ToastMessage> match)
    {
        if (!ImmutableInterlocked.Update(ref toasts, items => items.RemoveAll(match)))
        {
            return false;
        }

        Changed?.Invoke();
        return true;
    }

    #endregion
}
