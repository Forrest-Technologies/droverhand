namespace Drover.Data.Tests;

/// <summary>Reads the plan PostgreSQL makes for an EF query, so a test can assert which index serves it.</summary>
public static class QueryPlan
{
    #region Public Methods

    /// <summary>The query EF printed, with its parameters written in as literals so EXPLAIN can read it.</summary>
    public static string WithLiteralParameters(string sql)
    {
        var lines = sql.Split('\n');
        var parameters = new List<(string Name, string Value)>();
        var query = new System.Text.StringBuilder();
        foreach (var line in lines)
        {
            if (line.StartsWith("-- @", StringComparison.Ordinal))
            {
                var eq = line.IndexOf('=', StringComparison.Ordinal);
                var open = line.IndexOf('\'', StringComparison.Ordinal);
                var close = line.LastIndexOf('\'');
                parameters.Add((line[3..eq], line[(open + 1)..close]));
            }
            else
            {
                query.AppendLine(line);
            }
        }

        var text = query.ToString();
        foreach (var (name, value) in parameters.OrderByDescending(parameter => parameter.Name.Length))
        {
            text = text.Replace(name, $"'{value.Replace("'", "''", StringComparison.Ordinal)}'", StringComparison.Ordinal);
        }

        return text;
    }

    public static async Task<string> Explain(DroverDbContext db, string sql)
    {
        var connection = db.Database.GetDbConnection();
        if (connection.State != System.Data.ConnectionState.Open)
        {
            await connection.OpenAsync();
        }

        await using var command = connection.CreateCommand();
        command.CommandText = $"EXPLAIN {sql}";
        command.Transaction = db.Database.CurrentTransaction?.GetDbTransaction();
        await using var reader = await command.ExecuteReaderAsync();
        var plan = new System.Text.StringBuilder();
        while (await reader.ReadAsync())
        {
            plan.AppendLine(reader.GetString(0));
        }

        return plan.ToString();
    }

    #endregion
}
