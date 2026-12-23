import Foundation
import SwiftUI

// The host check substitutes only the presentation boundary. Each operation
// yields so an overlapping bridge call could otherwise overtake it.
@MainActor
final class RunActivity {
    static var activities: [RunActivity] = []
    static var enabled = true
    var phase: RunPhase
    var deadline: Date

    init(_ phase: RunPhase, _ deadline: Date) {
        self.phase = phase
        self.deadline = deadline
    }

    static func start(_ phase: RunPhase, until deadline: Date) async -> RunActivity? {
        guard enabled else { return nil }
        let activity = RunActivity(phase, deadline)
        activities.append(activity)
        return activity
    }

    func refresh(_ phase: RunPhase, until deadline: Date) async {
        await Task.yield()
        self.phase = phase
        self.deadline = deadline
    }

    func dismiss() async {
        await Task.yield()
        Self.activities.removeAll { $0 === self }
    }

    static func clearSurviving() async {
        activities.removeAll()
    }
}

@main
@MainActor
struct RunStatusCheck {
    static let status = RunStatus.shared

    static func flush() async {
        await withCheckedContinuation { continuation in
            status.end("unrelated") { continuation.resume() }
        }
    }

    static func checkPalette() throws {
        struct Theme: Decodable {
            struct Mode: Decodable { let color: [String: String] }
            let dark, light: Mode
        }
        let url = URL(fileURLWithPath: "../../assets/front-office.json")
        let theme = try JSONDecoder().decode(Theme.self, from: Data(contentsOf: url))
        for scheme in [ColorScheme.dark, .light] {
            let palette = RunPalette(scheme: scheme)
            let tokens = (scheme == .dark ? theme.dark : theme.light).color
            for (role, color) in [("bg-1", palette.panel), ("text-2", palette.secondary),
                                  ("ion", palette.ink(.running)), ("warn", palette.ink(.waiting))] {
                let rgb = color.resolve(in: EnvironmentValues())
                let hex = [rgb.red, rgb.green, rgb.blue]
                    .map { String(format: "%02X", Int(($0 * 255).rounded())) }.joined()
                precondition("#" + hex == tokens[role], "Widget color mismatch for " + role)
            }
        }
    }

    static func main() async throws {
        try checkPalette()
        let encoded = try JSONEncoder().encode(RunAttributes())
        precondition(encoded == Data("{}".utf8))
        for phase in [RunPhase.running, .waiting] {
            let payload = try JSONEncoder().encode(RunAttributes.ContentState(phase: phase))
            precondition(payload == Data("{\"phase\":\"\(phase.rawValue)\"}".utf8))
            precondition(RunDisplay(phase, stale: true) == .stale)
        }
        precondition(RunDisplay(.running, stale: false).title == "Running")
        precondition(RunDisplay(.waiting, stale: false).title == "Waiting")
        precondition(Set(RunDisplay.allCases.map(\.label)).count == 3)

        let id = UUID().uuidString
        status.show(id, state: "unknown") {}
        status.show("", state: "running") {}
        await flush()
        precondition(RunActivity.activities.isEmpty)
        RunActivity.enabled = false
        status.show(id, state: "running") {}
        await flush()
        precondition(RunActivity.activities.isEmpty)
        RunActivity.enabled = true

        let before = Date()
        status.show(id, state: "running") {}
        await flush()
        let first = RunActivity.activities[0]
        let deadline = first.deadline
        precondition(first.phase == .running && deadline >= before.addingTimeInterval(120))
        precondition(deadline <= Date().addingTimeInterval(120))

        status.show(id, state: "waiting") {}
        status.expire(deadline)
        await flush()
        precondition(RunActivity.activities.count == 1 && RunActivity.activities[0] === first)
        precondition(first.phase == .waiting)
        status.expire(first.deadline)
        await flush()
        precondition(RunActivity.activities.isEmpty)

        var resolved: [String] = []
        status.show(id, state: "running") { resolved.append("start") }
        status.show(id, state: "waiting") { resolved.append("update") }
        status.show("next", state: "running") { resolved.append("replace") }
        status.end(id) { resolved.append("late end") }
        await flush()
        precondition(resolved == ["start", "update", "replace", "late end"])
        precondition(RunActivity.activities.count == 1 && RunActivity.activities[0].phase == .running)
        status.end("next") {}
        status.end("next") {}
        await flush()
        precondition(RunActivity.activities.isEmpty)

        _ = await RunActivity.start(.waiting, until: deadline)
        status.show(id, state: "running") {}
        status.clear {}
        await flush()
        precondition(RunActivity.activities.isEmpty)
        print("Run status privacy, phase, replacement, cancellation and expiry checks passed")
    }
}
