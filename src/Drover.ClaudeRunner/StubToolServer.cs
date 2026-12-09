namespace Drover.ClaudeRunner;

/// <summary>
/// The tool server the command line tool is given for one turn, started by the tool as <c>mcp-stub &lt;file&gt;</c>.
/// It speaks the tool protocol (JSON-RPC, one message per line) over its own standard input and output, lists the
/// tools of the turn read from the file, and runs none of them: a call is answered with an error. The tool itself
/// refuses every call before it would reach here, because the turn grants no tool; DroverHand takes the call from the
/// model's reply and runs it through its own governor.
/// </summary>
public static class StubToolServer
{
    #region Private Fields

    public const string Command = "mcp-stub";

    public const string ServerName = "drover";

    private const string NotHere = "This tool runs in DroverHand, not in the command line tool.";

    #endregion

    #region Public Methods

    /// <summary>Serves the tools in <paramref name="toolsFile"/> on the process's own standard input and output.</summary>
    public static async Task<int> Serve(string toolsFile)
    {
        var tools = JsonNode.Parse(await File.ReadAllTextAsync(toolsFile)) as JsonArray ?? [];
        using var input = new StreamReader(Console.OpenStandardInput(), Encoding.UTF8);
        await using var output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
        await Serve(tools, input, output, CancellationToken.None);
        return 0;
    }

    /// <summary>Answers each request on <paramref name="input"/> until it ends.</summary>
    public static async Task Serve(JsonArray tools, TextReader input, TextWriter output, CancellationToken cancellation)
    {
        while (await input.ReadLineAsync(cancellation) is { } line)
        {
            if (string.IsNullOrWhiteSpace(line) || Answer(tools, line) is not { } answer)
            {
                continue;
            }

            await output.WriteLineAsync(answer.ToJsonString().AsMemory(), cancellation);
            await output.FlushAsync(cancellation);
        }
    }

    /// <summary>The answer to one message, or null for a notification, which takes none.</summary>
    public static JsonObject? Answer(JsonArray tools, string line)
    {
        if (JsonLines.Read(line) is not { } parsed)
        {
            return Error(null, -32700, "Parse error");
        }

        if (parsed is not JsonObject request || request["id"] is not { } id)
        {
            return null;
        }

        var method = request["method"]?.GetValue<string>();
        return method switch
        {
            "initialize" => Result(id, new JsonObject
            {
                ["protocolVersion"] = request["params"]?["protocolVersion"]?.DeepClone() ?? "2025-06-18",
                ["capabilities"] = new JsonObject { ["tools"] = new JsonObject() },
                ["serverInfo"] = new JsonObject { ["name"] = ServerName, ["version"] = "1" },
            }),
            "ping" => Result(id, []),
            "tools/list" => Result(id, new JsonObject { ["tools"] = tools.DeepClone() }),
            "tools/call" => Result(id, new JsonObject
            {
                ["content"] = new JsonArray(new JsonObject { ["type"] = "text", ["text"] = NotHere }),
                ["isError"] = true,
            }),
            _ => Error(id, -32601, "Method not found"),
        };
    }

    #endregion

    #region Private Methods

    private static JsonObject Result(JsonNode id, JsonObject result) =>
        new() { ["jsonrpc"] = "2.0", ["id"] = id.DeepClone(), ["result"] = result };

    private static JsonObject Error(JsonNode? id, int code, string message) =>
        new() { ["jsonrpc"] = "2.0", ["id"] = id?.DeepClone(), ["error"] = new JsonObject { ["code"] = code, ["message"] = message } };

    #endregion
}
