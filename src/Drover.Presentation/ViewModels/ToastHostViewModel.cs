namespace Drover.Presentation.ViewModels;

/// <summary>
/// The latest feedback and the first available action, with errors announced assertively.
/// </summary>
public sealed partial class ToastHostViewModel : ObservableObject, IDisposable
{
    #region Private Fields

    private readonly ToastService toasts;

    #endregion

    #region Constructors

    // A traditional constructor, because the host listens to the toast service from the moment it exists.
#pragma warning disable IDE0290
    public ToastHostViewModel(ToastService toasts)
#pragma warning restore IDE0290
    {
        this.toasts = toasts;
        toasts.Changed += Refresh;
    }

    #endregion

    #region Properties

    public IReadOnlyList<ToastMessage> Quiet => [.. toasts.Toasts.Where(toast => toast.Kind is not ToastKind.Error)];

    public IReadOnlyList<ToastMessage> Errors => [.. toasts.Toasts.Where(toast => toast.Kind is ToastKind.Error)];

    public IReadOnlyList<ToastMessage> Toasts => toasts.Toasts;

    /// <summary>Raised when the toasts changed. It can come from any thread; the host moves to its own.</summary>
    public event Action? Changed;

    #endregion

    #region Public Methods

    public void Dispose() => toasts.Changed -= Refresh;

    /// <summary>The word that carries the kind. The color only repeats it.</summary>
    public static string? KindWord(ToastKind kind) => kind switch
    {
        ToastKind.Success => "Success",
        ToastKind.Warning => "Warning",
        ToastKind.Error => "Error",
        _ => null,
    };

    public void Dismiss(ToastMessage toast) => toasts.Dismiss(toast.Id);

    /// <summary>Dismissed first, so the action cannot be chosen twice while it runs.</summary>
    public Task Act(ToastMessage toast)
    {
        if (toast.Action is not { } action || !toasts.TakeAction(toast))
        {
            return Task.CompletedTask;
        }

        return action.Run();
    }

    #endregion

    #region Private Methods

    private void Refresh()
    {
        OnPropertyChanged(nameof(Quiet));
        OnPropertyChanged(nameof(Errors));
        Changed?.Invoke();
    }

    #endregion
}
