import Foundation

@MainActor
@objc(DroverRunController)
public final class RunStatus: NSObject {
    @objc public static let shared = RunStatus()
    static let lifetime: TimeInterval = 120

    private var current: (id: String, activity: RunActivity)?
    private var expiry: Task<Void, Never>?
    private var expiresAt: Date?
    private var tail: Task<Void, Never>?

    // ActivityKit and notification calls suspend. Preserve the bridge order across those suspension points.
    private func enqueue(_ operation: @escaping @MainActor () async -> Void) {
        tail = Task { [previous = tail] in
            await previous?.value
            await operation()
        }
    }

    @objc(show:state:completion:)
    public func show(_ id: String, state: String, completion: @escaping () -> Void) {
        let deadline = Date().addingTimeInterval(Self.lifetime)
        enqueue { [self] in
            defer { completion() }
            guard !id.isEmpty, let phase = RunPhase(rawValue: state), deadline > Date() else { return }
            if let current, current.id == id {
                await current.activity.refresh(phase, until: deadline)
            } else {
                await stop()
                guard deadline > Date(), let activity = await RunActivity.start(phase, until: deadline) else { return }
                current = (id, activity)
            }
            expiry?.cancel()
            expiresAt = deadline
            expiry = Task {
                do {
                    try await Task.sleep(for: .seconds(max(0, deadline.timeIntervalSinceNow)))
                } catch { return }
                expire(deadline)
            }
        }
    }

    // A refresh can be queued before the timer fires, even for the same run.
    func expire(_ deadline: Date) {
        enqueue { [self] in
            if expiresAt == deadline { await stop() }
        }
    }

    @objc(end:completion:)
    public func end(_ id: String, completion: @escaping () -> Void) {
        enqueue { [self] in
            if current?.id == id { await stop() }
            completion()
        }
    }

    @objc(clear:)
    public func clear(_ completion: @escaping () -> Void) {
        enqueue { [self] in
            await stop()
            // Also clean up activities or notices surviving a previous app process.
            await RunActivity.clearSurviving()
            completion()
        }
    }

    private func stop() async {
        expiry?.cancel()
        expiry = nil
        expiresAt = nil
        await current?.activity.dismiss()
        current = nil
    }
}
