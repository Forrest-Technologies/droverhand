import ActivityKit
import Foundation
import OSLog

@available(iOS 16.2, *)
@MainActor private enum Status {
    static var started = false
    static var current: [Int32: Activity<Run>] = [:]

    static func show(_ pane: Int32, _ phase: Int32) async {
        if !started {
            started = true
            for previous in Activity<Run>.activities {
                Task { await previous.end(nil, dismissalPolicy: .immediate) }
            }
        }
        if phase == 0 {
            await current.removeValue(forKey: pane)?.end(nil, dismissalPolicy: .immediate)
            return
        }
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { return }

        let label = switch phase {
        case 2: "Writing"
        case 3: "Running a tool"
        case 4: "Waiting for you"
        default: "Working"
        }
        let content = ActivityContent(state: Run.ContentState(phase: label),
                                     staleDate: Date().addingTimeInterval(120))
        if let activity = current[pane] {
            await activity.update(content)
        } else {
            do {
                current[pane] = try Activity.request(attributes: Run(pane: pane), content: content, pushType: nil)
            } catch {
                Logger().notice("The system declined a run activity")
            }
        }
    }
}

@_cdecl("drover_set_phase")
public func setPhase(_ pane: Int32, _ phase: Int32) {
    if #available(iOS 16.2, *) {
        Task { @MainActor in await Status.show(pane, phase) }
    }
}
