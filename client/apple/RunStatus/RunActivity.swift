import ActivityKit
import UIKit

typealias RunActivity = Activity<RunAttributes>

extension Activity where Attributes == RunAttributes {
    @MainActor static func start(_ phase: RunPhase, until deadline: Date) async -> RunActivity? {
        guard UIApplication.shared.applicationState == .active,
              ActivityAuthorizationInfo().areActivitiesEnabled else { return nil }
        return try? request(
            attributes: RunAttributes(),
            content: ActivityContent(state: .init(phase: phase), staleDate: deadline),
            pushType: nil
        )
    }

    func refresh(_ phase: RunPhase, until deadline: Date) async {
        await update(ActivityContent(state: .init(phase: phase), staleDate: deadline))
    }

    func dismiss() async {
        await end(nil, dismissalPolicy: .immediate)
    }

    static func clearSurviving() async {
        for activity in activities { await activity.dismiss() }
    }
}
