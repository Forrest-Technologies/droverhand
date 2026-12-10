namespace Drover.Presentation.ViewModels;

/// <summary>
/// The question this computer asks its person the first time a bot acts in an app in a conversation. Its job: say
/// yes or no to one bot using one app. It shows the oldest request still waiting, wherever in the app the person
/// is, and hands the answer to this computer; the run never waits on it. The bot's and the app's names are text to
/// show, already made safe by the connector, and are never read here.
/// </summary>
public sealed class ScreenAppPromptViewModel : ObservableObject
{
    #region Private Fields

    private readonly IThisComputer? thisComputer;

    #endregion

    #region Constants

    public const string AllowOnceWords = "Allow once";

    public const string DontAllowWords = "Don't allow";

    public const string ChoicesSentence =
        "Allow once lasts for this conversation until you close Drover. Always allow is kept on this computer, and you can remove it under Computers.";

    #endregion

    #region Constructors

    public ScreenAppPromptViewModel(IThisComputer? thisComputer = null)
    {
        this.thisComputer = thisComputer;
        thisComputer?.Changed += Changed;
    }

    #endregion

    #region Properties

    /// <summary>The request the person is asked now, or null when none waits.</summary>
    public ScreenAppRequest? Current => thisComputer?.Screen.Asking is { Count: > 0 } asking ? asking[0] : null;

    public bool Open => Current is not null;

    /// <summary>"Atlas needs your yes to use Mail."</summary>
    public string? Question => Current is { } request ? QuestionFor(request.Bot, request.App) : null;

    public string? AlwaysAllowWords => Current is { } request ? AlwaysAllowFor(request.App) : null;

    #endregion

    #region Public Methods

    public static string QuestionFor(string bot, string app) => $"{bot} needs your yes to use {app}.";

    public static string AlwaysAllowFor(string app) => $"Always allow {app}";

    public void Answer(ScreenAppChoice choice)
    {
        if (Current is { } request)
        {
            thisComputer?.AnswerApp(request.Id, choice);
        }
    }

    /// <summary>Closed without an answer: nothing is allowed, and the app asks again at its next use.</summary>
    public void Close()
    {
        if (Current is { } request)
        {
            thisComputer?.AnswerApp(request.Id, null);
        }
    }

    #endregion

    #region Private Methods

    private void Changed()
    {
        OnPropertyChanged(nameof(Current));
        OnPropertyChanged(nameof(Open));
        OnPropertyChanged(nameof(Question));
        OnPropertyChanged(nameof(AlwaysAllowWords));
    }

    #endregion
}
