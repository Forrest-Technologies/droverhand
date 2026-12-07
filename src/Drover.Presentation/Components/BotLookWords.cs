namespace Drover.Ui.Components;

/// <summary>Short setup and failure words shared by the bot look section.</summary>
public static class BotLookWords
{
    #region Properties

    public static string MissingImageModel => "Generating a picture needs a model that makes images.";

    public static string GenerationNotAllowed => "This server does not allow generating pictures.";

    public static string PictureHint => "A head and shoulders works best: one character, facing you.";

    public static string SomePicturesKeepTheirBackgrounds =>
        "Some pictures keep their backgrounds because they could not be removed.";

    public static string KeepsGoing => "The server keeps working if you leave. Come back to this page to see the look.";

    #endregion

    #region Public Methods

    /// <summary>One image model in the chooser, saying when it cannot copy a picture.</summary>
    public static string ModelChoice(BotLookModel model) => model.KeepsPicture
        ? $"{model.DisplayName} · {model.ConnectionName}"
        : $"{model.DisplayName} · {model.ConnectionName} · cannot copy a picture";

    #endregion
}
