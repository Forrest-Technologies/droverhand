namespace Drover.Domain.Tests.Sandboxes;

public sealed class SandboxSizePolicyTests
{
    #region Private Fields

    private const int NoLimit = int.MaxValue;

    private static readonly SandboxCapabilities coresAndMemory = Claims(cpu: true, memory: true);

    private static readonly SandboxCapabilities coresOnly = Claims(cpu: true, memory: false);

    private static readonly SandboxCapabilities neither = Claims(cpu: false, memory: false);

    #endregion

    #region Ceilings

    [Fact]
    public void Rejects_size_above_deployment_policy_ceiling()
    {
        var hosted = DeploymentPolicy.Hosted;

        SandboxSizePolicy.FindProblem(Sized("large"), coresAndMemory, hosted.MaxSandboxCpu, hosted.MaxSandboxMemoryMb)
            .Should().Be("This server does not offer that sandbox size. Choose one from the list.");
        SandboxSizePolicy.FindProblem(Custom(cpu: 6), coresAndMemory, hosted.MaxSandboxCpu, hosted.MaxSandboxMemoryMb)
            .Should().Be("This server allows a sandbox of at most 2 cores and 2048 MB of memory.");
        SandboxSizePolicy.FindProblem(Custom(cpu: 2, memoryMb: 4096), coresAndMemory, hosted.MaxSandboxCpu, hosted.MaxSandboxMemoryMb)
            .Should().Be("This server allows a sandbox of at most 2 cores and 2048 MB of memory.");
    }

    [Fact]
    public void A_self_hosted_server_offers_all_three_sizes_and_a_custom_one_of_any_size()
    {
        var self = DeploymentPolicy.SelfHosted;

        SandboxSizePolicy.Offered(coresAndMemory, self.MaxSandboxCpu, self.MaxSandboxMemoryMb).Select(size => size.Name)
            .Should().Equal("small", "standard", "large");
        SandboxSizePolicy.FindProblem(Custom(cpu: 6), coresAndMemory, self.MaxSandboxCpu, self.MaxSandboxMemoryMb).Should().BeNull();
    }

    [Fact]
    public void The_hosted_preset_leaves_out_large()
    {
        var hosted = DeploymentPolicy.Hosted;

        SandboxSizePolicy.Offered(coresAndMemory, hosted.MaxSandboxCpu, hosted.MaxSandboxMemoryMb).Select(size => size.Name)
            .Should().Equal("small", "standard");
    }

    [Fact]
    public void An_operator_may_tighten_either_ceiling_on_a_self_hosted_server()
    {
        SandboxSizePolicy.Offered(coresAndMemory, 2, NoLimit).Select(size => size.Name).Should().Equal("small", "standard");
        SandboxSizePolicy.Offered(coresAndMemory, NoLimit, 1024).Select(size => size.Name).Should().Equal("small");
    }

    #endregion

    #region Provider Abilities

    [Fact]
    public void A_provider_that_sets_neither_offers_no_size_and_refuses_a_saved_one()
    {
        SandboxSizePolicy.Offered(neither, NoLimit, NoLimit).Should().BeEmpty();
        SandboxSizePolicy.FindProblem(Sized("small"), neither, NoLimit, NoLimit).Should().NotBeNull();
        SandboxSizePolicy.FindProblem(Custom(cpu: 2), neither, NoLimit, NoLimit).Should().NotBeNull();
    }

    [Fact]
    public void A_provider_that_sets_cores_only_offers_every_size_with_cores_in_the_label_and_refuses_custom_memory()
    {
        SandboxSizePolicy.Offered(coresOnly, NoLimit, NoLimit).Should().HaveCount(3);
        SandboxSizes.LabelFor(SandboxSizes.Named[0], coresOnly).Should().Be("Small (1 core)");
        SandboxSizes.LabelFor(SandboxSizes.Named[1], coresAndMemory).Should().Be("Standard (2 cores, 2 GB)");
        SandboxSizePolicy.FindProblem(Custom(cpu: 2, memoryMb: 1024), coresOnly, NoLimit, NoLimit).Should().NotBeNull();
        SandboxSizePolicy.FindProblem(Custom(cpu: 2), coresOnly, NoLimit, NoLimit).Should().BeNull();
    }

    [Fact]
    public void Memory_is_left_out_of_the_size_for_a_provider_that_cannot_set_it()
    {
        SandboxSizePolicy.Resolve(Sized("standard"), coresOnly, NoLimit, NoLimit).Should().Be(new SandboxSizeRequest(2, null));
        SandboxSizePolicy.Resolve(Sized("standard"), coresAndMemory, NoLimit, NoLimit).Should().Be(new SandboxSizeRequest(2, 2048));
    }

    #endregion

    #region Bot Settings

    [Fact]
    public void A_bot_with_no_size_has_the_images_own_and_a_name_that_is_not_a_size_is_refused()
    {
        SandboxSizePolicy.FindProblem(new SandboxSettings(), coresAndMemory, NoLimit, NoLimit).Should().BeNull();
        SandboxSizePolicy.Resolve(new SandboxSettings(), coresAndMemory, NoLimit, NoLimit).Should().BeNull();
        SandboxSizePolicy.FindProblem(Sized("huge"), coresAndMemory, NoLimit, NoLimit)
            .Should().Be("This server does not offer that sandbox size. Choose one from the list.");
    }

    [Fact]
    public void A_size_the_server_stopped_allowing_resolves_to_the_images_own()
    {
        SandboxSizePolicy.Resolve(Sized("large"), coresAndMemory, 2, 2048).Should().BeNull();
        SandboxSizePolicy.Resolve(Custom(cpu: 6), coresAndMemory, 2, 2048).Should().BeNull();
    }

    [Theory]
    [InlineData(0, null)]
    [InlineData(1, 128)]
    public void A_custom_size_needs_at_least_one_core_and_256_megabytes(int cpu, int? memoryMb) =>
        SandboxSizePolicy.FindProblem(Custom(cpu, memoryMb), coresAndMemory, NoLimit, NoLimit).Should().NotBeNull();

    [Fact]
    public void Cores_without_a_custom_size_are_refused_so_they_are_never_silently_ignored() =>
        SandboxSizePolicy.FindProblem(new SandboxSettings { Cpu = 2 }, coresAndMemory, NoLimit, NoLimit).Should().NotBeNull();

    #endregion

    #region Private Methods

    private static SandboxSettings Sized(string name) => new() { Size = name };

    private static SandboxSettings Custom(int cpu, int? memoryMb = null) =>
        new() { Size = SandboxSizes.Custom, Cpu = cpu, MemoryMb = memoryMb };

    private static SandboxCapabilities Claims(bool cpu, bool memory) =>
        new()
        {
            Desktop = false,
            Networks = new HashSet<NetworkAccess> { NetworkAccess.Off },
            PauseKeepsProcesses = false,
            PausesOnItsOwn = false,
            HardBoundary = false,
            CpuAtCreate = cpu,
            MemoryAtCreate = memory,
        };

    #endregion
}
