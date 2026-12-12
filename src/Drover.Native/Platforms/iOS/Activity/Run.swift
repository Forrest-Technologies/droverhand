import ActivityKit

@available(iOS 16.2, *)
struct Run: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        let phase: String
    }

    let pane: Int32
}
