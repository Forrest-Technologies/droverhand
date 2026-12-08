namespace Drover.Engine.Tests.Sandboxes;

/// <summary>What a provider's readiness adds to the availability the status page reads.</summary>
public sealed class SandboxAvailabilityTests
{
    #region Public Methods

    [Fact]
    public async Task Has_no_problem_without_a_provider_or_without_a_readiness_check()
    {
        var none = new SandboxAvailability([]);
        var plain = new SandboxAvailability([new FakeSandboxProvider()]);

        (await none.Problem(TestContext.Current.CancellationToken)).Should().BeNull();
        (await plain.Problem(TestContext.Current.CancellationToken)).Should().BeNull("a provider with nothing to report has no problem");
    }

    [Fact]
    public async Task Reports_what_the_provider_says_cannot_be_done()
    {
        var provider = new FakeSandboxProvider();
        var availability = new SandboxAvailability([provider], [new Readiness("The sandbox image is not built yet.")]);

        (await availability.Problem(TestContext.Current.CancellationToken)).Should().Be("The sandbox image is not built yet.");
        availability.IsConfigured.Should().BeTrue("a problem is not the same as no provider");
    }

    [Fact]
    public async Task Has_no_problem_when_the_provider_says_it_is_ready()
    {
        var availability = new SandboxAvailability([new FakeSandboxProvider()], [new Readiness(null)]);

        (await availability.Problem(TestContext.Current.CancellationToken)).Should().BeNull();
    }

    #endregion

    #region Nested Types

    private sealed class Readiness(string? problem) : ISandboxReadiness
    {
        public Task<string?> Problem(CancellationToken cancellationToken) => Task.FromResult(problem);
    }

    #endregion
}
