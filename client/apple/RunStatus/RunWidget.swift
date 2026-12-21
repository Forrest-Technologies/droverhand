import ActivityKit
import SwiftUI
import WidgetKit

private struct LockScreenRun: View {
    let display: RunDisplay
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let palette = RunPalette(scheme: scheme)
        RunSummary(display: display, palette: palette)
            .padding()
            .activityBackgroundTint(palette.panel)
    }
}

@main
struct RunWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: RunAttributes.self) { context in
            LockScreenRun(display: RunDisplay(context.state.phase, stale: context.isStale))
        } dynamicIsland: { context in
            let display = RunDisplay(context.state.phase, stale: context.isStale)
            let palette = RunPalette(scheme: .dark)
            return DynamicIsland {
                DynamicIslandExpandedRegion(.bottom) {
                    RunSummary(display: display, palette: palette)
                        .padding(.horizontal)
                }
            } compactLeading: {
                RunIcon(display: display).accessibilityHidden(true)
            } compactTrailing: {
                Text(display == .stale ? "Stale" : display.title)
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(palette.ink(display))
                    .lineLimit(1)
                    .accessibilityLabel(display.label)
            } minimal: {
                RunIcon(display: display)
            }
        }
    }
}
