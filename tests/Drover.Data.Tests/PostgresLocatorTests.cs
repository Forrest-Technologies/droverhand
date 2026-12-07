namespace Drover.Data.Tests;

/// <summary>
/// The locator is pure apart from one short connection check. These tests inject the start function and the
/// connection open, so they run without a PostgreSQL server and are outside the database-backed collection.
/// </summary>
public sealed class PostgresLocatorTests
{
    #region Public Methods

    [Fact]
    public async Task A_named_server_is_checked_without_printing_the_password()
    {
        var locator = new PostgresLocator(
            () => "Host=127.0.0.1;Port=1;Username=someone;Password=marker-password-42",
            _ => Task.FromResult("not used"));

        var failure = await FluentActions.Awaiting(() => locator.Find(TestContext.Current.CancellationToken))
            .Should().ThrowAsync<TestEnvironmentException>();

        failure.Which.Message.Should().Contain("127.0.0.1")
            .And.Contain("someone")
            .And.NotContain("marker-password-42");
    }

    [Fact]
    public async Task CheckNamed_retries_transient_timeout_and_succeeds()
    {
        var named = "Host=127.0.0.1;Port=5432;Username=someone;Password=marker-password-42";
        var opens = 0;
        var locator = new PostgresLocator(
            () => named,
            _ => Task.FromResult("not used"),
            openConnection: (_, _) =>
            {
                opens++;

                if (opens == 1)
                {
                    throw new NpgsqlException(
                        "Exception while reading from stream",
                        new IOException("Read failed", new TimeoutException()));
                }

                return Task.CompletedTask;
            });

        var found = await locator.Find(TestContext.Current.CancellationToken);

        found.Should().Be(named);
        opens.Should().Be(2);
    }

    [Fact]
    public async Task CheckNamed_throws_after_retry_budget_exhausted_without_leaking_password()
    {
        var named = "Host=127.0.0.1;Port=5432;Username=someone;Password=marker-password-42";
        var opens = 0;
        var locator = new PostgresLocator(
            () => named,
            _ => Task.FromResult("not used"),
            openConnection: (_, _) =>
            {
                opens++;
                throw new NpgsqlException("Timeout during reading attempt");
            });

        var failure = await FluentActions.Awaiting(() => locator.Find(TestContext.Current.CancellationToken))
            .Should().ThrowAsync<TestEnvironmentException>();

        failure.Which.Message.Should().Contain("127.0.0.1")
            .And.Contain("someone")
            .And.NotContain("marker-password-42");
        opens.Should().Be(3);
    }

    [Fact]
    public async Task CheckNamed_fails_fast_when_the_token_is_cancelled()
    {
        using var cancellation = new CancellationTokenSource();
        await cancellation.CancelAsync();
        var opens = 0;
        var locator = new PostgresLocator(
            () => "Host=127.0.0.1;Port=5432;Username=someone;Password=marker-password-42",
            _ => Task.FromResult("not used"),
            openConnection: (_, _) =>
            {
                opens++;
                return Task.CompletedTask;
            });

        var failure = await FluentActions.Awaiting(() => locator.Find(cancellation.Token))
            .Should().ThrowAsync<TestEnvironmentException>();

        failure.Which.Message.Should().NotContain("marker-password-42");
        opens.Should().Be(0);
    }

    [Fact]
    public async Task CheckNamed_reports_one_attempt_when_cancelled_during_backoff()
    {
        using var cancellation = new CancellationTokenSource();
        var opens = 0;
        var locator = new PostgresLocator(
            () => "Host=127.0.0.1;Port=5432;Username=someone;Password=marker-password-42",
            _ => Task.FromResult("not used"),
            openConnection: (_, _) =>
            {
                opens++;
                throw new TimeoutException();
            });

        var lookup = locator.Find(cancellation.Token);
        await cancellation.CancelAsync();

        var failure = await FluentActions.Awaiting(() => lookup).Should().ThrowAsync<TestEnvironmentException>();
        failure.Which.Message.Should().Contain("after 1 attempt:").And.NotContain("marker-password-42");
        failure.Which.InnerException.Should().BeAssignableTo<OperationCanceledException>();
        opens.Should().Be(1);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task CheckNamed_does_not_retry_permanent_errors(bool invalidPassword)
    {
        var opens = 0;
        var locator = new PostgresLocator(
            () => "Host=127.0.0.1;Port=5432;Username=someone;Password=marker-password-42",
            _ => Task.FromResult("not used"),
            openConnection: (_, _) =>
            {
                opens++;
                throw invalidPassword
                    ? new PostgresException("Authentication failed for user timeout", "FATAL", "FATAL", "28P01")
                    : new NpgsqlException("Connection refused");
            });

        var failure = await FluentActions.Awaiting(() => locator.Find(TestContext.Current.CancellationToken))
            .Should().ThrowAsync<TestEnvironmentException>();
        failure.Which.Message.Should().Contain("after 1 attempt:").And.NotContain("marker-password-42");
        opens.Should().Be(1);
    }

    [Fact]
    public async Task A_container_failure_says_what_was_tried_and_how_to_fix_it()
    {
        var starts = 0;
        var locator = new PostgresLocator(
            () => null,
            _ =>
            {
                starts++;
                throw new TaskCanceledException();
            });

        var first = await FluentActions.Awaiting(() => locator.Find(TestContext.Current.CancellationToken))
            .Should().ThrowAsync<TestEnvironmentException>();
        var second = await FluentActions.Awaiting(() => locator.Find(TestContext.Current.CancellationToken))
            .Should().ThrowAsync<TestEnvironmentException>();

        first.Which.Message.Should().Contain("DROVER_TEST_POSTGRES is not set")
            .And.Contain("postgres:16-alpine")
            .And.Contain("Docker")
            .And.Contain("dev-postgres.sh");
        first.Which.InnerException.Should().BeOfType<TaskCanceledException>();
        second.Which.Should().BeSameAs(first.Which);
        starts.Should().Be(1);
    }

    [Fact]
    public async Task Two_callers_sharing_an_attempt_start_only_one_connection()
    {
        var attempt = new PostgresAttempt();
        var starts = 0;
        var firstLocator = new PostgresLocator(
            () => null,
            _ =>
            {
                starts++;
                return Task.FromResult("Host=fake;Username=fake");
            },
            attempt);
        var secondLocator = new PostgresLocator(
            () => null,
            _ =>
            {
                starts++;
                return Task.FromResult("Host=other;Username=other");
            },
            attempt);

        var both = await Task.WhenAll(
            firstLocator.Find(TestContext.Current.CancellationToken),
            secondLocator.Find(TestContext.Current.CancellationToken));

        both[0].Should().Be(both[1]);
        starts.Should().Be(1);
    }

    [Fact]
    public async Task Two_callers_sharing_an_attempt_get_the_same_failure()
    {
        var attempt = new PostgresAttempt();
        var starts = 0;
        var locator = new PostgresLocator(
            () => null,
            _ =>
            {
                starts++;
                throw new TaskCanceledException();
            },
            attempt);

        var failures = await Task.WhenAll(
            FluentActions.Awaiting(() => locator.Find(TestContext.Current.CancellationToken)).Should().ThrowAsync<TestEnvironmentException>(),
            FluentActions.Awaiting(() => locator.Find(TestContext.Current.CancellationToken)).Should().ThrowAsync<TestEnvironmentException>());

        failures[0].Which.Should().BeSameAs(failures[1].Which);
        starts.Should().Be(1);
    }

    [Fact]
    public async Task Resetting_an_attempt_allows_a_new_lookup()
    {
        var attempt = new PostgresAttempt();
        var first = new PostgresLocator(() => null, _ => Task.FromResult("first"), attempt);

        (await first.Find(TestContext.Current.CancellationToken)).Should().Be("first");

        attempt.Reset();
        var second = new PostgresLocator(() => null, _ => Task.FromResult("second"), attempt);

        (await second.Find(TestContext.Current.CancellationToken)).Should().Be("second");
    }

    [Fact]
    public async Task A_successful_lookup_is_remembered_without_starting_twice()
    {
        var starts = 0;
        var locator = new PostgresLocator(
            () => null,
            _ =>
            {
                starts++;
                return Task.FromResult("Host=fake;Username=fake");
            });

        var first = await locator.Find(TestContext.Current.CancellationToken);
        var second = await locator.Find(TestContext.Current.CancellationToken);

        first.Should().Be(second);
        starts.Should().Be(1);
    }

    #endregion
}
