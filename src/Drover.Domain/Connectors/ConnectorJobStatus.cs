namespace Drover.Domain.Connectors;

/// <summary>Lifecycle state of a job queued for a person's computer.</summary>
public enum ConnectorJobStatus
{
    Queued,
    Claimed,
    Done,
}
