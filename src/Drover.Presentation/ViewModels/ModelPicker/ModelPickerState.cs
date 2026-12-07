namespace Drover.Presentation.ViewModels.ModelPicker;

/// <summary>What the picker has to say instead of a list, or Ready when it has the list.</summary>
public enum ModelPickerState
{
    Loading,
    Failed,
    Empty,
    NoMatch,
    Ready,
}
