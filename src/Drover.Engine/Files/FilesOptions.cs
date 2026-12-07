namespace Drover.Engine.Files;

/// <summary>
/// Settings for files, bound from <c>Files</c>. Zero keeps unsent uploads forever; values below zero, or above
/// <see cref="MaxUnsentUploadDays"/>, are refused at server start.
/// </summary>
public sealed class FilesOptions
{
    #region Constants

    public const string Section = "Files";

    public const int DefaultUnsentUploadDays = 7;

    /// <summary>
    /// The largest allowed value, about 274 years. Far above any real use, and safely inside what a time span and
    /// the database's timestamp can hold, so a larger value cannot crash the sweep at run time.
    /// </summary>
    public const int MaxUnsentUploadDays = 100_000;

    #endregion

    #region Properties

    /// <summary>
    /// How many days an unsent upload is kept before the sweep removes it. Unsent files are the ones a person
    /// uploaded but never sent with a message. Set to zero to keep them forever; defaults to seven.
    /// </summary>
    public int UnsentUploadDays { get; set; } = DefaultUnsentUploadDays;

    #endregion
}

/// <summary>
/// Refuses a <c>Files:UnsentUploadDays</c> value the sweep cannot honor, naming the setting. Runs at server start.
/// </summary>
public sealed class FilesOptionsValidator : IValidateOptions<FilesOptions>
{
    #region Interface Implementations

    public ValidateOptionsResult Validate(string? name, FilesOptions options)
    {
        if (options.UnsentUploadDays < 0)
        {
            return ValidateOptionsResult.Fail(
                $"Files:UnsentUploadDays is {options.UnsentUploadDays}. It must be zero or more; zero keeps unsent uploads forever.");
        }

        if (options.UnsentUploadDays > FilesOptions.MaxUnsentUploadDays)
        {
            return ValidateOptionsResult.Fail(
                $"Files:UnsentUploadDays is {options.UnsentUploadDays}. It must be at most {FilesOptions.MaxUnsentUploadDays}; set it to 0 to keep unsent uploads forever.");
        }

        return ValidateOptionsResult.Success;
    }

    #endregion
}
