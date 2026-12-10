namespace Drover.Connector;

/// <summary>
/// An agent program the person named on this computer with <c>--agent "&lt;command&gt;"</c>: the name the connector
/// reports, and the program and arguments it starts without a shell. A job names the agent; the server never sends a
/// command line.
/// </summary>
public sealed record AgentCommand(string Name, string Program, IReadOnlyList<string> Arguments)
{
    #region Public Methods

    /// <summary>
    /// Splits <paramref name="command"/> into program and arguments the way a person types it: spaces separate,
    /// single or double quotes keep spaces, and a backslash before a quote keeps the quote. Nothing else is special.
    /// The name is the program's file name without its extension.
    /// </summary>
    public static AgentCommand Parse(string command)
    {
        var parts = Split(command);

        if (parts.Count == 0)
        {
            throw new ConnectorRefusedException("An agent needs a command, such as --agent \"my-agent --acp\".");
        }

        var name = Path.GetFileNameWithoutExtension(parts[0]);

        if (string.IsNullOrWhiteSpace(name))
        {
            throw new ConnectorRefusedException($"\"{command}\" does not name a program.");
        }

        return new AgentCommand(name, parts[0], [.. parts.Skip(1)]);
    }

    /// <summary>Parses every command, refusing two that would be reported under the same name.</summary>
    public static IReadOnlyList<AgentCommand> ParseAll(IEnumerable<string> commands)
    {
        List<AgentCommand> agents = [];

        foreach (var agent in commands.Select(Parse))
        {
            if (agents.Any(other => string.Equals(other.Name, agent.Name, StringComparison.OrdinalIgnoreCase)))
            {
                throw new ConnectorRefusedException($"Two agents would both be called {agent.Name}. Name each program once.");
            }

            agents.Add(agent);
        }

        return agents;
    }

    #endregion

    #region Private Methods

    private static List<string> Split(string command)
    {
        List<string> parts = [];
        var current = new StringBuilder();
        var inPart = false;
        char? quote = null;

        for (var index = 0; index < command.Length; index++)
        {
            var character = command[index];

            if (character == '\\' && index + 1 < command.Length && command[index + 1] is '"' or '\'')
            {
                current.Append(command[++index]);
                inPart = true;
            }
            else if (quote is { } open)
            {
                if (character == open)
                {
                    quote = null;
                }
                else
                {
                    current.Append(character);
                }
            }
            else if (character is '"' or '\'')
            {
                quote = character;
                inPart = true;
            }
            else if (char.IsWhiteSpace(character))
            {
                if (inPart)
                {
                    parts.Add(current.ToString());
                    current.Clear();
                    inPart = false;
                }
            }
            else
            {
                current.Append(character);
                inPart = true;
            }
        }

        if (quote is not null)
        {
            throw new ConnectorRefusedException($"A quote in \"{command}\" is not closed.");
        }

        if (inPart)
        {
            parts.Add(current.ToString());
        }

        return parts;
    }

    #endregion
}
