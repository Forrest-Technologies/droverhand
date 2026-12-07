namespace Drover.Engine.Bots;

/// <summary>
/// The words sent to an image model for a bot's look. A person describes a character; these say how it must be
/// framed as one subject. When the server needs a cutout, the prompt asks for a flat colour it can take out.
/// </summary>
internal static class LookPrompts
{
    #region Constants

    private const string Framing =
        "Frame it like a professional headshot: head and shoulders, facing the viewer, centred. If the character is a small creature, a toy or an object, show all of it instead.";

    #endregion

    #region Public Methods

    /// <summary>One still picture of the described character.</summary>
    public static string Picture(string description, KeyColour? key, bool nativeTransparency = false) =>
        string.Join(
            ' ',
            [
                $"Draw one character: {Sentence(description)}",
                Framing,
                "Show only one character.",
                (key, nativeTransparency) switch
                {
                    (_, true) => "Leave the background transparent.",
                    (null, false) => "Follow the description for the background.",
                    ({ } backdrop, false) => $"{Background(backdrop)} Use this backdrop even if the description asks for another.",
                },
            ]);

    /// <summary>
    /// One picture holding the character in nine poses. Asking for every pose in a single picture is what keeps the
    /// face, hair, clothes and style the same in all of them; one request for each pose gives nine different
    /// characters.
    /// </summary>
    public static string PoseSheet(string description, bool fromPicture, KeyColour key)
    {
        var character = fromPicture
            ? "the one character in the attached picture, exactly as it looks there: the same face, hair, skin, clothes, colours and drawing or photo style"
            : $"one character: {Sentence(description)}".TrimEnd('.');
        var extra = fromPicture && !string.IsNullOrWhiteSpace(description)
            ? $" The character is described as: {Sentence(description)}"
            : string.Empty;
        return string.Join(
            ' ',
            [
                $"Make a character expression sheet of {character}.{extra}",
                "Lay out exactly 9 portraits in a 3 by 3 grid of equal squares.",
                "It is the same character in every square, as if photographed in one session: only the expression changes.",
                "In every square the character has the same size, the same position, the same framing, the same lighting and faces the viewer.",
                Framing,
                "Leave clear space around the character in every square, and let nothing cross from one square into another.",
                "No props and no objects. No hands in the picture, except in squares 4 and 9.",
                Background(key),
                "No grid lines, borders, frames, labels, numbers or text anywhere.",
                "The 9 expressions, left to right, top row first:",
                "1. neutral and relaxed, mouth closed, eyes open, looking at the viewer.",
                "2. exactly the same as 1, but with the eyes closed, as in a blink.",
                "3. speaking, mouth open in the middle of a word.",
                "4. thinking, eyes looking up and to one side, one hand raised with the tip of the index finger resting on the chin.",
                "5. concentrating, eyes looking down.",
                "6. delighted, with a big smile.",
                "7. sad and disappointed.",
                "8. curious, head tilted a little, one eyebrow raised.",
                "9. exactly the same as 4, the same hand in the same place, but with the index finger lifted a little off the chin.",
            ]);
    }

    #endregion

    #region Private Methods

    private static string Background(KeyColour key) =>
        string.Join(
            ' ',
            [
                $"The whole background is one flat, solid, evenly lit {key.Name} ({key.Hex}), edge to edge,",
                $"with no shadow, gradient, texture, floor or scenery. Nothing on the character is {key.Name}.",
            ]);

    private static string Sentence(string description)
    {
        var words = description.Trim();
        return words.EndsWith('.') || words.EndsWith('!') || words.EndsWith('?') ? words : $"{words}.";
    }

    #endregion
}

/// <summary>
/// The flat colour a look is drawn on so it can be taken out. It is chosen to be unlike the character: unlike the
/// colours of the picture the look is made from, or unlike the colours its description names.
/// </summary>
internal sealed record KeyColour(string Name, string Hex, SKColor Colour)
{
    #region Private Fields

    private static readonly KeyColour magenta = new("magenta", "#FF00FF", new SKColor(255, 0, 255));

    private static readonly KeyColour green = new("green", "#00FF00", new SKColor(0, 255, 0));

    private static readonly KeyColour blue = new("blue", "#0000FF", new SKColor(0, 0, 255));

    private static readonly string[] magentaWords = ["pink", "magenta", "purple", "violet", "fuchsia", "lilac"];

    private static readonly string[] greenWords = ["green", "lime", "frog", "plant", "leaf", "alien"];

    #endregion

    #region Public Methods

    public static KeyColour For(string description)
    {
        bool Names(string[] words) =>
            words.Any(word => description.Contains(word, StringComparison.OrdinalIgnoreCase));

        return !Names(magentaWords) ? magenta : !Names(greenWords) ? green : blue;
    }

    /// <summary>The key colour the fewest of the picture's pixels come close to.</summary>
    public static KeyColour For(SKBitmap picture)
    {
        var pixels = picture.Pixels;
        var step = Math.Max(1, pixels.Length / 4096);

        int Near(KeyColour key)
        {
            var near = 0;
            for (var index = 0; index < pixels.Length; index += step)
            {
                if (pixels[index].Alpha >= 128 && BackgroundKey.Distance(pixels[index], key.Colour) < 170)
                {
                    near++;
                }
            }

            return near;
        }

        KeyColour[] keys = [magenta, green, blue];
        return keys.MinBy(Near)!;
    }

    #endregion
}

/// <summary>Generated pictures made ready to be a bot's look.</summary>
internal static class LookPictures
{
    #region Private Fields

    private static readonly int maxCutoutEdge = Math.Max(1024, 2 * BotPicture.Edge);

    private static readonly int maxDecodeEdge = 2 * maxCutoutEdge;

    #endregion

    #region Public Methods

    public static AvatarImageResult Clean(ReadOnlyMemory<byte> source, int maxBytes) =>
        AvatarImage.Clean(source, maxBytes, maxDecodeEdge);

    /// <summary>
    /// The generated picture with its flat background taken out, as a PNG, or null if it could not be cut out.
    /// </summary>
    public static (byte[]? Bytes, BackgroundKeyRemoval Check) CutOut(ReadOnlyMemory<byte> generated, KeyColour key)
    {
        using var bitmap = PoseSheet.Decode(generated, maxDecodeEdge, maxCutoutEdge);
        if (bitmap is null)
        {
            return (null, new(false, "decode failed", null, null));
        }

        var check = BackgroundKey.RemoveGenerated(bitmap, key.Colour);
        if (!check.Removed)
        {
            return (null, check);
        }

        using var image = SKImage.FromBitmap(bitmap);
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
        return encoded is null
            ? (null, check with { Removed = false, FailedCheck = "encoding failed" })
            : (encoded.ToArray(), check);
    }

    public static bool HasTransparency(byte[] png)
    {
        using var picture = SKBitmap.Decode(png);
        if (picture is null)
        {
            return false;
        }

        var width = picture.Width;
        var height = picture.Height;
        var clear = Enumerable.Range(0, width).Count(x => picture.GetPixel(x, 0).Alpha < 16)
            + Enumerable.Range(0, width).Count(x => picture.GetPixel(x, height - 1).Alpha < 16)
            + Enumerable.Range(0, height).Count(y => picture.GetPixel(0, y).Alpha < 16)
            + Enumerable.Range(0, height).Count(y => picture.GetPixel(width - 1, y).Alpha < 16);
        return clear >= (width + height) * 0.1;
    }

    #endregion
}
