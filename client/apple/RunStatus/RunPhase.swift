// The only data shared with the widget. Identifiers stay in the app process.
enum RunPhase: String, Codable, Hashable {
    case running, waiting
}

struct RunAttributes: Codable {
    struct ContentState: Codable, Hashable {
        let phase: RunPhase
    }
}

#if os(iOS) && !targetEnvironment(macCatalyst)
import ActivityKit
extension RunAttributes: ActivityAttributes {}
#endif
