namespace Drover.Contracts.Runs;

public enum ToolCallStatus
{
    PendingApproval,
    Claimed,
    Approved,
    Denied,
    Running,
    Completed,
    Failed,
    Interrupted,
}
