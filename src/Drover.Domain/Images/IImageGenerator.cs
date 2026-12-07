namespace Drover.Domain.Images;

/// <summary>Generates one image through a model connection without exposing provider types.</summary>
public interface IModelImageGenerator
{
    string Kind { get; }

    Uri? FixedAddress => null;

    /// <summary>
    /// Whether this model draws the character of a reference picture sent with the prompt. A model that does not is
    /// never sent one, and the caller works from the prompt alone.
    /// </summary>
    bool KeepsReference(string model) => false;

    /// <summary>Whether this adapter can request transparency when generating a picture from a prompt.</summary>
    bool SupportsTransparentBackground(string model) => false;

    Task<ModelImageResult> Generate(
        ModelEndpoint connection,
        string? apiKey,
        ModelImageRequest request,
        CancellationToken cancellationToken);
}


/// <summary>Builds a compatible image request through the shared protocol implementation.</summary>
public delegate Task<ModelImageResult> CompatibleImageGenerator(
    ModelEndpoint connection,
    string? apiKey,
    ModelImageRequest request,
    CancellationToken cancellationToken);
