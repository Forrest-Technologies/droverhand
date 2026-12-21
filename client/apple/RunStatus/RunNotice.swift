import UIKit
import UserNotifications

// Mac Catalyst has no Live Activity surface. The same DroverRunStatus contract
// posts one local notice. Identifiers stay in the app process.
let droverRunStatusNoticeId = "drover.run-status"

@MainActor
final class RunActivity {
    static var activities: [RunActivity] = []
    let identifier = droverRunStatusNoticeId
    var phase: RunPhase
    var deadline: Date

    init(_ phase: RunPhase, _ deadline: Date) {
        self.phase = phase
        self.deadline = deadline
    }

    static func start(_ phase: RunPhase, until deadline: Date) async -> RunActivity? {
        guard UIApplication.shared.applicationState == .active else { return nil }
        guard await authorized() else { return nil }
        let activity = RunActivity(phase, deadline)
        guard await activity.post() else { return nil }
        activities.append(activity)
        return activity
    }

    func refresh(_ phase: RunPhase, until deadline: Date) async {
        self.phase = phase
        self.deadline = deadline
        _ = await post()
    }

    func dismiss() async {
        Self.removeNotice()
        Self.activities.removeAll { $0 === self }
    }

    static func clearSurviving() async {
        removeNotice()
        activities.removeAll()
    }

    private static func authorized() async -> Bool {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        switch settings.authorizationStatus {
        case .authorized, .provisional:
            return true
        default:
            return false
        }
    }

    private func post() async -> Bool {
        let content = UNMutableNotificationContent()
        content.title = "DroverHand"
        content.body = phase == .running ? "Running" : "Waiting"
        content.sound = nil
        content.interruptionLevel = .passive
        // A tap opens the app. No URL, run id, or wake kind crosses this notice.
        content.userInfo = [:]
        let request = UNNotificationRequest(identifier: identifier, content: content, trigger: nil)
        do {
            try await UNUserNotificationCenter.current().add(request)
            return true
        } catch {
            return false
        }
    }

    private static func removeNotice() {
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: [droverRunStatusNoticeId])
        center.removeDeliveredNotifications(withIdentifiers: [droverRunStatusNoticeId])
    }
}
