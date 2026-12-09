namespace Drover.Server.Tests.Sandboxes;

/// <summary>A request that arrives on an address inside the sandbox range is dropped before anything reads it.</summary>
public sealed class SandboxNetworkGuardTests
{
    #region Public Methods

    [Theory]
    [InlineData("10.213.4.9", false)]
    [InlineData("::ffff:10.213.200.1", false)]
    [InlineData("10.214.0.1", true)]
    [InlineData("172.18.0.3", true)]
    [InlineData("127.0.0.1", true)]
    public async Task Only_a_request_on_an_address_outside_the_range_goes_on(string local, bool goesOn)
    {
        var reached = false;
        var guard = new SandboxNetworkGuard(_ => { reached = true; return Task.CompletedTask; }, new SandboxNetworkGuard.Range("10.213.0.0/16"), NullLogger<SandboxNetworkGuard>.Instance);
        var context = new DefaultHttpContext();
        context.Connection.LocalIpAddress = IPAddress.Parse(local);

        await guard.Invoke(context);

        reached.Should().Be(goesOn);
    }

    [Fact]
    public void Nothing_is_added_to_the_pipeline_where_no_sandbox_range_exists()
    {
        var app = new ApplicationBuilder(new ServiceCollection().BuildServiceProvider());

        app.UseSandboxNetworkGuard().Should().BeSameAs(app);
    }

    #endregion
}
