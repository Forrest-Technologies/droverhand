namespace Drover.Contracts.Files;

/// <summary>Standalone media types that the conversation can play. Playlists and arbitrary files stay downloads.</summary>
public static class FilePlayback
{
    public static string? Extension(string contentType) => contentType switch
    {
        "audio/mpeg" => ".mp3",
        "video/mp4" => ".mp4",
        _ => null,
    };
}
