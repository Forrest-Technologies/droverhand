import ActivityKit
import SwiftUI
import WidgetKit

@main
struct RunWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: Run.self) { context in
            HStack {
                Text("DroverHand").bold()
                Spacer()
                Text(context.isStale ? "Open to refresh" : context.state.phase)
            }.padding()
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) { Text("DroverHand").bold() }
                DynamicIslandExpandedRegion(.bottom) {
                    Text(context.isStale ? "Open to refresh" : context.state.phase)
                }
            } compactLeading: {
                Image(systemName: "bubble.left")
            } compactTrailing: {
                Text(context.isStale ? "Refresh" : String(context.state.phase.prefix(7)))
            } minimal: {
                Image(systemName: context.isStale ? "arrow.clockwise" : "bubble.left")
                    .accessibilityLabel(context.isStale ? "Open to refresh" : context.state.phase)
            }
        }
    }
}
