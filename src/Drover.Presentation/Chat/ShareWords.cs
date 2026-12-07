namespace Drover.Ui.Chat;

/// <summary>What a share that could not be read says to the person, in the words of the uploads spec.</summary>
public static class ShareWords
{
    #region Constants

    /// <summary>Nothing of a share could be read, and it held no words to keep either.</summary>
    public const string NothingReadable = "Nothing that was shared could be read.";

    #endregion

    #region Public Methods

    /// <summary>How much of a share was left out, beside what was shared, as the uploads spec puts it.</summary>
    public static string LeftOut(int leftOut, int total) => leftOut == 1
        ? $"1 of {total} shared items could not be read and was left out."
        : $"{leftOut} of {total} shared items could not be read and were left out.";

    #endregion
}
