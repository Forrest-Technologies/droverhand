namespace Drover.Contracts.Voice;

/// <summary>The public ID of a face from the Talking Avatar catalog. An empty field clears the selection.</summary>
public static class TalkingAvatarSelection
{
    #region Constants

    public const string InvalidId = "Enter a Talking Avatar ID, such as ava4, or leave it empty.";

    #endregion

    #region Public Methods

    public static bool IsValid(string id) =>
        id.Length <= FieldLimits.TalkingAvatarId
        && id.All(character => char.IsAsciiLetterOrDigit(character) || character is '-' or '_');

    #endregion
}
