namespace Drover.Connector.Cli;

/// <summary>What one start of <c>drover-connector</c> was asked to do.</summary>
public sealed record CliArguments(
    string? Origin,
    string? Code,
    string? Name,
    IReadOnlyList<string> Folders,
    bool AllowRoutines,
    bool AllowShared,
    IReadOnlyList<string> Agents,
    int MaxAgents = AcpAgents.MaxProcesses)
{
    #region Public Methods

    public static CliArguments Parse(IReadOnlyList<string> args)
    {
        List<string> positional = [];
        List<string> folders = [];
        List<string> agents = [];
        string? name = null;
        var allowRoutines = false;
        var allowShared = false;
        var maxAgents = AcpAgents.MaxProcesses;

        for (var index = 0; index < args.Count; index++)
        {
            switch (args[index])
            {
                case "--folder":
                    folders.Add(ValueAfter(args, ref index));
                    break;
                case "--agent":
                    agents.Add(ValueAfter(args, ref index));
                    break;
                case "--max-agents":
                    var value = ValueAfter(args, ref index);

                    if (!int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out maxAgents)
                        || maxAgents < 1)
                    {
                        throw new CliUsageException("--max-agents needs a positive whole number.");
                    }

                    break;
                case "--name":
                    name = ValueAfter(args, ref index);
                    break;
                case "--allow-routines":
                    allowRoutines = true;
                    break;
                case "--allow-shared":
                    allowShared = true;
                    break;
                case var option when option.StartsWith("--", StringComparison.Ordinal):
                    throw new CliUsageException($"{option} is not an option of drover-connector.");
                default:
                    positional.Add(args[index]);
                    break;
            }
        }

        return positional switch
        {
            [] => new(null, null, name, folders, allowRoutines, allowShared, agents, maxAgents),
            [var origin, var code] => new(origin, code, name, folders, allowRoutines, allowShared, agents, maxAgents),
            _ => throw new CliUsageException("Give the server address and the code together, or neither."),
        };
    }

    #endregion

    #region Private Methods

    private static string ValueAfter(IReadOnlyList<string> args, ref int index) =>
        ++index < args.Count ? args[index] : throw new CliUsageException($"{args[index - 1]} needs a value.");

    #endregion
}
