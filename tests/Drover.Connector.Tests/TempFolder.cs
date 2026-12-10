namespace Drover.Connector.Tests;

/// <summary>A folder of its own for one test, removed with everything in it afterwards.</summary>
public sealed class TempFolder : IDisposable
{
    #region Properties

    public string Path { get; } = Directory.CreateTempSubdirectory("drover-connector-").FullName;

    #endregion

    #region Public Methods

    public string Folder(string name) => Directory.CreateDirectory(System.IO.Path.Combine(Path, name)).FullName;

    public string File(string relative, string content = "")
    {
        var full = System.IO.Path.Combine(Path, relative);
        Directory.CreateDirectory(System.IO.Path.GetDirectoryName(full)!);
        System.IO.File.WriteAllText(full, content);
        return full;
    }

    public void Dispose() => Directory.Delete(Path, recursive: true);

    #endregion
}
