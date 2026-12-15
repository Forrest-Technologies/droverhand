namespace Drover.Engine.Projects;

/// <summary>The outcome of creating or editing a project: the stored row, or why it was refused. Neither when not found.</summary>
public sealed record ProjectChange(Project? Project, string? Problem = null)
{
    #region Properties

    public static ProjectChange NotFound => new(null, null);

    #endregion
}

/// <summary>
/// Projects of the current space: reading them, changing their name and shared instructions, and removing them while
/// leaving every conversation intact. Each change is checked here and recorded in the audit log without writing
/// instruction text. Listing, reading, and editing run in the caller's tenant scope; removal opens its own scope so
/// project files are deleted from the file store after commit.
/// </summary>
public sealed class ProjectService(
    TenantScope scope,
    TenantContext tenant,
    ProjectRepository projects,
    FileRepository files,
    IFileStore store,
    SandboxSecretService sandboxSecrets,
    AuditLog audit,
    TimeProvider time,
    ILogger<ProjectService> logger)
{
    #region Public Methods

    public Task<List<Project>> ListProjects(CancellationToken cancellationToken) =>
        projects.ListProjects(cancellationToken);

    public Task<Project?> FindProject(Guid id, CancellationToken cancellationToken) =>
        projects.FindProject(id, cancellationToken);

    public Task<ProjectChange> Create(
        string? name,
        string? instructions,
        AuditActor actor,
        CancellationToken cancellationToken) =>
        Create(new CreateProjectRequest(name, instructions), actor, cancellationToken);

    public async Task<ProjectChange> Create(CreateProjectRequest request, AuditActor actor, CancellationToken cancellationToken)
    {
        var instructionsText = request.Instructions ?? string.Empty;
        var description = request.Description?.Trim() ?? string.Empty;
        var botIds = request.BotIds?.Distinct().Order().ToList() ?? [];

        if (await FindProblem(request.Name, instructionsText, description, botIds, cancellationToken) is { } problem)
        {
            return new ProjectChange(null, problem);
        }

        var now = time.GetUtcNow();
        var project = new Project
        {
            Name = request.Name!.Trim(),
            Description = description,
            BotIds = botIds,
            Instructions = instructionsText,
            CreatedAt = now,
            UpdatedAt = now,
        };
        projects.Add(project);
        audit.Record(actor, "project.created", AuditTargets.Project, project.Id, null, Snapshot(project));
        logger.LogInformation("Project {ProjectId} created", project.Id);
        return new ProjectChange(project);
    }

    public Task<ProjectChange> Update(
        Guid id,
        string? name,
        string? instructions,
        AuditActor actor,
        CancellationToken cancellationToken) =>
        Update(id, new UpdateProjectRequest(name, instructions), actor, cancellationToken);

    public async Task<ProjectChange> Update(
        Guid id,
        UpdateProjectRequest request,
        AuditActor actor,
        CancellationToken cancellationToken)
    {
        if (await projects.GetProjectForUpdate(id, cancellationToken) is not { } project)
        {
            return ProjectChange.NotFound;
        }

        var nextName = request.Name ?? project.Name;
        var nextInstructions = request.Instructions ?? project.Instructions;
        var description = request.Description?.Trim() ?? project.Description;
        var botIds = request.BotIds?.Distinct().Order().ToList();

        if (await FindProblem(nextName, nextInstructions, description, botIds, cancellationToken) is { } problem)
        {
            return new ProjectChange(null, problem);
        }

        var before = Snapshot(project);
        project.Name = nextName.Trim();
        project.Instructions = nextInstructions;
        project.Description = description;
        project.BotIds = botIds ?? project.BotIds;

        if (audit.Record(actor, "project.updated", AuditTargets.Project, project.Id, before, Snapshot(project)))
        {
            project.UpdatedAt = time.GetUtcNow();
            logger.LogInformation("Project {ProjectId} updated", project.Id);
        }

        return new ProjectChange(project);
    }

    /// <summary>
    /// Removes the project, detaches every conversation in the same transaction so conversations stay intact, removes
    /// its shared project files and releases their quota once, and deletes their stored bytes after commit.
    /// </summary>
    public async Task<bool> Remove(Guid id, AuditActor actor, CancellationToken cancellationToken)
    {
        var spaceId = tenant.SpaceId ?? throw new InvalidOperationException("Projects are always handled inside a space.");
        var now = time.GetUtcNow();
        var claimUntil = now.Add(ProjectFileCleanup.ClaimWindow);
        List<StoredDeletion> deletions;

        await using (var work = await scope.Begin(cancellationToken))
        {
            if (await projects.GetProjectForUpdate(id, cancellationToken) is not { } project)
            {
                var pending = await files.ClaimPendingForProject(id, now, claimUntil, cancellationToken);

                if (pending.Count == 0)
                {
                    return false;
                }

                deletions = [.. pending.Select(row => new StoredDeletion(row.Id))];
                await work.Commit(cancellationToken);
            }
            else
            {
                var projectFiles = await files.GetProjectFilesForUpdate(project.Id, cancellationToken);
                await files.StageProjectFileDeletion(projectFiles, now, claimUntil, cancellationToken);
                deletions = [.. projectFiles.Select(file => new StoredDeletion(file.Id))];
                await projects.ClearThreadsForProject(project.Id, cancellationToken);
                await sandboxSecrets.RemoveForProject(project.Id, actor, cancellationToken);
                projects.Remove(project);
                audit.Record(actor, "project.removed", AuditTargets.Project, project.Id, Snapshot(project), null);
                await work.Commit(cancellationToken);
            }
        }

        await ProjectFileCleanup.Finish(scope, files, store, spaceId, deletions, logger, cancellationToken);
        logger.LogInformation("Project {ProjectId} removed", id);
        return true;
    }

    #endregion

    #region Private Methods

    private async Task<string?> FindProblem(
        string? name,
        string instructions,
        string description,
        List<Guid>? botIds,
        CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(name) || name.Trim().Length > Project.MaxNameLength)
        {
            return $"Give the project a name of up to {Project.MaxNameLength} characters.";
        }

        if (description.Length > Project.MaxDescriptionLength)
        {
            return $"Keep the description to {Project.MaxDescriptionLength} characters or fewer.";
        }

        if (botIds is { Count: > 0 } && await projects.CountAvailableBots(botIds, cancellationToken) != botIds.Count)
        {
            return "Choose bots that are still in this space.";
        }

        return instructions.Length > Project.MaxInstructionsLength
            ? $"Keep the instructions under {Project.MaxInstructionsLength} characters."
            : null;
    }

    // Never write project instructions into the append-only audit log: record length and hash instead.
    private static JsonObject Snapshot(Project project) =>
        AuditLog.Snapshot(new
        {
            project.Name,
            project.BotIds,
            DescriptionSha256 = Sha256Hex(project.Description),
            InstructionsLength = project.Instructions.Length,
            InstructionsSha256 = Sha256Hex(project.Instructions),
        });

    private static string Sha256Hex(string text)
    {
        Span<byte> digest = stackalloc byte[SHA256.HashSizeInBytes];
        SHA256.HashData(Encoding.UTF8.GetBytes(text), digest);
        return Convert.ToHexStringLower(digest);
    }

    #endregion
}
