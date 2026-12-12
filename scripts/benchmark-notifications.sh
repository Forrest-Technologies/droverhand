#!/usr/bin/env bash
# Compare desktop notification sanitization against a git revision in the same Release process.
set -euo pipefail
base=${1:?Pass the baseline git revision, for example f61a555a}
folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
file=src/Drover.Presentation/Session/NotificationText.cs
git show "$base:$file" | sed 's/namespace Drover.Ui.Session;/namespace Baseline;/' > "$folder/Before.cs"
cp "$file" "$folder/After.cs"
cat > "$folder/Measure.csproj" <<'PROJECT'
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net11.0</TargetFramework>
    <OutputType>Exe</OutputType>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
</Project>
PROJECT
cat > "$folder/Program.cs" <<'CS'
global using System.Globalization;
global using System.Text;
global using System.Diagnostics;

string[] inputs = ["Example finished.", "Example is waiting for you to approve a step.",
    "Example could not finish. Open the conversation to see why.", "Sample\\nBot finished.",
    "Équipe finished.", $"{new string('a', 254)}😀 finished."];
foreach (var input in inputs)
{
    if (Baseline.NotificationText.Sanitize(input) != Drover.Ui.Session.NotificationText.Sanitize(input))
    {
        throw new InvalidOperationException("Output changed.");
    }
}

double Measure(Func<string, string> sanitize)
{
    var start = Stopwatch.GetTimestamp();
    for (var i = 0; i < 20000; i++)
    {
        foreach (var input in inputs)
        {
            GC.KeepAlive(sanitize(input));
        }
    }

    return Stopwatch.GetElapsedTime(start).TotalMilliseconds;
}

var before = new List<double>();
var after = new List<double>();
for (var round = 0; round < 10; round++)
{
    var oldTime = Measure(Baseline.NotificationText.Sanitize);
    var newTime = Measure(Drover.Ui.Session.NotificationText.Sanitize);
    if (round > 0)
    {
        before.Add(oldTime);
        after.Add(newTime);
    }
}

var oldMedian = before.Order().ElementAt(4);
var newMedian = after.Order().ElementAt(4);
Console.WriteLine($"120000 calls, median of 9 batches: {oldMedian:F1} ms before, {newMedian:F1} ms after");
Console.WriteLine($"Elapsed time reduction: {1 - (newMedian / oldMedian):P1}");
CS
dotnet run -c Release --project "$folder/Measure.csproj"
