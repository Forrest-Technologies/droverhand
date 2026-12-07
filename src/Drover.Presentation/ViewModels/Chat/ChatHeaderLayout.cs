namespace Drover.Presentation.ViewModels.Chat;

/// <summary>Allocates the name's share of a phone chat header beside its picture and visible actions.</summary>
public static class ChatHeaderLayout
{
    #region Public Methods

    public static double PhoneNameWidth(double headerWidth, double horizontalPadding, double columnGaps,
        double avatarAndGap, double minimumNameWidth, ReadOnlySpan<double> actionWidths)
    {
        var remaining = headerWidth - horizontalPadding - columnGaps - avatarAndGap;
        foreach (var width in actionWidths)
        {
            remaining -= width;
        }

        return Math.Max(minimumNameWidth, remaining);
    }

    #endregion
}
