namespace Drover.Domain.Images;

/// <summary>One image requested from a model connection.</summary>
public sealed record ModelImageRequest(string Prompt, string Model, string Size, int MaxBytes)
{
    #region Properties

    /// <summary>
    /// The picture the new frame keeps its character from, when the model connection accepts one. Null asks the
    /// model from the prompt alone.
    /// </summary>
    public ModelReferenceImage? Reference { get; init; }

    public bool TransparentBackground { get; init; }

    #endregion
}

/// <summary>A picture a model uses as the reference for a new frame.</summary>
public sealed record ModelReferenceImage(ReadOnlyMemory<byte> Data, string MediaType);
