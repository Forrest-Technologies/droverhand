namespace Drover.Adapters.Tests;

/// <summary>The Docker endpoint and options that stop the server at start, and how the engine's refusals read.</summary>
public sealed class DockerSettingsTests
{
    #region Endpoint

    [Theory]
    [InlineData("tcp://docker-proxy:2375", "docker-proxy", 2375, null)]
    [InlineData("http://10.0.0.5:2375", "10.0.0.5", 2375, null)]
    [InlineData("unix:///var/run/docker.sock", "docker.local", 80, "/var/run/docker.sock")]
    public void Reads_the_endpoint_forms(string text, string host, int port, string? socket)
    {
        var endpoint = DockerEndpoint.Parse(text);

        endpoint.Host.Should().Be(host);
        endpoint.Port.Should().Be(port);
        endpoint.SocketPath.Should().Be(socket);
    }

    [Theory]
    [InlineData("")]
    [InlineData("docker-proxy:2375")]
    [InlineData("ftp://docker-proxy:21")]
    [InlineData("tcp://docker-proxy")]
    [InlineData("unix://")]
    public void Refuses_an_endpoint_it_cannot_read_and_shows_the_forms_it_can(string text)
    {
        var parse = () => DockerEndpoint.Parse(text);

        parse.Should().Throw<InvalidOperationException>().Which.Message.Should().Contain("tcp://docker-proxy:2375");
    }

    [Fact]
    public void Does_not_repeat_what_was_typed()
    {
        var parse = () => DockerEndpoint.Parse("ftp://user:hunter2@elsewhere:21");

        parse.Should().Throw<InvalidOperationException>().Which.Message.Should().NotContain("hunter2");
    }

    #endregion

    #region Options

    [Fact]
    public void Accepts_the_defaults_with_an_endpoint()
    {
        var options = new DockerOptions { Endpoint = "tcp://docker-proxy:2375" };

        options.Invoking(setting => setting.Validate()).Should().NotThrow();
    }

    [Theory]
    [InlineData(32, 2.0, 1024)]
    [InlineData(2048, 0.0, 1024)]
    [InlineData(2048, 2.0, 4)]
    public void Refuses_limits_that_make_no_sense_and_names_the_settings(int memory, double cpus, int pids)
    {
        var options = new DockerOptions { Endpoint = "tcp://docker-proxy:2375", MemoryMb = memory, Cpus = cpus, PidsLimit = pids };

        options.Invoking(setting => setting.Validate()).Should().Throw<InvalidOperationException>()
            .Which.Message.Should().Contain("Drover:Sandbox:Docker:MemoryMb");
    }

    [Fact]
    public void Refuses_an_empty_image_naming_the_setting()
    {
        var options = new DockerOptions { Endpoint = "tcp://docker-proxy:2375", Image = " " };

        options.Invoking(setting => setting.Validate()).Should().Throw<InvalidOperationException>()
            .Which.Message.Should().Contain("Drover:Sandbox:Docker:Image");
    }

    #endregion

    #region Failures

    [Theory]
    [InlineData(404, SandboxFailure.NotFound)]
    [InlineData(403, SandboxFailure.Forbidden)]
    [InlineData(409, SandboxFailure.Conflict)]
    [InlineData(500, SandboxFailure.Unavailable)]
    [InlineData(502, SandboxFailure.Unavailable)]
    [InlineData(400, SandboxFailure.Rejected)]
    public void Maps_an_engine_status_to_a_failure(int status, SandboxFailure expected) =>
        DockerFailures.FromStatus(status, null).Failure.Should().Be(expected);

    [Fact]
    public void Says_stopped_for_a_container_that_is_not_running()
    {
        DockerFailures.FromStatus(409, "container abc is not running").Failure.Should().Be(SandboxFailure.NotRunning);
        DockerFailures.FromStatus(409, "Container abc is paused").Failure.Should().Be(SandboxFailure.NotRunning);
    }

    [Fact]
    public void Never_repeats_the_engines_message_which_can_name_paths_and_ids()
    {
        var failure = DockerFailures.FromStatus(400, "no such file /var/lib/docker/secret-id-1234");

        failure.Message.Should().NotContain("secret-id-1234").And.NotContain("/var/lib");
    }

    #endregion
}
