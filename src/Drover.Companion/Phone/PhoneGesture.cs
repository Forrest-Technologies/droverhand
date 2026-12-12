namespace Drover.Companion.Phone;

/// <summary>Android reports whether dispatch completed. Only the caller can say why the job stopped.</summary>
public static class PhoneGesture
{
    #region Constants

    public const string InterruptedSentence = "Android cancelled the gesture. Check the screen before trying again.";

    #endregion

    #region Public Methods

    public static async Task WaitForCompletion(Task<bool> completed, CancellationToken cancellationToken)
    {
        var succeeded = await completed.WaitAsync(cancellationToken);
        cancellationToken.ThrowIfCancellationRequested();

        if (!succeeded)
        {
            throw new ConnectorRefusedException(InterruptedSentence);
        }
    }

    #endregion
}
